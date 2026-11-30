"""Source catalog, public-list collectors and optional search API discovery."""
import asyncio
import json
import os
import re
from dataclasses import dataclass, asdict, replace
from urllib.parse import urljoin, urlsplit
from bs4 import BeautifulSoup
from .core import new_event, canonical, categories, activity_type, iso_now, now
from .importers import parse_dev_event
from .collector import DEV_EVENT_URL, json_nodes
from .access_policy import assert_collection_allowed
from .official_programs import CNCF_DOCS, CNCF_PATH, CNCF_TREE, DALE_URL, SESAC_RECRUITING_LIST, cncf_paths, dale_is_open, dale_listing, sesac_listing
from .open_calls import FOSDEM_CALL, FOSDEM_URL, WIKIMEDIA_URL, discover_open_calls
from .contest_sources import HACKALENDAR_URL, MOIS_URL, SEOUL_ECONOMY_RSS, SEOUL_PRESS_DATA, hackalendar_candidates, mediahub_candidates, mois_candidates, seoul_hackathon_candidate

@dataclass(frozen=True)
class Source:
    id: str
    name: str
    group: str
    url: str
    pattern: str
    dynamic: bool = False
    keyword: bool = False
    search_only: bool = False
    club: bool = False
    enabled: bool = True
    note: str = ''
    replacements: tuple = ()
    adapter: str = ''
    match_query: bool = False

