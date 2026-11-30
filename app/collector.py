import asyncio
import hashlib
import ipaddress
import json
import re
import socket
import gzip
import os
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from bs4 import BeautifulSoup
from .core import canonical, parse_date, now, iso_now, categories, activity_type, activity_title
from .access_policy import assert_collection_allowed, assert_event_collection_allowed

USER_AGENT = 'TechEventRadar/1.0 (+https://github.com/hyeok-personal-ai/event_collector; noncommercial)'
DEV_EVENT_URL = 'https://raw.githubusercontent.com/brave-people/Dev-Event/master/README.md'

def location_facts(structured):
    locations=structured.get('location')
    locations=locations if isinstance(locations,list) else [locations]
    labels=[];countries=[];online=False;offline=False
    for loc in locations:
        if not isinstance(loc,dict):continue
        if loc.get('@type')=='VirtualLocation':online=True;labels.append('온라인')
        else:offline=True
        if loc.get('name'):labels.append(str(loc['name']))
        address=loc.get('address')
        if isinstance(address,dict):
            for key in ('addressLocality','addressRegion'):
                if address.get(key):labels.append(str(address[key]))
            country=address.get('addressCountry')
            if isinstance(country,dict):country=country.get('identifier') or country.get('name')
            if country:
                labels.append(str(country))
                if re.fullmatch('[A-Za-z]{2}',str(country)):countries.append(str(country).upper())
    mode=str(structured.get('eventAttendanceMode',''))
    if mode.endswith('MixedEventAttendanceMode'):online=offline=True
    elif mode.endswith('OnlineEventAttendanceMode'):online=True
    elif mode.endswith('OfflineEventAttendanceMode'):offline=True
    if online and '온라인' not in labels:labels.insert(0,'온라인')
    return {'location':' · '.join(dict.fromkeys(labels))[:250], 'country_code':countries[0] if len(set(countries))==1 else None,
            'attendance_mode':'hybrid' if online and offline else 'online' if online else 'offline' if offline else 'unknown'}

async def public_url(url):
    # Canonical identity can omit a trailing slash; a network redirect target cannot.
    canonical(url)
    url=url.strip().split('#',1)[0]
    host = urlsplit(url).hostname
    try:
        addresses = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM),timeout=10)
    except (OSError,TimeoutError):
        raise ValueError('DNS 조회 실패: 주소에 접속할 수 없습니다.')
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError('공개 인터넷 주소만 수집할 수 있습니다.')
    return url

