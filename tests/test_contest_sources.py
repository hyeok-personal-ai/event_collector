import unittest
from datetime import date, datetime
from unittest.mock import AsyncMock, patch

import httpx

from app.contest_sources import ADOPT_AI_HACKATHONS, HACKALENDAR_URL, SEOUL_HACKATHON, hackalendar_candidates, mediahub_feed_items, mois_application_window, mois_notice_url, verify_mediahub, verify_seoul_hackathon
from app.collector import verify
from app.core import KST, new_event
from app.official_programs import AWSKRUG_COMMUNITY_DAY, AWSKRUG_NOTICE


class ContestSourceTests(unittest.IsolatedAsyncioTestCase):
    async def test_adopt_ai_organizer_dates_match_only_the_linked_event(self):
        host='https://hackathons-artefactadoptai.agorize.com'
        slug='hackathon-desinformation-souverainete-democratique1'
        url=f'{host}/fr/challenges/{slug}'
        fetcher=AsyncMock()
        fetcher.page.return_value=httpx.Response(200,request=httpx.Request('GET',ADOPT_AI_HACKATHONS),text=(
            '<article><h3>Unrelated Hackathon</h3><h4>November 1-3, 2026</h4>'
            f'<a href="{host}/en/challenges/other">Next</a></article>'
            '<article><h3>Disinformation and Democratic Sovereignty Hackathon</h3><h4>December 2–4, 2026</h4>'
            f'<a href="{host}/en/challenges/{slug}">Learn more</a></article>'))
        for day,status in ((2,'CHECK_REQUIRED'),(5,'CLOSED')):
            with patch('app.contest_sources.now',return_value=datetime(2026,12,day,tzinfo=KST)):
                result,_=await verify(new_event(url),fetcher)
            self.assertEqual((result['status'],result['start_at'],result['end_at']),(status,'2026-12-02','2026-12-04'))
            self.assertEqual(result['collection_route']['selected_url'],ADOPT_AI_HACKATHONS)
            self.assertIsNone(result['application_url'])

    async def test_awskrug_uses_the_same_edition_and_official_link_to_close_event(self):
        fetcher=AsyncMock()
        fetcher.page.return_value=httpx.Response(200,request=httpx.Request('GET',AWSKRUG_NOTICE),text=(
            '<div><h2>AWS Community Day 2025</h2><p>10월 11일: 다른 회차</p></div>'
            '<div><h2>AWS Community Day 2026에 초대합니다!</h2><strong>11월 22일: 행사 안내</strong>'
            f'<a href="{AWSKRUG_COMMUNITY_DAY}">행사 정보 보기</a></div>'))
        original='https://cday2026.awskr.org/'
        for day,status in ((22,'CHECK_REQUIRED'),(23,'CLOSED')):
            with patch('app.official_programs.now',return_value=datetime(2026,11,day,tzinfo=KST)):
                result,_=await verify(new_event(original),fetcher)
            self.assertEqual((result['status'],result['start_at'],result['end_at']),(status,'2026-11-22','2026-11-22'))
            self.assertEqual(result['collection_route']['proof_url'],AWSKRUG_NOTICE)
            self.assertEqual(result['verification_url'],AWSKRUG_COMMUNITY_DAY)
            self.assertIsNone(result['application_url'])

    async def test_seoul_rss_filters_and_checks_recruitment_on_official_article(self):
        url='https://mediahub.seoul.go.kr/archives/12345'
        feed=f"""<rss><channel>
            <item><title>2026 공공데이터 해커톤 참가자 모집</title><link>{url}</link>
              <pubDate>Wed, 18 Nov 2026 16:36:00 +0900</pubDate><description>DO NOT COPY</description></item>
            <item><title>공공데이터 해커톤 결과 발표</title><link>https://mediahub.seoul.go.kr/archives/12346</link>
              <pubDate>Wed, 18 Nov 2026 16:36:00 +0900</pubDate></item>
            <item><title>공공데이터 해커톤 참가자 모집</title><link>https://mediahub.seoul.go.kr.example/archives/12345</link>
              <pubDate>Wed, 18 Nov 2026 16:36:00 +0900</pubDate></item>
            </channel></rss>"""
        event,=mediahub_feed_items(feed.encode(),date(2026,11,30))
        self.assertEqual((event['canonical_url'],event['status'],event['summary']),(url,'CHECK_REQUIRED',''))
        fetcher=AsyncMock()
        fetcher.page.return_value=httpx.Response(200,request=httpx.Request('GET',url),text=
            '<h1 class="tit">공공데이터 해커톤 참가자 모집</h1><div class="news_detail_cont">'
            '<div class="article">행사 요약</div><div class="article"><p>행사 안내\n○ 접수 및 예선 : 2026. 11. 18 ~ 12. 7</p>'
            '<p>○ 본선 해커톤 : 2026. 12. 18 ~ 12. 19</p></div></div>')
        for day,expected in ((date(2026,11,30),'OPEN'),(date(2026,12,7),'CHECK_REQUIRED'),(date(2026,12,8),'CLOSED')):
            with patch('app.contest_sources.now',return_value=datetime.combine(day,datetime.min.time(),KST)):
                result=await verify_mediahub(event,fetcher)
            self.assertEqual((result['status'],result['apply_deadline']),(expected,'2026-12-07'))

    async def test_seoul_hackathon_uses_official_window(self):
        fetcher = AsyncMock()
        fetcher.page.return_value = httpx.Response(
            200, request=httpx.Request('GET', SEOUL_HACKATHON),
            text='<h1>Dopamine Seoul 24</h1><td data-bind-type="receiptDate">2026-11-18 08:00 ~ 2026-12-07 23:59</td>')
        for current, expected in ((datetime(2026, 11, 24, tzinfo=KST), 'OPEN'),
                                  (datetime(2026, 12, 7, 23, 59, tzinfo=KST), 'CLOSED')):
            with patch('app.contest_sources.now', return_value=current):
                result = await verify_seoul_hackathon({'canonical_url': SEOUL_HACKATHON}, fetcher)
            self.assertEqual(result['status'], expected)
            self.assertEqual(result['apply_deadline'], '2026-12-07T23:59:00+09:00')

    def test_korean_application_dates_are_not_event_dates(self):
        self.assertEqual(mois_application_window(
            '참가자는 8 월 26 일 ( 수 ) 부터 9 월 29 일 ( 화 ) 까지 모델을 제출할 수 있다.', 2026),
            (date(2026, 8, 26), date(2026, 9, 29)))
        self.assertIsNone(mois_application_window('본선 일시는 12 월 1 일부터 12 월 2 일까지이다.', 2026))
        self.assertIsNone(mois_notice_url('https://other.example/frt/bbs/type010/commonSelectBoardArticle.do?bbsId=BBSMSTR_000000000008&nttId=123'))

    async def test_hackalendar_feed_cannot_reenable_restricted_hosts_or_declare_open(self):
        instance = AsyncMock()
        base = dict(status='published', name='Organized hackathon', description='Original description')
        instance.page.return_value = httpx.Response(
            200, request=httpx.Request('GET', HACKALENDAR_URL),
            json={'data': [{**base, 'registrationUrl': 'https://lu.ma/example'},
                           {**base, 'registrationUrl': 'https://example.org/event'}]})
        event, = await hackalendar_candidates(instance)
        self.assertEqual(event['canonical_url'], 'https://example.org/event')
        self.assertEqual(event['status'], 'CHECK_REQUIRED')
        self.assertEqual(event['summary'], '')