SOURCES = [
    Source('club_yapp','YAPP','동아리·연합 커뮤니티','https://www.yapp.co.kr/',r'(?:www\.)?yapp\.co\.kr/.*',club=True),
    Source('club_depromeet','디프만','동아리·연합 커뮤니티','https://www.depromeet.com/recruit',r'(?:www\.)?depromeet\.com/.*',club=True),
    Source('club_sopt','SOPT','동아리·연합 커뮤니티','https://recruit.sopt.org/',r'(?:recruit\.)?sopt\.org/.*',True,club=True),
    Source('club_dnd','DND','동아리·연합 커뮤니티','https://dnd.ac/',r'dnd\.ac/.*',club=True),
    Source('club_nexters','넥스터즈','동아리·연합 커뮤니티','https://nexters.co.kr/',r'nexters\.co\.kr/.*',club=True),
    Source('club_prography','프로그라피','동아리·연합 커뮤니티','https://prography.org/',r'prography\.org/.*',club=True),
    Source('club_mashup','Mash-Up','동아리·연합 커뮤니티','https://recruit.mash-up.kr/',r'(?:recruit\.)?mash-up\.kr/.*',True,club=True),
    Source('club_cotato','코테이토','동아리·연합 커뮤니티','https://recruit.cotato.kr/',r'(?:recruit\.)?cotato\.kr/.*',True,club=True),
    Source('club_ausg','AUSG','동아리·연합 커뮤니티','https://ausg.me/',r'ausg\.me/.*',club=True),
    Source('club_sipe','SIPE','동아리·연합 커뮤니티','https://sipe.team/',r'sipe\.team/.*',True,club=True),
    Source('club_cloudclub','Cloud Club','동아리·연합 커뮤니티','https://cloudclub.kr/',r'cloudclub\.kr/.*',club=True),
    Source('dev_event','Dev-Event','행사 플랫폼',DEV_EVENT_URL,''),
    Source('eventus','이벤터스 · IT','행사 플랫폼','https://event-us.kr/search?keyword=개발자',r'event-us\.kr/[^/?]+/event/\d+',True),
    Source('onoffmix','온오프믹스 · IT','행사 플랫폼','https://onoffmix.com/event/main',r'onoffmix\.com/event/\d+',True,True),
    Source('luma','Luma · Seoul','행사 플랫폼','https://luma.com/seoul',r'luma\.com/[a-zA-Z0-9-]+$',True,True),
    Source('meetup','AWSKRUG Meetup','개발자 커뮤니티','https://www.meetup.com/awskrug/events/',r'meetup\.com/(?:ko-kr/)?[^/]+/events/\d+',True),
    Source('ticketa','Ticketaco','행사 플랫폼','https://ticketa.co/',r'ticketa\.co/(?:en/)?event/[a-zA-Z0-9]+',True,True),
    Source('partiful','Partiful','행사 플랫폼','https://partiful.com/',r'partiful\.com/e/[a-zA-Z0-9]+',True,True),
    Source('okky','OKKY 모임·스터디','스터디·프로젝트','https://okky.kr/community/gathering',r'okky\.kr/articles/\d+'),
    Source('inflearn_projects','인프런 프로젝트','스터디·프로젝트','https://www.inflearn.com/community/projects',r'inflearn\.com/projects/\d+'),
    Source('inflearn_studies','인프런 스터디','스터디·프로젝트','https://www.inflearn.com/community/studies',r'inflearn\.com/studies/\d+'),
    Source('hola','HOLA','스터디·프로젝트','https://holaworld.io/',r'holaworld\.io/study/[a-fA-F0-9]+',True),
    Source('letspl','렛플','스터디·프로젝트','https://letspl.me/project',r'letspl\.me/project/\d+',True),
    Source('teampik','TeamPIK','스터디·프로젝트','https://www.team-pik.com/',r'(?:teampik\.com|team-pik\.com)/(?:team|project|recruit)/[^/?]+',True),
    Source('disquiet','Disquiet','스터디·프로젝트','https://disquiet.io/',r'disquiet\.io/(?:post|product)/[^/?]+',True,True),
    Source('linkareer','링커리어 IT 대외활동','커리어·대회','https://linkareer.com/list/activity',r'linkareer\.com/activity/\d+',True,True),
    Source('dacon','DACON','해커톤·공모전','https://dacon.io/competitions',r'dacon\.io/competitions/(?:official|open)/\d+/overview'),
    Source('daker','DAKER','해커톤·공모전','https://daker.ai/public/hackathons',r'daker\.ai/public/hackathons/[a-zA-Z0-9-]+',True),
    Source('aifactory','AI Factory','해커톤·공모전','https://aifactory.space/competition',r'aifactory\.space/(?:competition|task)/\d+',True),
    Source('hackon','HACK:ON','해커톤·공모전','https://hackon.kr/',r'hackon\.kr/e/[a-zA-Z0-9]+',True),
    Source('lablab','lablab.ai','해커톤·공모전','https://lablab.ai/ai-hackathons',r'lablab\.ai/ai-hackathons/[a-zA-Z0-9-]+'),
    Source('devpost','Devpost','해커톤·공모전','https://devpost.com/hackathons',r'(?:[a-zA-Z0-9-]+\.devpost\.com|devpost\.com/hackathons/[^/?]+)',True,True),
    Source('devkorea','Dev Korea','개발자 커뮤니티','https://dev-korea.com/events',r'dev-korea\.com/events/[^/?]+'),
    Source('gdg','GDG Korea','개발자 커뮤니티','https://gdg.community.dev/',r'gdg\.community\.dev/events/details/[^/?]+',True,True),
    Source('pytorch','PyTorch Korea','개발자 커뮤니티','https://discuss.pytorch.kr/latest.json',r'discuss\.pytorch\.kr/t/[^/?]+/\d+',False,True),
    Source('openinfra','OpenInfra Korea','개발자 커뮤니티','https://www.meetup.com/openstack-and-open-infrastructure-korea/',r'meetup\.com/(?:ko-kr/)?[^/]+/events/\d+',True),
    Source('cncf','CNCF Events','개발자 커뮤니티','https://www.cncf.io/events/',r'cncf\.io/(?:events|kubecon-cloudnativecon-events)/[^/?]+|community\.cncf\.io/events/details/[^/?]+|events\.linuxfoundation\.org/[^/?]+'),
    Source('pycon','PyCon Korea','개발자 커뮤니티','https://pycon.kr/',r'pycon\.kr/[^/?]*(?:program|ticket|registration)[^/?]*',True),
    Source('aws','AWS Korea','기업 공식','https://aws.amazon.com/ko/events/',r'(?:aws\.amazon\.com|aws-experience\.com)/[^?#]*(?:event|summit|workshop)[^?#]*',False,True),
    Source('google','Google Developers','기업 공식','https://developers.google.com/events',r'developers\.google\.com/events/[^/?]+|gdg\.community\.dev/events/details/[^/?]+|(?:rsvp|cloudonair)\.withgoogle\.com/events/[^/?]+|cloud\.google\.com/events/[^/?]+|developer\.android\.com/events/[^/?]+'),
    Source('microsoft','Microsoft Events','기업 공식','https://events.microsoft.com/',r'events\.microsoft\.com/event/[^?#]+',True,True),
    Source('nvidia','NVIDIA Korea','기업 공식','https://www.nvidia.com/ko-kr/events/',r'nvidia\.com/[^?#]*(?:event|ai-day|gtc)[^?#]+',False,True),
    Source('mongodb','MongoDB Events','기업 공식','https://www.mongodb.com/events',r'mongodb\.com/(?:events|local)/[^/?]+'),
    Source('redis','Redis Events','기업 공식','https://redis.io/events/',r'redis\.io/(?:events|resources/webinars|resources/videos)/[^/?]+'),
    Source('redhat','Red Hat Korea','기업 공식','https://www.redhat.com/ko/events',r'redhat\.com/(?:ko|en)/(?:events|engage)/[^/?]+'),
    Source('oracle','Oracle Korea','기업 공식','https://www.oracle.com/kr/events/',r'oracle\.com/[^?#]*(?:event|webinar)[^?#]+',False,True),
    Source('jetbrains','JetBrains Events','기업 공식','https://www.jetbrains.com/company/conferences/',r'(?:jetbrains\.com|lp\.jetbrains\.com)/[^?#]*(?:event|day|conference|webinar)[^?#]*'),
    Source('openai','OpenAI Events','기업 공식','https://events.openai.com/',r'events\.openai\.com/[^/?]+',True),
    Source('meta','Meta Developers','기업 공식','https://dev.meta.ai/events',r'(?:developers\.facebook\.com|dev\.meta\.ai)/events/[^/?]+',True,search_only=True),
    Source('wanted','원티드 이벤트','커리어·대회','https://www.wanted.co.kr/events',r'(?:wanted\.co\.kr/events/[^/?]+|event\.wanted\.co\.kr/[^/?]+)',True,True),
    Source('programmers','프로그래머스','커리어·대회','https://programmers.co.kr/competitions',r'(?:career\.)?programmers\.co\.kr/competitions/\d+',True),
    Source('github_spring','GitHub · Spring Plugin','OSS','https://api.github.com/search/issues?q=repo%3Aexplyt%2Fspring-plugin+is%3Aissue+is%3Aopen+no%3Aassignee&per_page=6&sort=updated',r'github\.com/explyt/spring-plugin/issues/\d+'),
    Source('github_airflow','GitHub · Apache Airflow','OSS','https://api.github.com/search/issues?q=repo%3Aapache%2Fairflow+is%3Aissue+is%3Aopen+no%3Aassignee+label%3A%22good+first+issue%22&per_page=6&sort=updated',r'github\.com/apache/airflow/issues/\d+'),
    Source('jumpit','점핏 공개 행사','커리어·대회','https://jumpit.saramin.co.kr/',r'jumpit\.saramin\.co\.kr/(?:event|education)/[^/?]+',search_only=True),
    Source('rocketpunch','로켓펀치 공개 행사','커리어·대회','https://www.rocketpunch.com/',r'rocketpunch\.com/(?:events|event)/[^/?]+',search_only=True),
    Source('linkedin','LinkedIn 공개 행사','커리어·대회','https://www.linkedin.com/',r'linkedin\.com/events/[^/?]+',search_only=True),
    Source('government','정부·공공기관 공모전','해커톤·공모전','https://www.k-startup.go.kr/',r'[a-z0-9.-]+\.go\.kr/.+',search_only=True),
    Source('university','KAIST 전산학부 공개 세미나','대학 공개행사','https://cs.kaist.ac.kr/colloquium/',r'cs\.kaist\.ac\.kr/(?:colloquium|board/view).*'),
]