class Fetcher:
    def __init__(self):
        self.client = httpx.AsyncClient(timeout=18, follow_redirects=False, headers={'User-Agent': USER_AGENT}, trust_env=False)
        self.robots = {}
        self.locks = {}

    async def close(self):
        await self.client.aclose()

    async def request(self, url, respect_robots=False, headers=None, allow_redirects=True):
        for _ in range(6):
            url = await public_url(url)
            if respect_robots:
                await self.allowed(url)
            async with self.client.stream('GET', url, headers=headers) as r:
                if r.is_redirect:
                    if not allow_redirects:
                        raise ValueError('공식 API 응답이 다른 주소로 이동했습니다.')
                    url = urljoin(url, r.headers.get('location', ''))
                    continue
                chunks, size = [], 0
                max_bytes=8_000_000 if urlsplit(url).hostname in ('keit.re.kr','www.keit.re.kr','lablab.ai','www.lablab.ai') else 3_000_000
                async for block in r.aiter_bytes():
                    size += len(block)
                    if size > max_bytes:
                        raise ValueError(f'페이지가 너무 큽니다. {max_bytes//1_000_000} MB 제한을 초과했습니다.')
                    chunks.append(block)
                # aiter_bytes has already decoded compression. Do not decode a second time.
                headers = {k: v for k, v in r.headers.items() if k.lower() not in ('content-encoding', 'content-length')}
                return httpx.Response(r.status_code, headers=headers, content=b''.join(chunks), request=r.request)
        raise ValueError('리다이렉트 횟수를 초과했습니다.')

    async def allowed(self, url):
        assert_collection_allowed(url)
        p = urlsplit(url)
        origin = f'{p.scheme}://{p.netloc}'
        if origin not in self.robots:
            response = await self.request(origin + '/robots.txt')
            # forms.gle treats the non-link path /robots.txt as an invalid Dynamic Link.
            # RFC 9309 2.3.1.3: unavailable robots is distinct from denied access.
            unavailable_shortlink = p.hostname == 'forms.gle' and response.status_code == 400 and 'Invalid Dynamic Link' in response.text
            if response.status_code in (404,410) or unavailable_shortlink:
                self.robots[origin] = None
            elif response.status_code >= 400:
                raise ValueError(f'robots.txt 확인 실패 (HTTP {response.status_code})')
            else:
                parser = RobotFileParser()
                parser.parse(response.text.splitlines())
                self.robots[origin] = parser
        parser = self.robots[origin]
        if parser and not parser.can_fetch(USER_AGENT, url):
            raise ValueError('robots.txt에서 자동 수집을 허용하지 않습니다.')

    async def github_api(self, url, *, raw=False):
        """Read the documented GitHub REST API with its own access and rate limits."""
        parsed = urlsplit(url)
        issue_path = r'/repos/(?:apache/airflow|explyt/spring-plugin)/issues/\d+(?:/(?:comments|timeline))?'
        from .official_programs import CNCF_API, CNCF_PATH, CNCF_TREE
        program_document = url.startswith(CNCF_API) and re.fullmatch(CNCF_PATH, url[len(CNCF_API):])
        if parsed.scheme != 'https' or parsed.netloc != 'api.github.com' or not (
            (raw and program_document) or (not raw and (
                url == CNCF_TREE or parsed.path == '/search/issues' or re.fullmatch(issue_path, parsed.path)))
        ):
            raise ValueError('지원하지 않는 GitHub API 주소')
        assert_collection_allowed(url)
        headers = {'Accept': 'application/vnd.github.raw+json' if raw else 'application/vnd.github+json'}
        token = os.environ.get('RADAR_GITHUB_API_TOKEN')
        if token:
            headers['Authorization'] = 'Bearer ' + token
        async with self.locks.setdefault(parsed.hostname, asyncio.Lock()):
            response = await self.request(url, headers=headers, allow_redirects=False)
            await asyncio.sleep(.6)
            return response

    async def page(self, url):
        url = await public_url(url)
        host = urlsplit(url).hostname
        lock = self.locks.setdefault(host, asyncio.Lock())
        async with lock:
            for attempt in range(2):
                try:
                    response = await self.request(url, respect_robots=True)
                    break
                except httpx.TimeoutException:
                    if attempt:raise
                    await asyncio.sleep(1)
            await asyncio.sleep(.6)
            from .route_resolver import observe
            observe(self, response)
            return response

