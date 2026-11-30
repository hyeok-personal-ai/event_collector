"""Read recruitment and schedule facts from official organizer sources."""
import re
from calendar import monthrange
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup

from .core import KST, iso_now, new_event, now
from .recruitment import VERSION, community_post, post_content

DALE_URL = 'https://dalestudy.com/programs'
CNCF_TREE = 'https://api.github.com/repos/cncf/mentoring/git/trees/main?recursive=1'
CNCF_API = 'https://api.github.com/repos/cncf/mentoring/contents/'
CNCF_DOCS = 'https://github.com/cncf/mentoring/blob/main/'
CNCF_PATH = r'programs/lfx-mentorship/(20\d{2})/\d{2}-[A-Za-z]{3}-([A-Za-z]{3})/README\.md'
DATE = r'(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), ([A-Z][a-z]{2}) (\d{1,2}), (\d{2}:\d{2}) UTC'
MONTHS = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()
AWSKRUG_NOTICE = 'https://www.awskr.org/'
AWSKRUG_COMMUNITY_DAY = 'https://communityday.awskr.org/'
SESAC_ORIGIN = 'https://sesac.seoul.kr'
SESAC_DETAIL = '/sesac/course/offline/courseDetail.do'
SESAC_LIST = SESAC_ORIGIN + '/sesac/course/offline/courseList.do'
SESAC_RECRUITING_LIST = SESAC_LIST + '?searchRcrtStts=RECRUITING'
LF_PROGRAM_TOPICS = {
    'Overture Maps': r'\bOverture (?:Maps|Member Summit)\b',
    '자동차용 Linux': r'\bAutomotive (?:Grade )?Linux\b|\bAGL All Member Meeting\b',
    'PyTorch': r'\bPyTorch\b',
    'AI 에이전트': r'\bagentic\b|\bAI agents?\b',
    'MCP': r'\bMCP\b|\bMCPCon\b|\bModel Context Protocol\b',
    'Kubernetes': r'\bKubernetes\b',
    '임베디드 Linux': r'\bembedded Linux\b',
    '클라우드 네이티브': r'\bcloud[ -]native\b',
    '오픈소스 거버넌스': r'\bopen[- ]source governance\b',
}


def linux_foundation_topics(structured):
    text=BeautifulSoup(str(structured.get('name') or '')+' '+str(structured.get('description') or ''),
                       'html.parser').get_text(' ',strip=True)
    return [label for label,pattern in LF_PROGRAM_TOPICS.items() if re.search(pattern,text,re.I)][:4]


async def awskrug_community_day(event, fetcher):
    response = await fetcher.page(AWSKRUG_NOTICE)
    response.raise_for_status()
    if str(response.url) != AWSKRUG_NOTICE:
        raise ValueError('AWSKRUG 공식 공지 주소가 달라졌습니다.')
    dates = set()
    for heading in BeautifulSoup(response.text, 'html.parser').select('h2'):
        if not re.fullmatch(r'AWS Community Day 2026(?:에 초대합니다!?)?', heading.get_text(' ', strip=True), re.I):
            continue
        card = heading.parent
        if not any(urljoin(AWSKRUG_NOTICE, link['href']).rstrip('/') == AWSKRUG_COMMUNITY_DAY.rstrip('/')
                   for link in card.select('a[href]')):
            continue
        for line in card.select('strong,p'):
            match = re.match(r'^(\d{1,2})월\s+(\d{1,2})일\s*:', line.get_text(' ', strip=True))
            if match:
                dates.add(datetime(2026, *map(int, match.groups()), tzinfo=KST))
    if len(dates) != 1:
        raise ValueError('AWSKRUG 공식 공지에서 2026년 행사 날짜를 확인하지 못했습니다.')
    date = dates.pop()
    result = program_verdict(event, 'AWS Community Day Seoul 2026', 'conference',
                             'CLOSED' if now() >= date + timedelta(days=1) else 'CHECK_REQUIRED',
                             'AWSKRUG 공식 공지의 개최일 확인 · 신청 상태는 별도', AWSKRUG_COMMUNITY_DAY)
    result.update(start_at=date.date().isoformat(), end_at=date.date().isoformat(), application_url=None)
    return result