TECH = re.compile(r'개발|테크|(?<![A-Za-z])AI(?![A-Za-z])|GenAI|LLM|데이터|클라우드|백엔드|해커톤|스터디|소프트웨어|보안|코딩|프로그래|GitHub|AWS|Cloud|DevOps|Python|Spring|(?<![A-Za-z])RAG(?![A-Za-z])|OSS',re.I)

REPAIRS = {
    'linkareer':dict(url='https://linkareer.com/list/activity?filterBy_interestIDs=13&filterType=INTEREST&orderBy_direction=DESC&orderBy_field=CREATED_AT&page=1',note='공식 과학/공학/기술/IT 관심 분야의 최신 첫 페이지에서 기술 관련 후보를 찾습니다. 전체 대외활동 첫 페이지만 읽던 누락을 수정했습니다. 모든 페이지·교육·공모전·동아리 목록을 수집하는 것은 아닙니다.'),
    'meetup':dict(url='https://www.meetup.com/awskrug/',note='행사 탭의 빈 SSR 대신 공식 그룹 첫 화면의 예정 행사와 Event JSON을 읽습니다.'),
    'aifactory':dict(url='https://aifactory.space/ko/competition',pattern=r'aifactory\.space/(?:ko/|en/)?(?:competitions|competition|task)/\d+',note='새 언어 경로와 복수형 competitions 상세 주소를 지원합니다.'),
    'microsoft':dict(url='https://www.microsoft.com/ko-kr/events',pattern=r'(?:microsoft\.com/[a-z-]+/events/local-events/[^/?]+|events\.microsoft\.com/event/[^?#]+)',keyword=False,note='이전 Events 도메인에서 이동한 공식 지역별 행사 목록을 사용합니다.'),
    'mongodb':dict(pattern=r'mongodb\.com/(?:events|resources)/.+',adapter='mongodb',note='공개 HTML의 PathFactory JSON에서 Live Webinar·Workshop·Event만 추출합니다. 녹화 영상은 제외합니다.'),
    'jetbrains':dict(url='https://blog.jetbrains.com/category/events/',pattern=r'blog\.jetbrains\.com/[^/]+/20\d{2}/\d{2}/.+',note='공식 블로그 Events 분류에서 행사 공지를 읽습니다. 일반 제품 소식은 제외합니다.'),
    'oracle':dict(name='Oracle Developer 공식 행사',url='https://www.oracle.com/uk/developer/events/',pattern=r'(?:ai-dev\.deeplearning\.ai/|reg\.rf\.oracle\.com/flow/.+)',keyword=False,note='일반 검색 화면 대신 개발자 행사 페이지가 직접 연결한 등록 페이지를 읽습니다. 글로벌 행사 포함.'),
    'cncf':dict(url='https://ocgroups.dev/cncf',pattern=r'(?:ocgroups\.dev/cncf/group/[^/]+/event/[^/?]+|events\.linuxfoundation\.org/[^/?]+)',note='기존 community.cncf.io가 이전한 공식 Open Community Groups 목록입니다.'),
    'openai':dict(name='OpenAI Codex 커뮤니티 행사',url='https://luma.com/codex-community',pattern=r'luma\.com/(?!codex-community$|discover$|signin$)[a-zA-Z0-9-]+$',note='OpenAI 공식 개발자 Community/Meetups 페이지가 연결하는 Luma 캘린더입니다.'),
    'pycon':dict(url='https://2026.pycon.kr/',adapter='event_page',note='공식 2026 연례 행사 안내입니다. 지난 행사도 포함되며 신규 모집으로 단정하지 않습니다.'),
    'meta':dict(name='Meta Connect 공식 안내',url='https://developers.meta.com/connect/',adapter='event_page',search_only=False,note='삭제된 dev.meta.ai/events 대신 공식 Connect 안내를 확인합니다. 현재는 지난 행사 다시보기입니다.'),
    'jumpit':dict(note='텍스트 없는 이미지 배너도 행사 상세 링크를 추출하고 원문에서 제목·접수를 확인합니다.'),
}
RETIRED = {
    'linkareer':('2026-08-12 약관에 비정상적 방식의 크롤링·스크래핑 자료 수집 제한이 명시되어 있습니다. 정기 수집 허가를 확인할 때까지 보류합니다.',()),
    'eventus':('이용약관 제13조의 사전 승낙 없는 비영리 포함 복제·제3자 제공 제한을 확인했습니다. 허가 전 목록·개별 행사 자동 수집을 보류합니다.',()),
    'luma':('공식 API는 권한이 있는 Luma Plus 캘린더의 키가 필요합니다. Discover·개별 행사 자동 색인 허가를 확인할 때까지 보류합니다.',()),
    'openai':('공식 커뮤니티 행사의 현재 목록 경로가 Luma입니다. 권한 있는 공식 수집 경로를 확보할 때까지 보류합니다.',()),
    'government':('K-Startup 이용약관 제14조 제2항의 사전 승낙 없는 정보 복제·타인 제공 제한 확인. 해당 경로의 공개 색인 허가 확인 전 수집을 보류합니다.',()),
    'dev_event':('공식 LICENSE·USAGE_POLICY의 무단 대량 수집·파생 서비스 제작 제한 확인. 서면 허가 전 목록 수집 중지.',()),
    'hola':('제7조의 동의 없는 타인 제공 제한과 제9조 작성자 저작권을 확인했습니다. 비상업 공개 검색 색인 허가 여부가 명확해질 때까지 자동 수집·공개 표시를 보류합니다.',()),
    'letspl':('책임한계와 법적고지의 사전동의 없는 전재·복제·제3자 제공 제한을 확인했습니다. 공개 색인 허가 범위 확인 전 보류합니다.',()),
    'lablab':('Restrictions 5.B의 명시적 허가 없는 콘텐츠 공개·재배포와 사용자 데이터 수집 제한을 확인했습니다. 허가 전 보류.',()),
    'aws':('LICENSE AND SITE ACCESS의 데이터마이닝·로봇·유사 정보 추출 도구 제외를 확인했습니다. 허가 전 자동 수집 중지.',()),
    'microsoft':('개인·비상업 이용 제한과 정보 복사·배포·게시 제한을 확인했습니다. 행사 목록 공개 색인 허가 확인 전 보류.',()),
    'nvidia':('사이트 이용 제한 (f)의 로봇·스크래퍼·크롤러·정보 추출 도구 제한 확인. 허가 전 자동 수집 중지.',()),
    'mongodb':('Copyrights의 서면 허가 없는 복사·재배포 금지와 개인·교육·비상업 이용에도 다른 매체 재배포 제한을 확인했습니다. 공개 색인 허가 확인 전 보류.',()),
    'redhat':('제1항의 자료별 라이선스 준수와 무표시 자료의 개인·내부 업무 복사 허용 범위를 확인했습니다. 공개 제공까지 허용됐다고 보지 않으며 확인 전 보류.',()),
    'oracle':('제7항의 사전 서면허가 없는 로봇·스크래퍼 자동 접근 제한 확인. 허가 전 자동 수집 중지.',()),
    'startupjobs':('Part B 제6항은 개인 비상업 이용만 허용하고 데이터베이스의 체계적 다운로드·복사를 제한합니다. 반복 배치 수집 중지.',()),
    'modulabs':('제28조의 권리 있는 정보 복제·제3자 제공 제한은 영리·비영리를 모두 포함합니다. 공개 색인 허가 범위 확인 전 보류.',()),
    'jumpit':('연결된 약관의 정보 복사·타인 제공 제한을 확인했습니다. 적용 범위와 허가 확인 전 수집 보류(2026-11-10).',()),
    'redis':('이용약관의 자동 수집·스크래핑 금지 확인(2026-11-10). 운영자 허가 전 중지하며 다른 공식 주최자 경로만 검토합니다.',()),
    'devpost':('이용약관의 자동 접근·스크래핑 제한 확인(2026-11-10). 운영자 허가 전 중지합니다.',()),
    'devkorea':('이용약관의 스크래핑·대량 다운로드 금지 확인(2026-11-10). 운영자 허가 전 중지합니다.',()),
    'jetbrains':('이용약관의 데이터 수집·로봇 사용 제한 확인(2026-11-10). 운영자 허가 전 중지합니다.',()),
    'pycon':('2026 공식 주소도 GitHub 서버에서 HTTP 403. 허용된 공식 대체 목록을 찾지 못했습니다.',()),
    'onoffmix':('robots.txt에서 자동 수집 금지. 행사 범위는 이벤터스의 개별 원문으로 보완하며 온오프믹스 전체를 대신한다고 보장하지 않습니다.',('eventus',)),
    'teampik':('사이트 TLS 인증서 만료. 사이드 프로젝트 모집 목록으로 보완합니다.',('sideproject',)),
    'wanted':('2026-08-06 약관 제19조 제2·7항의 제3자 제공 및 자동 수집 제한 확인. 허가 전 직접 수집과 검색 경유 수집을 보류합니다.',()),
    'rocketpunch':('서비스 이용약관 제4조 제2항 제4호의 자동 수집 제한 및 제8조의 비영리 이용 제한 확인. 허가 전 수집·공개를 보류합니다.',()),
    'linkedin':('robots.txt에서 자동 수집 금지. 공개 행사·커뮤니티 원문으로 보완합니다.',('eventus',)),
    'partiful':('소개 페이지에는 행사 목록이 없고 Explore는 일반 친목 행사 중심입니다. 개발자 행사 목록으로 대체합니다.',('eventus',)),
    'disquiet':('가입 안내에서 연결한 Relate·디스콰이엇 통합 약관(2026-07-01 시행) 제12조 제1항 제7호의 사전 허락 없는 자동 수집 제한을 확인했습니다. 제23조의 게시물 이용허락은 운영 회사에 부여되며 외부 수집기의 포괄 허가가 아닙니다. 허가 확인 전 직접·간접 수집과 공개 표시를 보류합니다.',('sideproject',)),
}
# Reviewed public-reuse restrictions also apply to discovered detail URLs.
RETIRED.update({'onoffmix': ('제14조 제8항 제7호의 사전 승낙 없는 서비스 외 목적 복제·제3자 제공 제한을 확인했습니다. 기존 robots 제한에 더해 허가 전 수집·공개 제공을 보류합니다.',
              ()),
 'linkedin': ('공식 도움말과 이용약관 8.2의 자동 수집 및 권리자 동의 없는 정보 이용·표시·배포 제한을 확인했습니다. robots 제한과 별개로 직접·간접 수집을 중지합니다.',
              ()),
 'partiful': ('Intellectual Property Rights의 명시적 허가 없는 서비스 콘텐츠 스크래핑·복사·배포 제한을 확인했습니다. 행사 목록뿐 아니라 다른 소스에서 발견된 '
              '개별 주소도 수집 보류합니다.',
              ()),
 'programmers': ('2026-05-16 적용 약관 제19조 제4항·제5항 제10호의 정보 제공 및 무단 크롤링·스크래핑 제한을 확인했습니다. 허가 확인 전 자동 수집·공개 제공을 '
                 '중지합니다.',
                 ()),
 'aifactory': ('공식 화면 하단 이용약관의 제10조 회원 개인정보 수집 금지와 제13조 사전 승낙 없는 제3자 이용 제한을 확인했습니다. 비상업 공개 색인의 허용 범위가 명확해질 '
               '때까지 보류합니다. 약관은 하단 이용약관 창에서 열립니다.',
               ()),
 'dacon': ('2026-08-21 시행 약관 제21조 제7항의 사전동의 없는 복사·복제·제3자 제공 제한을 확인했습니다. 공개 색인 허가 범위 확인 전 수집·공개 제공을 보류합니다.',
           ()),
 'daker': ('DAKER 하단 이용약관이 연결하는 2026-08-21 문서 제2조에 daker.ai가 포함됩니다. 제21조 제7항의 사전동의 없는 정보 복제·제3자 제공 제한에 따라 공개 '
           '색인 허가 확인 전 보류합니다.',
           ())})
