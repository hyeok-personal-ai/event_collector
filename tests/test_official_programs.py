import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import httpx

from app.official_programs import CNCF_DOCS, CNCF_TREE, DALE_URL, SESAC_RECRUITING_LIST, cncf_window, lf_registration, verify_program
from app.open_calls import WIKIMEDIA_URL, verify_open_call
from app.sources import SOURCES, discover, extract_links


TERM = 'programs/lfx-mentorship/2027/01-Mar-May/README.md'
WINDOW = '| Mentee Applications Open | Wed, Feb 3, 00:00 UTC – Tue, Feb 16, 23:59 UTC |'


class OfficialProgramTests(unittest.IsolatedAsyncioTestCase):
    async def test_sesac_follows_recruitment_pages_beyond_three(self):
        def card(number, badge):
            return (f'<a href="/sesac/course/offline/courseDetail.do?crsSn={number}&amp;totalPage=4">'
                    f'<li class="clr01">{badge}</li><p class="tit">과정 {number}</p></a>')
        fetcher = AsyncMock()
        fetcher.page.side_effect = [
            httpx.Response(200, text=card(page, '모집중')+card(page+10, '모집완료'),
                           request=httpx.Request('GET', f'{SESAC_RECRUITING_LIST}&cPage={page}'))
            for page in range(1, 5)
        ]
        rows, health = await discover(fetcher, None, lambda _: None, selected={'sesac_courses'})
        self.assertEqual(health[0]['state'], 'ok')
        self.assertEqual([event['canonical_url'].split('?')[1] for event in rows], ['crsSn=1', 'crsSn=2', 'crsSn=3', 'crsSn=4'])
        self.assertTrue(all(event['status'] == 'CHECK_REQUIRED' for event in rows))

    async def test_wikimedia_distinguishes_upcoming_registration_from_scholarship(self):
        fetcher = AsyncMock()
        page = ('<div class="mw-parser-output"><div class="mw-heading"><h2 id="Registration">Registration</h2></div>'
                '<p>General registration will open in mid-January 2027.</p>'
                '<p>Scholarship registration is now open.</p></div>'
                '<li id="footer-info-copyright"><a href="https://creativecommons.org/licenses/by-sa/4.0/">CC</a></li>')
        fetcher.page.return_value = httpx.Response(200, text=page, request=httpx.Request('GET', WIKIMEDIA_URL))
        outcome = await verify_open_call({'canonical_url': WIKIMEDIA_URL}, fetcher)
        self.assertEqual(outcome['status'], 'CHECK_REQUIRED')

    async def test_linux_foundation_requires_official_calendar_and_registration_links(self):
        source = next(s for s in SOURCES if s.id == 'lf_calendar')
        html = ('<h5><a href="/open-source-summit-japan/">Open Source Summit Japan</a></h5>'
                '<h5><a href="https://another.example/meetup">External event</a></h5>'
                '<a href="/sponsorship/">Sponsorship link</a>')
        event, = extract_links(html, source.url, source)
        page = event['canonical_url'] + '/register/'
        fetcher = AsyncMock()
        for label, status in [('Register Now!', 'OPEN'), ('Registration is Sold Out', 'SOLD_OUT')]:
            body = f'<main><a href="#register">Register Now!</a><a href="https://register.linuxfoundation.org/event">{label}</a></main>'
            fetcher.page.return_value = httpx.Response(200, text=body, request=httpx.Request('GET', page))
            self.assertEqual((await lf_registration(dict(event), fetcher))['status'], status)
        body = '<main><a href="#register">Register Now!</a></main>'
        fetcher.page.return_value = httpx.Response(200, text=body, request=httpx.Request('GET', page))
        self.assertEqual((await lf_registration(event, fetcher))['status'], 'CHECK_REQUIRED')

    async def test_official_date_window_uses_utc(self):
        fetcher = AsyncMock()
        fetcher.github_api.return_value = httpx.Response(200, text=WINDOW, request=httpx.Request('GET', CNCF_TREE))
        for day, status in [(2, 'CHECK_REQUIRED'), (3, 'OPEN'), (17, 'CLOSED')]:
            with self.subTest(day=day), patch('app.official_programs.now', return_value=datetime(2027, 2, day, tzinfo=timezone.utc)):
                event = await verify_program({'canonical_url': CNCF_DOCS + TERM}, fetcher)
                self.assertEqual(event['status'], status)
                self.assertEqual(event['apply_deadline'], '2027-02-17T08:59:00+09:00')
                self.assertEqual(event.get('recruitment_basis'), 'listing' if status == 'OPEN' else None)
        self.assertIsNone(cncf_window(WINDOW.replace(' UTC', ''), 2027))

    async def test_listing_needs_explicit_current_recruitment(self):
        fetcher = AsyncMock()
        html = ''.join(
            f'<a class="card-link" href="/programs/{slug}"><div class="program-card-head"><span>{badge}</span></div><strong>{title}</strong></a>'
            for slug, badge, title in [('daleui', '상시 모집', '달레 UI'), ('leetcode', '9기 진행 중', '리트코드 스터디')]
        )
        fetcher.page.return_value = httpx.Response(200, text=html, request=httpx.Request('GET', DALE_URL))
        log = []
        events, _ = await discover(fetcher, None, log.append, {'dale_programs', 'dev_event', 'luma', 'eventus'})
        self.assertEqual([event['canonical_url'] for event in events], [DALE_URL + '/daleui'])
        self.assertEqual([entry['state'] for entry in log].count('disabled'), 3)
        self.assertEqual((await verify_program(events[0], fetcher))['status'], 'OPEN')