def dale_programs(html):
    records = []
    for card in BeautifulSoup(html, 'html.parser').select('a.card-link[href]'):
        path = card['href']
        if not re.fullmatch(r'/programs/[a-z0-9-]+', path):
            continue
        title, badge = card.select_one('strong'), card.select_one('.program-card-head > span:last-child')
        if not title or not badge:
            continue
        title = title.get_text(' ', strip=True)
        kind = 'study' if title.endswith('스터디') else 'project' if path == '/programs/daleui' else None
        if kind:
            records.append((urljoin(DALE_URL, path), title, kind, badge.get_text(' ', strip=True)))
    if not records:
        raise ValueError('달레 스터디 공식 프로그램 카드 또는 모집 상태를 찾지 못했습니다.')
    return records


def dale_is_open(badge):
    return bool(re.fullmatch(r'(?:상시 모집|(?:\d+기 )?모집\s*중)', badge))


async def dale_listing(fetcher):
    response = await fetcher.page(DALE_URL)
    response.raise_for_status()
    if str(response.url).rstrip('/') != DALE_URL:
        raise ValueError('달레 스터디 공식 목록 주소가 변경되었습니다.')
    return dale_programs(response.text)


def cncf_window(markdown, year):
    row = re.search(r'^\|\s*Mentee Applications Open\s*\|([^|]+)\|', markdown, re.M)
    dates = re.fullmatch(DATE + r'\s*[-–—]\s*' + DATE, row[1].strip()) if row else None
    if not dates:
        return None
    def timestamp(month, day, clock):
        hour, minute = map(int, clock.split(':'))
        return datetime(year, MONTHS.index(month) + 1, int(day), hour, minute, tzinfo=timezone.utc)
    start, end = timestamp(*dates.groups()[:3]), timestamp(*dates.groups()[3:])
    return (start, end) if start < end else None


def cncf_paths(payload, current):
    if payload.get('truncated') or not isinstance(payload.get('tree'), list):
        raise ValueError('CNCF 공식 문서 목록을 전부 읽지 못했습니다.')
    paths = []
    for item in payload['tree']:
        match = re.fullmatch(CNCF_PATH, item.get('path', '')) if item.get('type') == 'blob' else None
        if not match or int(match[1]) not in (current.year - 1, current.year, current.year + 1) or match[2] not in MONTHS:
            continue
        year, month = int(match[1]), MONTHS.index(match[2]) + 1
        last_day = datetime(year, month, monthrange(year, month)[1], tzinfo=KST)
        if last_day.date() >= (current - timedelta(days=30)).date():
            paths.append(item['path'])
    return sorted(paths, reverse=True)[:8]


async def verify_program(event, fetcher):
    url = event['canonical_url']
    if url.startswith(DALE_URL + '/') and re.fullmatch(r'/programs/[a-z0-9-]+', urlsplit(url).path):
        record = next((r for r in await dale_listing(fetcher) if r[0] == url), None)
        if not record:
            raise ValueError('달레 스터디 공식 목록에서 프로그램을 확인하지 못했습니다.')
        _, title, kind, badge = record
        status = 'OPEN' if dale_is_open(badge) else 'CHECK_REQUIRED'
        if re.fullmatch(r'(?:\d+기 )?모집\s*(?:마감|완료)', badge):
            status = 'CLOSED'
        evidence = '달레 스터디 공식 목록의 프로그램 상태: ' + badge
        return program_verdict(event, title, kind, status, evidence, DALE_URL)

    match = re.fullmatch(CNCF_PATH, url.removeprefix(CNCF_DOCS)) if url.startswith(CNCF_DOCS) else None
    if not match:
        return None
    response = await fetcher.github_api(CNCF_API + match[0], raw=True)
    response.raise_for_status()
    window = cncf_window(response.text, int(match[1]))
    if not window:
        raise ValueError('CNCF 공식 일정에서 시간대가 명시된 멘티 지원 기간을 확인하지 못했습니다.')
    start, end = window
    current = now()
    status = 'CLOSED' if current >= end else 'OPEN' if current >= start else 'CHECK_REQUIRED'
    title = 'CNCF LFX 멘토링 · ' + match[0].split('/')[-2] + ' (' + match[1] + ')'
    result = program_verdict(event, title, 'project', status, 'CNCF 공식 멘티 지원 일정(UTC) 확인', url,
                             apply_deadline=end.astimezone(KST).isoformat())
    if current < start:
        # Recheck every daily batch until the announced application window opens.
        result['verification_version'] = 1
    return result