SOURCES=[replace(s,**REPAIRS.get(s.id,{})) for s in SOURCES]
SOURCES=[replace(s,enabled=False,note=RETIRED[s.id][0],replacements=RETIRED[s.id][1]) if s.id in RETIRED else s for s in SOURCES]
SOURCES += [
    Source('seoul_night_hackathon','서울시 · 야간경제 활성화 해커톤','해커톤·공모전',SEOUL_PRESS_DATA,'',
           adapter='seoul_night_hackathon',note='서울시 보도자료 데이터에 등록된 단일 행사입니다. 행사명·접수 일시·공식 링크만 표시합니다.'),
    Source('seoul_economy_rss','서울시 · 경제 소식 공식 RSS','해커톤·공모전',SEOUL_ECONOMY_RSS,'',
           adapter='seoul_economy_rss',note='서울시가 제공하는 경제 RSS를 개인 구독용으로 사용합니다. 기술 모집 후보의 제목·접수 기간·공식 링크만 저장합니다.'),
    Source('hackalendar','Hackalendar · 해외 해커톤 API','해커톤·공모전',HACKALENDAR_URL,'',adapter='hackalendar',
           note='공개 API 이용 안내에 따라 행사명·시각과 주최자 등록 링크를 확인합니다. 등록 페이지의 조건을 별도로 적용합니다.'),
    Source('mois_contests','행정안전부 · 기술 경진대회','해커톤·공모전',MOIS_URL,'',adapter='mois_contests',
           note='공공누리 1유형이 게시물에 직접 표시된 기술 경진대회 보도자료만 대상으로 합니다.'),
    Source('fosdem_calls','FOSDEM 발표·워크숍 모집','개발자 커뮤니티',FOSDEM_URL,
           FOSDEM_CALL.removeprefix('https://')+'$',adapter='open_calls',
           note='공식 일정 및 공고의 CC BY 4.0 표시를 확인해 발표·워크숍 모집 분야, 마감일, 원문 링크만 색인합니다.'),
    Source('wikimedia_hackathon','Wikimedia Hackathon 참가 모집','해커톤·공모전',WIKIMEDIA_URL,
           r'mediawiki\.org/wiki/Wikimedia_Hackathon_2027/Participants$',adapter='open_calls',
           note='공식 참가 안내의 CC BY-SA 4.0 텍스트에서 일반 참가 모집 사실과 원문 링크를 확인합니다. 장학금·스폰서 신청은 제외합니다.'),
    Source('lf_calendar','Linux Foundation 공식 행사','개발자 커뮤니티',
           'https://events.linuxfoundation.org/about/calendar/',
           r'events\.linuxfoundation\.org/[a-z0-9]+(?:-[a-z0-9]+)*/?$',adapter='lf_calendar',
           note='공식 일정의 자체 행사 원문만 읽고 공식 등록 버튼으로 신청 상태를 확인합니다. 외부 주최자·사진·본문은 제외합니다.'),
    Source('dale_programs','달레 스터디 공식 프로그램','스터디·프로젝트',DALE_URL,
           r'dalestudy\.com/programs/[a-z0-9-]+$',adapter='dale_programs',
           note='공식 사이트 소스 MIT 라이선스 및 검색 색인 허용. 공개 목록의 프로그램명·모집 표시·링크만 수집합니다.'),
    Source('cncf_mentoring','CNCF LFX 멘토링','스터디·프로젝트',CNCF_TREE,
           r'github\.com/cncf/mentoring/blob/main/'+CNCF_PATH+'$',adapter='cncf_mentoring',
           note='공식 Apache-2.0 저장소의 멘티 지원 기간만, 공식 GitHub API로 확인합니다.'),
    Source('sesac_courses','청년취업사관학교 새싹 · 교육 과정','교육',SESAC_RECRUITING_LIST,'',adapter='sesac_courses',
           note='공식 오프라인 모집 중 목록을 마지막 페이지까지 읽고 개별 모집 상태를 확인합니다. 개인용 제목·일정·공식 링크만 저장합니다.'),
    Source('startupjobs','StartupJobs · 개발자 행사','행사 플랫폼','https://www.startupjobs.kr/events',r'startupjobs\.kr/events/\d+-[^/?]+',keyword=True,note='국내 행사 보완 소스입니다. 기술 키워드로 거르고 원문에서 개별 검증합니다.'),
    Source('sideproject','사이드 프로젝트 · 팀원 모집','스터디·프로젝트','https://sideproject.co.kr/projects/',r'sideproject\.co\.kr/projects/?\?.*\bidx=\d+',match_query=True,note='분야·직무 키워드로 제외하지 않고 공개 목록 첫 페이지의 상세 게시물을 찾습니다. 단순 목록·페이지 이동은 제외하며 모집 상태는 개별 원문에서 검증합니다.'),
    Source('modulabs','모두의연구소 · 모두모임','스터디·프로젝트','https://modulabs.co.kr/community/momos',r'modulabs\.co\.kr/community/momos/\d+$',keyword=True,note='공개 스터디·세미나 모집 목록입니다. 채팅·회원 정보·피드는 수집하지 않습니다.'),
]