def json_nodes(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from json_nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from json_nodes(child)

def parse_page(html, url, previous, observation=None):
    soup = BeautifulSoup(html, 'html.parser')
    e = dict(previous)
    e.pop('recruitment_basis', None)
    # An old form can remain open after the organizer removes it from the post.
    # Derive the application route again from this response, never its history.
    e.pop('application_url', None)
    nodes = []
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            nodes.extend(json_nodes(json.loads(script.string or script.get_text())))
        except (ValueError, TypeError):
            continue
    events = [n for n in nodes if any(str(t).endswith('Event') for t in (n.get('@type') if isinstance(n.get('@type'), list) else [n.get('@type', '')]))]
    # A collection page's many events must never be mistaken for one event detail.
    structured = events[0] if len(events) == 1 else {}
    for tag in soup.select('script,style,nav,footer,header,noscript'):
        tag.decompose()
    text = soup.get_text(' ', strip=True)
    lines = soup.get_text('\n', strip=True).splitlines()
    participant_sections = []
    for i, line in enumerate(lines):
        match = re.fullmatch(r'\s*(?:참가\s*자격|지원\s*자격|참가\s*대상|모집\s*대상|신청\s*자격)\s*[:：]?\s*(.{0,250})', line)
        if match:
            value = match[1].strip() or (lines[i+1].strip() if i+1 < len(lines) else '')
            if value:
                participant_sections.append(value[:250])
    e['eligibility_target'] = ' / '.join(participant_sections)[:1500]
    description = soup.select_one('meta[property="og:description"],meta[name="description"]')
    title = soup.select_one('meta[property="og:title"]')
    board_title=soup.select_one('h2.title') if urlsplit(url).hostname in ('keit.re.kr','www.keit.re.kr') and 'act=view' in urlsplit(url).query else None
    if board_title:
        e['title']=board_title.get_text(' ',strip=True)[:200]
    elif structured.get('name'):
        e['title'] = str(structured['name'])[:300]
    elif title and title.get('content'):
        e['title'] = title['content'][:300]
    elif soup.title and soup.title.string:
        e['title'] = soup.title.string[:300]
    if urlsplit(url).hostname=='cs.kaist.ac.kr' and re.search(r'(?:^|&)id=\d+(?:&|$)',urlsplit(url).query):
        label=soup.find('strong',string=re.compile(r'^Title$'))
        if label and label.parent.find_next_sibling('p'):
            e['title']=label.parent.find_next_sibling('p').get_text(' ',strip=True)[:200]
        date_match=re.search(r'\bOn\s+\w+\s+([A-Za-z]+ \d{1,2}, \d{4})',text)
        if date_match:
            from datetime import datetime
            try:
                day=datetime.strptime(date_match[1],'%B %d, %Y').date().isoformat()
                e['start_at']=day;e['end_at']=day
            except ValueError:pass
    parsed_url = urlsplit(url)
    e.pop('program_topics', None)
    if parsed_url.hostname=='events.linuxfoundation.org' and structured:
        from .official_programs import linux_foundation_topics
        topics=linux_foundation_topics(structured)
        if topics:e['program_topics']=topics
    if parsed_url.hostname == 'pytorch.org' and parsed_url.path.rstrip('/') == '/event/pytorch-2-15-release-live-qa':
        event_date = soup.select_one('abbr.tribe-events-start-date[title]')
        if event_date and re.fullmatch(r'\d{4}-\d{2}-\d{2}', event_date['title']) and parse_date(event_date['title']):
            e.update(start_at=event_date['title'], end_at=event_date['title'])
    if len(e['title']) > 90 and previous.get('title') and previous['title'] != urlsplit(url).hostname:
        e['title'] = previous['title']
    linkareer_detail=(urlsplit(url).hostname or '').removeprefix('www.')=='linkareer.com' and bool(re.fullmatch(r'/activity/\d+/?',urlsplit(url).path))
    if linkareer_detail:e['title']=activity_title(e['title'])
    if description and description.get('content'):
        e['summary'] = description['content'][:700]
    elif structured.get('description'):
        e['summary'] = BeautifulSoup(str(structured['description']), 'html.parser').get_text(' ', strip=True)[:700]
    for key, field in [('startDate', 'start_at'), ('endDate', 'end_at')]:
        raw_value = str(structured.get(key) or '').strip()
        value = parse_date(raw_value)
        if value:
            e[field] = raw_value if re.fullmatch(r'\d{4}-\d{2}-\d{2}', raw_value) else value.isoformat()
    organizer = structured.get('organizer')
    if isinstance(organizer, dict):
        e['organizer'] = str(organizer.get('name') or e.get('organizer') or '')
    if structured.get('location') or structured.get('eventAttendanceMode'):
        facts=location_facts(structured)
        if facts['location']:e.update(facts)
    offers = structured.get('offers') or []
    offers = [offers] if isinstance(offers, dict) else offers
    offers = [o for o in offers if isinstance(o, dict)] if isinstance(offers, list) else []
    active = []
    for offer in offers:
        start = parse_date(offer.get('validFrom') or offer.get('availabilityStarts'))
        end = parse_date(offer.get('validThrough') or offer.get('availabilityEnds'), True)
        if (not start or start <= now()) and (not end or end > now()):
            active.append(offer)
    deadlines = [parse_date(o.get('validThrough') or o.get('availabilityEnds'), True) for o in offers]
    # Never turn startDate into a registration deadline.
    if deadlines and all(deadlines):
        e['apply_deadline'] = max(deadlines).isoformat()
    if offers and all(str(o.get('price')) in ('0', '0.0', '0.00') for o in offers):
        e['price'] = '무료'
    elif offers and offers[0].get('price') is not None:
        e['price'] = str(offers[0]['price']) + ' ' + str(offers[0].get('priceCurrency', ''))
    controls = []
    for el in soup.select('a[href], button, input[type="submit"]'):
        label = el.get_text(' ', strip=True) or el.get('value', '')
        if re.fullmatch(r'.{0,20}(신청하기|참가 신청|등록하기|RSVP|Register|Get Tickets|Request to Join|Join Waitlist).{0,20}', label, re.I):
            actionable = el.name != 'a' or (el.get('href') and not el['href'].startswith(('#', 'javascript:')))
            if actionable and not el.has_attr('disabled') and el.get('aria-disabled') != 'true' and not el.has_attr('hidden'):
                controls.append((label, el.get('href')))
    if observation is not None:
        controls=[(c['label'],c.get('href')) for c in observation.get('controls',[])
                  if not c['disabled'] and re.search(r'신청|등록|RSVP|Register|Get Tickets|Request to Join|Waitlist',c['label'],re.I)]
    availability = [str(o.get('availability', '')).split('/')[-1] for o in active]
    status = 'CHECK_REQUIRED'
    evidence = '페이지 열람 성공. 현재 접수 가능 여부를 확정할 구조화 정보가 부족합니다.'
    # Look at event status and actionable controls, not unrelated text elsewhere on the page.
    signals = ' '.join(label for label, _ in controls)
    closed_controls = [el.get_text(' ', strip=True) for el in soup.select('button,[role="button"]')]
    if observation is not None:
        closed_controls=[c['label'] for c in observation.get('controls',[]) if c.get('tag')!='a']
    if 'EventCancelled' in str(structured.get('eventStatus', '')):
        status, evidence = 'CLOSED', '공식 Event 구조화 데이터: 행사 취소'
    elif offers and all(str(o.get('availability', '')).endswith('SoldOut') for o in offers):
        status, evidence = 'SOLD_OUT', '공식 티켓 구조화 데이터: 모든 티켓 SoldOut'
    elif any(re.fullmatch(r'\s*(매진|Sold Out)\s*', x, re.I) for x in closed_controls):
        status,evidence='SOLD_OUT','신청 영역에 매진 표시 확인'
    elif any(re.fullmatch(r'\s*(모집 마감|접수 종료|신청 마감|Registration Closed|매진|Sold Out)\s*', x, re.I) for x in closed_controls):
        status, evidence = 'CLOSED', '신청 영역에 마감/종료 표시 확인'
    elif re.search(r'Waitlist|대기신청|대기 신청', signals, re.I):
        status, evidence = 'WAITLIST', '활성 대기신청 버튼 확인. 일반 신청과 구분합니다.'
    elif structured and 'InStock' in availability and controls:
        status, evidence = 'OPEN', '개별 Event 구조화 데이터의 유효 티켓 InStock + 활성 신청 버튼 확인'
    deadline = parse_date(e.get('apply_deadline'), True)
    ended = parse_date(e.get('end_at') or e.get('start_at'), True)
    if (deadline and deadline <= now()) or (ended and ended <= now()):
        status, evidence = 'CLOSED', '확인된 접수 마감 또는 행사 일정이 지났습니다.'
    for _, href in controls:
        if href and not href.startswith(('#', 'javascript:')):
            try:
                e['application_url'] = canonical(urljoin(url, href))
                break
            except ValueError:
                pass
    if status in ('OPEN', 'WAITLIST'):
        application = e.get('application_url')
        # Cross-page forms need their own verifier; do not claim they are accepting submissions.
        if application and canonical(application) != canonical(url):
            status, evidence = 'CHECK_REQUIRED', evidence + ' / 외부 또는 별도 신청폼의 접수 상태는 추가 확인 필요'
    detected_categories = list(dict.fromkeys(previous.get('categories', []) + categories(e['title'] + ' ' + e.get('summary', ''))))
    if len(detected_categories) > 1 and 'General' in detected_categories:
        detected_categories.remove('General')
    detected_type = activity_type(e['title'],fallback='other' if linkareer_detail else 'conference')
    if re.search(r'github\.com/.+/issues/\d+', url):
        detected_type = 'oss_issue'
    elif detected_type == 'conference' and not linkareer_detail:
        detected_type = previous.get('activity_type', 'conference')
    e.update(status=status, evidence=evidence, last_verified_at=iso_now(),
             content_hash=hashlib.sha256(text.encode()).hexdigest(),
             categories=detected_categories, activity_type=detected_type)
    return e, text[:12000]

def store_raw(html):
    # Production keeps extracted facts and a hash, not copies of members' posts.
    if os.environ.get('RADAR_STORE_RAW') != '1':return None
    digest=hashlib.sha256(html.encode()).hexdigest()
    folder=Path(__file__).resolve().parent.parent/'data'/'raw'
    folder.mkdir(parents=True,exist_ok=True)
    target=folder/(digest+'.html.gz')
    if not target.exists():target.write_bytes(gzip.compress(html.encode('utf-8')))
    return str(target.relative_to(folder.parent))

async def _verify_page(event, fetcher, renderer=None):
    e = dict(event)
    e.pop('browser_error',None)
    if e.get('needs_recheck') and e.get('discovered_deadline'):
        e['previous_deadline']=e.get('apply_deadline')
        e['apply_deadline']=e['discovered_deadline']
        e['status']='CHECK_REQUIRED'
        e['needs_recheck']=False
    raw=''
    try:
        from .official_programs import lf_registration, sesac_course_url, verify_linked_sesac, verify_program, verify_sesac_course
        from .open_calls import verify_open_call
        if e.get('discovery_source') == 'seoul_night_hackathon':
            from .contest_sources import verify_seoul_hackathon
            return await verify_seoul_hackathon(e, fetcher), ''
        if e.get('discovery_source') == 'seoul_economy_rss':
            from .contest_sources import verify_mediahub
            return await verify_mediahub(e, fetcher), ''
        if e.get('discovery_source') == 'mois_contests':
            from .contest_sources import verify_mois
            return await verify_mois(e, fetcher), ''
        if e.get('discovery_source') == 'sesac_courses':
            return await verify_sesac_course(e, sesac_course_url(e['canonical_url']), fetcher), ''
        program = await verify_open_call(e, fetcher) or await verify_program(e, fetcher)
        if program is not None:
            return program, ''
        from .verifiers import verify_github, site_markers, check_external
        from .recruitment import recruitment_facts, VERSION
        if e.get('activity_type')=='oss_issue' and 'github.com/' in e['canonical_url']:
            result=await verify_github(e,fetcher)
            if result:return result,result.get('summary','')
        response = await fetcher.page(e['canonical_url'])
        if response.status_code in (404, 410):
            e.update(status='DEAD', evidence=f'원문 HTTP {response.status_code}', last_verified_at=iso_now())
            raw = ''
        elif response.status_code >= 400:
            raise ValueError(f'원문 접근 실패 (HTTP {response.status_code}). 기존 정보를 보존합니다.')
        elif 'html' not in response.headers.get('content-type', ''):
            raise ValueError('HTML 상세페이지가 아닙니다. 원문에서 확인해 주세요.')
        else:
            html=response.text
            e, raw = parse_page(html, str(response.url), e)
            official = await verify_linked_sesac(e, html, fetcher)
            if official is not None:
                return official, ''
            e['verification_method']='http'
            e['raw_snapshot']=store_raw(html)
            e=site_markers(e,html)
            e=recruitment_facts(e,html)
            from .club_pages import sopt_recruit_page
            known_dynamic=any((urlsplit(e['canonical_url']).hostname or '').endswith(h) for h in ('event-us.kr','holaworld.io','daker.ai','meetup.com','letspl.me','ticketa.co','partiful.com')) or sopt_recruit_page(e['canonical_url'])
            expired=(parse_date(e.get('apply_deadline'),True) or now())<now() if e.get('apply_deadline') else False
            if renderer and not expired and known_dynamic and e['status'] not in ('CLOSED','DEAD','SOLD_OUT'):
                try:
                    page=await asyncio.wait_for(renderer.render(e['canonical_url']),timeout=55 if sopt_recruit_page(e['canonical_url']) else 25)
                    if page['http_status'] and page['http_status']>=400:
                        raise ValueError(f'브라우저 접속 HTTP {page["http_status"]}')
                    if re.search(r'Just a moment|Checking your browser|Access denied|보안 확인',page.get('title',''),re.I):
                        raise ValueError('사이트 접근 확인 화면입니다. 자동으로 우회하지 않습니다.')
                    html=page['html']
                    e,raw=parse_page(html,page['url'],e,observation=page)
                    e=site_markers(e,html,page['text'])
                    e=recruitment_facts(e,html,page)
                    e.update(verification_method='browser',raw_snapshot=store_raw(html))
                except Exception as exc:
                    e['browser_error']=(str(exc) or type(exc).__name__)[:300]
                    if sopt_recruit_page(e['canonical_url']):
                        e['last_verified_at']=event.get('last_verified_at')
                        raise ValueError('SOPT 모집 화면 확인 지연: '+e['browser_error']) from exc
            deadline_conflict=e.pop('_recruitment_deadline_conflict',False)
            if not deadline_conflict and e['status'] not in ('CLOSED','SOLD_OUT','DEAD'):
                if e.get('discovery_source') == 'lf_calendar':
                    e=await lf_registration(e,fetcher)
                else:
                    e=await check_external(e,html,renderer,fetcher)
            e['failure_count']=0
            e['error_kind']=None
            deferred='한도에 도달' in e.get('browser_error','') or any('한도에 도달' in c.get('evidence','') for c in e.get('application_checks',[]))
            e['verification_version']=1 if deferred else VERSION
            if e.get('discovery_source') == 'hackalendar':
                e['verification_url'] = str(response.url)
    except (httpx.HTTPError, ValueError, OSError, KeyError, TypeError) as exc:
        e.update(status='CHECK_REQUIRED', evidence=str(exc) or type(exc).__name__,
                 failure_count=event.get('failure_count',0)+1,error_kind='access' if 'robots' in str(exc) else 'network')
        raw = ''
    e['last_checked_at'] = iso_now()
    return e, raw


ALTERNATIVE_ROUTES=json.loads((Path(__file__).parent/'alternative-sources.json').read_text(encoding='utf-8'))

async def verify(event, fetcher, renderer=None):
    assert_event_collection_allowed(event)
    from .route_resolver import resolve, routing, needs_alternative
    if event.get('_manual_route'):
        from .route_resolver import verify_manual
        return await verify_manual(event,fetcher,renderer,_verify_page)
    route=next((r for r in ALTERNATIVE_ROUTES if canonical(r['original_url'])==canonical(event['canonical_url'])),None)
    if not route:
        previous=event.get('collection_route') or {}
        if previous.get('state')=='alternate':
            return await resolve(event,fetcher,renderer,_verify_page,event)
        result,raw=await _verify_page(event,fetcher,renderer)
        if result.get('verification_method')=='sesac_official':
            result['collection_route']=routing(event,'direct',result['verification_url'],
                                               proof=event['canonical_url'],reason='게시글이 연결한 동일한 새싹 공식 과정 확인')
            return result,raw
        # A deleted individual community post has no annual-event replacement.
        # Preserve its explicit HTTP 404/410 verdict instead of an endless review.
        from .recruitment import community_post
        if result.get('status')=='DEAD' and community_post(event['canonical_url']):
            result.update(failure_count=0, verification_version=2)
            result['collection_route']=routing(event,'direct',event['canonical_url'],reason='개별 모집글 삭제(HTTP 404/410) 확인 · 수집 종료')
            return result,raw
        if needs_alternative(result,event):
            return await resolve(event,fetcher,renderer,_verify_page,result)
        result['collection_route']=routing(event,'direct',event['canonical_url'],reason='등록 원문 확인' if not result.get('failure_count') else '일시적 오류 · 지연 재시도')
        return result,raw
    if route['mode']=='review':
        return {**event,'status':'CHECK_REQUIRED','failure_count':1,'evidence':'대체 원문 점검 필요: '+route['reason'],
                'collection_route':routing(event,'review',reason=route['reason'])},''
    original=event['canonical_url']
    candidate={**event,'canonical_url':route['url'],'status':'CHECK_REQUIRED','last_verified_at':None}
    proof=route.get('proof_url') or route['url']
    if route.get('adapter') in ('awskrug_community_day','adopt_ai_notice'):
        try:
            if route['adapter']=='adopt_ai_notice':
                from .contest_sources import verify_adopt_ai_notice
                result=await verify_adopt_ai_notice(candidate,original,fetcher)
            else:
                from .official_programs import awskrug_community_day
                result=await awskrug_community_day(candidate,fetcher)
            raw=''
        except (httpx.HTTPError, ValueError, OSError):
            return await resolve(event,fetcher,renderer,_verify_page,event,
                                 [dict(url=proof,outcome='unavailable',reason='공식 주최자 공지에서 해당 회차의 일정 확인 실패')])
    else:
        result,raw=await _verify_page(candidate,fetcher,renderer)
    text=' '.join((result.get('title','')+' '+raw).lower().split())
    if result.get('failure_count') or not all(m in text for m in route['markers']):
        return await resolve(event,fetcher,renderer,_verify_page,result,[dict(url=route['url'],outcome='unavailable' if result.get('failure_count') else 'mismatch',reason='등록 대체 원문의 접근 또는 행사 식별 실패')])
    result.update(canonical_url=original,verification_url=route['url'],source=route['provider'])
    result['collection_route']=routing(event,'alternate',route['url'],proof,route['reason'],[dict(url=route['url'],outcome='confirmed',reason='사전 검토한 공식 경로 · 행사 식별 문구 재확인')])
    result['evidence']='공식 대체 원문 확인: '+route['url']+' / '+result['evidence']
    if route.get('informational_only') and result['status'] not in ('CLOSED','DEAD','SOLD_OUT'):
        result['status']='CHECK_REQUIRED'
        result['evidence']+=' / 서울 행사 안내 확인. 글로벌 등록 사이트의 신청 가능 여부는 확인하지 못했습니다.'
    return result,raw