def program_verdict(event, title, kind, status, evidence, verification_url, apply_deadline=None):
    checked = iso_now()
    result = dict(event, title=title, activity_type=kind, status=status, evidence=evidence,
                  apply_deadline=apply_deadline, last_verified_at=checked, last_checked_at=checked,
                  verification_url=verification_url, failure_count=0, error_kind=None,
                  verification_version=VERSION, application_url=event['canonical_url'])
    if status == 'OPEN':
        result['recruitment_basis'] = 'listing'
    else:
        result.pop('recruitment_basis', None)
    return result


def sesac_course_url(value):
    url = urlsplit(value)
    numbers = parse_qs(url.query).get('crsSn', [])
    if (url.scheme == 'https' and url.netloc == 'sesac.seoul.kr' and url.path == SESAC_DETAIL
            and len(numbers) == 1 and re.fullmatch(r'\d+', numbers[0])):
        return f'{SESAC_ORIGIN}{SESAC_DETAIL}?crsSn={numbers[0]}'
    return None


async def sesac_listing(fetcher):
    items = {}
    visited = set()
    total_pages = None
    for page in range(1, 21):
        response = await fetcher.page(f'{SESAC_RECRUITING_LIST}&cPage={page}')
        response.raise_for_status()
        listing = urlsplit(str(response.url))
        if (listing._replace(query='', fragment='').geturl() != SESAC_LIST
                or parse_qs(listing.query).get('searchRcrtStts') != ['RECRUITING']):
            raise ValueError('새싹 공식 과정 목록 주소가 달라졌습니다.')
        document = BeautifulSoup(response.text, 'html.parser')
        cards = document.select('a[href*="courseDetail.do"]')
        if not cards:
            if page == 1 and any(p.get_text(' ', strip=True) == '조회된 결과가 없습니다.'
                                 for p in document.select('.explain-area p.text01')):
                return []
            raise ValueError('새싹 공식 과정 목록에서 과정 카드를 확인하지 못했습니다.')
        found = set()
        announced = set()
        for card in cards:
            url = sesac_course_url(urljoin(SESAC_LIST, card['href']))
            name = card.select_one('p.tit')
            badge = card.select_one('li.clr01')
            if not url or not name or not badge:
                raise ValueError('새싹 공식 과정 카드 형식이 달라졌습니다.')
            pages = parse_qs(urlsplit(card['href']).query).get('totalPage', [])
            if len(pages) != 1 or not re.fullmatch(r'\d{1,2}', pages[0]):
                raise ValueError('새싹 공식 목록의 전체 페이지 수를 확인하지 못했습니다.')
            announced.add(int(pages[0]))
            found.add(url)
            if re.fullmatch(r'모집\s*중', badge.get_text(' ', strip=True)):
                items[url] = new_event(url, name.get_text(' ', strip=True), activity_type='other')
        if len(announced)!=1 or not page <= next(iter(announced)) <= 20 or visited.intersection(found):
            raise ValueError('새싹 공식 목록의 페이지 구분을 확인하지 못했습니다.')
        if total_pages is not None and total_pages not in announced:
            raise ValueError('새싹 공식 목록의 전체 페이지 수가 수집 중 변경됐습니다.')
        total_pages = announced.pop()
        visited.update(found)
        if page == total_pages:
            return list(items.values())
    raise ValueError('새싹 공식 목록의 마지막 페이지를 확인하지 못했습니다.')


async def verify_linked_sesac(event, html, fetcher):
    title = event['title']
    if not community_post(event['canonical_url']) or not re.search(r'SeSAC|새싹', title, re.I):
        return None
    links = {sesac_course_url(link['href'])
             for link in post_content(html, event['canonical_url']).select('a[href]')}
    links.discard(None)
    if len(links) != 1:
        return None
    return await verify_sesac_course(event, links.pop(), fetcher, linked=True)