SOURCES=[replace(s,enabled=False,note=RETIRED[s.id][0],replacements=RETIRED[s.id][1]) if s.id in RETIRED else s for s in SOURCES]

def catalog():
    return [{**asdict(s),'replacements':list(s.replacements)} for s in SOURCES]

def excluded_candidate_url(url):
    p=urlsplit(url)
    return ((p.hostname=='redis.io' and p.path.startswith('/resources/videos/')) or
            (p.hostname=='cs.kaist.ac.kr' and p.path=='/colloquium/info.php' and not re.search(r'(?:^|&)id=\d+(?:&|$)',p.query)) or
            (p.hostname=='events.linuxfoundation.org' and re.fullmatch(r'/cncf-project-colo-guidelines-\d{4}/?',p.path)))


def source_match(url,source):
    if excluded_candidate_url(url):return False
    parsed=urlsplit(url)
    host=(parsed.hostname or '').removeprefix('www.')
    target=host+parsed.path+('?' + parsed.query if source.match_query and parsed.query else '')
    return bool(re.match('^(?:'+source.pattern+')',target,re.I)) if source.pattern else False

def sideproject_activity(title):
    # A mixed recruitment board also contains talks and community notices.
    # Team recruitment is a project fallback, not proof of open applications.
    fallback='project' if re.search(r'(?:팀원|구성원).{0,20}모집',title) else 'other'
    return activity_type(title,fallback=fallback)


def event_page_candidates(html, source):
    page=BeautifulSoup(html,'html.parser')
    title=page.title.get_text(' ',strip=True) if page.title else ''
    headings=[heading.get_text(' ',strip=True) for heading in page.select('h1,h2')]
    if source.id=='meta':
        # The same official landing page switches from registration to recordings.
        if any(re.fullmatch(r'Thank you for joining Meta Connect(?: 20\d{2})?!?',h,re.I) for h in headings):
            return []
        pattern=r'Meta Connect'
    else:
        pattern=r'PyCon'
    name=next((text for text in [title,*headings] if re.search(pattern,text,re.I)),None)
    if not name:
        raise ValueError('공식 행사 페이지의 제목을 확인하지 못했습니다.')
    return [new_event(source.url,name[:180],source=source.name,provenance=source.id,
                      evidence='공식 단일 행사 안내입니다. 모집 가능 여부와 행사 날짜는 원문 검증 전입니다.')]


def extract_links(html, base_url, source):
    soup=BeautifulSoup(html,'html.parser')
    found={}
    selector = 'h5 a[href]' if source.adapter == 'lf_calendar' else 'a[href]'
    for a in soup.select(selector):
        if source.id=='openai' and 'event-link' not in a.get('class',[]):continue
        href=urljoin(base_url,a['href'])
        heading=a.select_one('h1,h2,h3,h4,[class*="title"],[data-testid*="title"]')
        if source.id=='aifactory':heading=a.select_one('p.font-bold') or heading
        lines=[x for x in a.get_text('\n',strip=True).splitlines() if x not in ('모집중','모집완료','무료','유료')]
        title=heading.get_text(' ',strip=True) if heading else (lines[0] if lines else a.get('aria-label') or a.get('title') or '')
        if not title and source.id=='jumpit' and source_match(href,source):title='점핏 · 개발자 이벤트 안내'
        if re.fullmatch(r'Register(?: now| today)?|Learn more|Learn about the hackathon|Read more|Details|등록 및 세부 정보|등록하기|자세히 보기',title,re.I):
            parent=a.parent
            for _ in range(4):
                if parent is None:break
                heading=parent.select_one('h2,h3,h4')
                if heading:
                    title=heading.get_text(' ',strip=True)
                    break
                parent=parent.parent
            else:title=urlsplit(href).path.strip('/').split('/')[-1].replace('-',' ')
        if not source_match(href,source) or len(title)<4:
            continue
        if source.keyword and not TECH.search(title):
            continue
        try:
            url=canonical(href)
            if source.url and url==canonical(source.url):continue
            if re.fullmatch(r'Events?|View all events|See all events|Browse events|모든 이벤트|행사 목록|이벤트|행사',title,re.I):continue
            title=re.sub(r'^(모집중|모집완료)\s*','',title)[:180]
            e=new_event(url,title,provenance=source.id,evidence=source.name+' 공개 목록에서 발견. 개별 접수 상태 검증 전.')
            e['activity_type']='oss_issue' if '/issues/' in url else activity_type(title,fallback='other' if source.id=='linkareer' else 'conference')
            if source.id=='sideproject':e['activity_type']=sideproject_activity(title)
            if '/projects/' in url or source.id=='letspl':e['activity_type']='project'
            if '/studies/' in url:e['activity_type']='study'
            if source.id in ('dacon','daker','aifactory','hackon','devpost','lablab'):e['activity_type']='hackathon'
            found[url]=e
        except ValueError:
            pass
    # Links in SSR JSON are source records, never executed JavaScript.
    if source.adapter == 'lf_calendar':
        return list(found.values())[:35]
    for script in soup.select('script#__NEXT_DATA__,script[type="application/ld+json"]'):
        if source.id=='openai':continue
        try:
            nodes=json_nodes(json.loads(script.string or script.get_text()))
            for n in nodes:
                title=n.get('title') or n.get('name') or n.get('projectName')
                href=n.get('eventUrl') or n.get('url') or n.get('link')
                if isinstance(title,str) and isinstance(href,str):
                    extra=extract_anchor(title,href,base_url,source)
                    if extra:
                        # Meetup's named Event object is more precise than a card's price/seat label.
                        if n.get('eventUrl'):found[extra['canonical_url']]=extra
                        else:found.setdefault(extra['canonical_url'],extra)
        except (ValueError,TypeError,RecursionError):pass
    if source.adapter=='mongodb':
        for script in soup.select('script'):
            text=script.get_text()
            marker=re.search(r'window\.__PATHFACTORY__\s*=\s*',text)
            if not marker:continue
            try:data,_=json.JSONDecoder().raw_decode(text[marker.end():])
            except ValueError:continue
            for n in json_nodes(data):
                if n.get('contentTypeName') not in ('Live Webinar','Live Workshop','MongoDB Event','Industry Event'):continue
                href=n.get('canonicalUrl');title=n.get('title')
                if not isinstance(href,str) or not isinstance(title,str):continue
                extra=extract_anchor(title,href,base_url,source)
                if extra:
                    extra['summary']=(n.get('description') or '')[:700]
                    found[extra['canonical_url']]=extra
    return list(found.values())[:35]