async def verify_sesac_course(event, official_url, fetcher, linked=False):
    if not official_url:
        raise ValueError('새싹 공식 과정 주소를 확인하지 못했습니다.')
    response = await fetcher.page(official_url)
    response.raise_for_status()
    if str(response.url) != official_url:
        raise ValueError('새싹 공식 과정 주소가 변경됐습니다.')
    page = BeautifulSoup(response.text, 'html.parser')
    headline = page.select_one('.box-area.headline .title')
    course = re.fullmatch(r'\(([^\d/]+)\s*(\d+)기[^)]*\)\s*(.+?)\s*과정', headline.get_text(' ', strip=True)) if headline else None
    compact = lambda value: re.sub(r'\s+', '', value).casefold()
    if linked and (not course or any(compact(part) not in compact(event['title']) for part in (course[1], course[2]+'기', course[3]))):
        raise ValueError('게시글과 새싹 공식 과정의 캠퍼스·기수·과정명을 대조하지 못했습니다.')
    if not headline:
        raise ValueError('새싹 공식 과정명을 확인하지 못했습니다.')
    ranges = {}
    for row in page.select('tr'):
        label, value = row.select_one('th'), row.select_one('td')
        if not label or not value:
            continue
        name = compact(label.get_text(' ', strip=True))
        span = re.fullmatch(r'(20\d\d\.\d\d\.\d\d)\s*[-~–]\s*(20\d\d\.\d\d\.\d\d)', value.get_text(' ', strip=True))
        if name in ('모집기간','교육기간') and span:
            dates = tuple(datetime.strptime(value, '%Y.%m.%d').date() for value in span.groups())
            if dates[0] <= dates[1]:
                ranges.setdefault(name, set()).add(dates)
    if any(len(ranges.get(label, ())) != 1 for label in ('모집기간','교육기간')):
        raise ValueError('새싹 공식 과정의 모집 기간과 교육 기간을 확인하지 못했습니다.')
    opens, deadline = next(iter(ranges['모집기간']))
    starts, ends = next(iter(ranges['교육기간']))
    today = now().date()
    active = any(button.get_text(strip=True) == '수강신청' and not button.has_attr('disabled')
                 and button.get('aria-disabled') != 'true' for button in page.select('button.ga-apply-btn'))
    status = 'CLOSED' if today > deadline else 'OPEN' if opens <= today and active else 'CHECK_REQUIRED'
    result = program_verdict(event, headline.get_text(' ', strip=True), 'other', status,
                             '새싹 공식 과정의 모집 기간과 수강신청 표시 확인',
                             official_url, apply_deadline=deadline.isoformat())
    result.update(start_at=starts.isoformat(), end_at=ends.isoformat(),
                  source='청년취업사관학교 새싹', organizer='청년취업사관학교 새싹', location='서울',
                  verification_method='sesac_official',
                  application_url=official_url if status == 'OPEN' else None)
    return result


async def lf_registration(event, fetcher):
    url = event['canonical_url']
    if not re.fullmatch(r'https://events\.linuxfoundation\.org/[a-z0-9]+(?:-[a-z0-9]+)*', url):
        return event
    registration = url + '/register/'
    response = await fetcher.page(registration)
    if response.status_code == 404 or str(response.url).rstrip('/') != registration.rstrip('/'):
        return event
    response.raise_for_status()
    links = BeautifulSoup(response.text, 'html.parser').select('main a[href]')
    statuses = set()
    for link in links:
        destination = urlsplit(link['href'])
        if destination.scheme != 'https' or destination.netloc != 'register.linuxfoundation.org' or destination.path in ('', '/'):
            continue
        if link.get('aria-disabled') == 'true' or link.has_attr('disabled'):
            continue
        label = link.get_text(' ', strip=True).strip('!').lower()
        if label == 'register now':
            statuses.add('OPEN')
        elif label in ('registration is sold out', 'sold out'):
            statuses.add('SOLD_OUT')
        elif label in ('registration is closed', 'registration closed'):
            statuses.add('CLOSED')
    if len(statuses) == 1:
        status = statuses.pop()
        event.update(status=status, application_url=registration, verification_url=registration,
                     evidence='Linux Foundation 공식 등록 페이지에서 ' + {'OPEN':'신청 버튼', 'SOLD_OUT':'매진 표시','CLOSED':'접수 마감 표시'}[status] + ' 확인')
        event.pop('recruitment_basis', None)
        if status == 'OPEN':
            event['recruitment_basis'] = 'listing'
    return event