def extract_anchor(title,href,base,source):
    from html import escape
    if not source_match(urljoin(base,href),source):return None
    if source.url and canonical(urljoin(base,href))==canonical(source.url):return None
    if source.keyword and not TECH.search(title):return None
    try:
        fields={'activity_type':sideproject_activity(title)} if source.id=='sideproject' else {}
        return new_event(urljoin(base,href),title[:180],provenance=source.id,**fields)
    except ValueError:return None

async def discover(fetcher, renderer, record, selected=None):
    sem=asyncio.Semaphore(4)
    dynamic_sem=asyncio.Semaphore(1)
    async def one(s):
        async with sem:
            result={'id':s.id,'name':s.name,'group':s.group,'url':s.url,'count':0,'method':'http','state':'running','error':None}
            try:
                if not s.enabled:
                    result.update(state='disabled',method='policy',error=s.note)
                    return result
                if not s.url:
                    result.update(state='missing',method='none',error='구체적인 공개 목록 URL이 없는 탐색 범주입니다. 수집 소스 설정이 필요합니다.')
                    return result
                if s.adapter == 'seoul_night_hackathon':
                    items = [await seoul_hackathon_candidate(fetcher)]
                    result.update(state='ok',count=len(items))
                elif s.adapter == 'seoul_economy_rss':
                    items = await mediahub_candidates(fetcher)
                    result.update(state='ok' if items else 'empty',method='rss',count=len(items))
                elif s.adapter in ('hackalendar', 'mois_contests'):
                    items = await (hackalendar_candidates(fetcher) if s.adapter == 'hackalendar' else mois_candidates(fetcher))
                    result.update(state='ok' if items else 'empty',count=len(items),
                                  method='api' if s.adapter=='hackalendar' else 'http')
                elif s.adapter == 'open_calls':
                    items = await discover_open_calls(s.id, fetcher)
                    result.update(state='ok' if items else 'empty',count=len(items))
                elif s.adapter == 'sesac_courses':
                    items = await sesac_listing(fetcher)
                    result.update(state='ok' if items else 'empty',count=len(items))
                elif s.adapter == 'dale_programs':
                    records = await dale_listing(fetcher)
                    items = [new_event(url,title,activity_type=kind,provenance=s.id)
                             for url,title,kind,badge in records if dale_is_open(badge)]
                    result.update(state='ok',count=len(items))
                elif s.adapter == 'cncf_mentoring':
                    response = await fetcher.github_api(s.url)
                    response.raise_for_status()
                    paths = cncf_paths(response.json(),now())
                    items = [new_event(CNCF_DOCS+path,'CNCF LFX 멘토링',activity_type='project',provenance=s.id)
                             for path in paths]
                    result.update(state='ok',method='api',count=len(items))
                else:
                    items = None
                if items is not None:
                    for event in items:
                        event.update(discovery_source=s.id,discovery_url=s.url)
                    yield_items.extend(items)
                    return result
                r=await (fetcher.github_api(s.url) if s.id.startswith('github_') else fetcher.page(s.url))
                r.raise_for_status()
                listing_html,listing_url=r.text,str(r.url)
                if s.id.startswith('github_'):
                    source_rows=r.json()['items']
                    if not isinstance(source_rows,list):raise ValueError('GitHub 이슈 목록 형식을 확인하지 못했습니다.')
                    items=[new_event(i['html_url'],i['title'],activity_type='oss_issue',summary=(i.get('body') or '')[:700],provenance=s.id) for i in source_rows if not i.get('pull_request')]
                elif s.id=='pytorch':
                    topics=r.json()['topic_list']['topics']
                    if not isinstance(topics,list):raise ValueError('PyTorchKR 게시글 목록 형식을 확인하지 못했습니다.')
                    items=[new_event(f'https://discuss.pytorch.kr/t/{t["slug"]}/{t["id"]}',t['title'],provenance=s.id)
                           for t in topics if re.search(r'밋업|모임|행사|컨퍼런스|PyTorch Day|워크숍|스터디',t['title'],re.I)
                           and not re.search(r'\bPyTorch\s+[\d.]+\s+출시\s*공지',t['title'],re.I)]
                elif s.adapter=='event_page':
                    items=event_page_candidates(r.text,s)
                    if not items:
                        result.update(state='empty')
                        return result
                elif s.club:
                    items=club_candidates(r.text,str(r.url),s)
                else:
                    items=parse_dev_event(r.text) if s.id=='dev_event' else extract_links(r.text,str(r.url),s)
                if not items and renderer and (s.dynamic or 'html' in r.headers.get('content-type','')):
                    async with dynamic_sem:
                        rendered=await renderer.render(s.url)
                    if rendered.get('http_status',200)>=400:
                        raise ValueError(f"브라우저 원문 접근 실패 HTTP {rendered['http_status']}")
                    if re.search(r'Just a moment|Checking your browser|Access denied',rendered.get('title',''),re.I):
                        raise ValueError('사이트 접근 확인 화면입니다. 차단을 우회하지 않습니다.')
                    items=club_candidates(rendered['html'],rendered['url'],s) if s.club else extract_links(rendered['html'],rendered['url'],s)
                    listing_html,listing_url=rendered['html'],rendered['url']
                    result['method']='browser'
                result['count']=len(items)
                result['state']='ok' if items else 'empty'
                if not items and not (s.id.startswith('github_') or s.id=='pytorch'):
                    listed=len(extract_links(listing_html,listing_url,replace(s,keyword=False))) if s.keyword else 0
                    if not listed:
                        result['error']='공개 목록에서 후보를 추출하지 못했습니다. 형식 변경·지역 목록·로그인 여부 확인 필요.'
                for e in items:
                    e['discovery_source']=s.id
                    e['discovery_url']=s.url
                    yield_items.append(e)
            except Exception as exc:
                message=str(exc) or type(exc).__name__
                status=getattr(getattr(exc,'response',None),'status_code',None)
                blocked='robots' in message or '차단' in message or bool(re.search(r'HTTP (401|403|429)',message)) or status in (401,403,429) or 'CERTIFICATE_VERIFY_FAILED' in message
                if status==404:message='등록한 공개 목록 주소가 없어졌습니다(HTTP 404). 공식 대체 주소 확인이 필요합니다.'
                elif status in (401,403,429):message=f'사이트가 자동 접근을 제한했습니다(HTTP {status}). 로그인·차단을 우회하지 않습니다.'
                elif 'certificate has expired' in message:message='공식 사이트의 TLS 인증서가 만료됐습니다. 사이트 운영자 조치가 필요합니다.'
                result.update(state='blocked' if blocked else 'error',error=message[:300])
            finally:
                result['checked_at']=iso_now()
                record(result)
            return result
    yield_items=[]
    results=await asyncio.gather(*(one(s) for s in SOURCES if selected is None or s.id in selected))
    return yield_items,results


def club_candidates(html, url, source):
    """A recruitment watch page is a candidate, never proof that intake is open."""
    soup=BeautifulSoup(html,'html.parser')
    for node in soup.select('script,style,noscript'):node.decompose()
    text=soup.get_text(' ',strip=True)
    if len(text)<80 or not re.search(r'모집|지원|동아리|커뮤니티|recruit|join',text,re.I):return []
    e=new_event(source.url,source.name+' · 동아리 모집 안내',activity_type='club',
                source=source.name,organizer=source.name,summary='공식 동아리·커뮤니티 모집 안내 페이지입니다. 현재 기수·모집 기간·참가 조건은 원문 검증 결과를 확인하세요.',
                provenance=source.id,evidence='공식 안내 페이지 발견. 알림 신청과 실제 모집은 구분하며, 모집 중으로 추정하지 않습니다.')
    return [e]

def search_queries():
    from .core import now
    period=now().strftime('%Y년 %m월')
    # Derive queries from the active catalog, so policy changes cannot leave stale
    # restricted targets in a second, manually maintained discovery list.
    groups=[(('스터디·프로젝트',),'개발 스터디 프로젝트 팀원 모집'),
            (('동아리·연합 커뮤니티',),'개발 동아리 모집 지원'),
            (('행사 플랫폼',),'개발자 행사 밋업 컨퍼런스 모집'),
            (('개발자 커뮤니티',),'개발자 스터디 행사 참가'),
            (('해커톤·공모전','커리어·대회'),'소프트웨어 AI 해커톤 공모전 접수'),
            (('기업 공식','대학 공개행사'),'developer event registration 모집')]
    queries=[]
    for names, words in groups:
        hosts=[]
        for source in SOURCES:
            if not source.enabled or source.group not in names:continue
            try:assert_collection_allowed(source.url)
            except ValueError:continue
            host=urlsplit(source.url).hostname
            if host and host not in hosts:hosts.append(host)
        if hosts:queries.append(f'{period} {words} ('+' OR '.join('site:'+host for host in hosts)+')')
    return queries


def search_candidate(result):
    """Search discovers links; it cannot revive a disabled source or prove intake."""
    if not isinstance(result,dict):return None
    url=result.get('url')
    if not isinstance(url,str):return None
    try:
        url=canonical(url)
        assert_collection_allowed(url)
        source=next((s for s in SOURCES if s.enabled and source_match(url,s)),None)
        if source is None:return None
        title=str(result.get('title') or '')[:180]
        if source.keyword and not TECH.search(title):return None
        kind='club' if source.club else 'study' if source.id=='inflearn_studies' else sideproject_activity(title) if source.id=='sideproject' else 'project' if source.id=='inflearn_projects' else activity_type(title)
        return new_event(url,title,activity_type=kind,source=source.name,
                         provenance='web_search',discovery_source=source.id,discovery_url=url,
                         evidence='공개 검색에서 링크를 발견했습니다. 원문과 실제 모집 상태를 검증하기 전입니다.')
    except (ValueError,TypeError):return None

async def discover_search_api(fetcher):
    """Optional user-owned Brave key; no credential is ever returned to the UI."""
    key=os.environ.get('BRAVE_SEARCH_API_KEY')
    if not key:return [],{'state':'disabled','message':'검색 API가 연결되지 않았습니다. 등록된 소스의 직접 수집만 수행하며 GPT 예약 탐색은 사용하지 않습니다.'}
    items={}
    for query in search_queries():
        response=await fetcher.client.get('https://api.search.brave.com/res/v1/web/search',headers={'X-Subscription-Token':key},params={'q':query,'count':10})
        response.raise_for_status()
        for r in response.json().get('web',{}).get('results',[]):
            event=search_candidate(r)
            if event:items[event['canonical_url']]=event
        await asyncio.sleep(1)
    return list(items.values()),{'state':'ok','count':len(items)}
