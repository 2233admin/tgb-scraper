from datetime import date
from unittest import TestCase
from unittest.mock import patch

import httpx
import history_wire as wire


class WireTests(TestCase):
    day = date(2019, 2, 28)

    def collect(self, handler):
        def reply(req):
            self.assertEqual(str(req.url).split('?')[0], wire.URL)
            self.assertEqual(req.headers['X-API-Key'], 'test-secret')
            q = req.url.params
            self.assertEqual(q['src'], 'sina')
            items, more = handler(q['start_date'], q['end_date'])
            return httpx.Response(200, json=dict(api_name='news', code=0, count=len(items),
                data=dict(fields=['datetime', 'title', 'content'], items=items, has_more=more)))
        with patch('history_sources._replay_key', return_value='test-secret'), httpx.Client(transport=httpx.MockTransport(reply)) as c:
            return wire.sina(c, self.day)

    def test_split_day_at_replay_cap(self):
        windows = []
        def feed(lo, hi):
            windows.append((lo[-8:], hi[-8:]))
            times = ['00:00:00', '23:59:59']
            return [[f'{self.day} {t}', None, t] for t in times if lo[-8:] <= t <= hi[-8:]], False
        with patch.object(wire, 'CAP', 2):
            rows = self.collect(feed)
        self.assertEqual(windows, [('00:00:00','23:59:59'), ('00:00:00','11:59:59'), ('12:00:00','23:59:59')])
        self.assertEqual([r['text'] for r in rows], ['00:00:00','23:59:59'])
        r = rows[0]
        self.assertEqual(r['title'], 'Replay sina · 2019-02-28 00:00:00')
        self.assertEqual(r['title_provenance'], 'derived_display_label')
        self.assertIsNone(r['upstream_title'])
        self.assertEqual(r['published_at'], '2019-02-27T16:00:00+00:00')
        self.assertEqual((r['material'],r['body_complete'],r['url_role']), ('wire_flash',False,'dated_query'))
        self.assertEqual(len(r['response_sha256']), 64)
        self.assertNotIn('test-secret', str(rows))

    def test_reject_unresolved(self):
        with self.assertRaisesRegex(wire.InvalidPage, 'one second'):
            self.collect(lambda lo,hi: ([], True))

    def test_split_losing_observations_rejects_day(self):
        def feed(lo, hi):
            if lo.endswith('00:00:00') and hi.endswith('23:59:59'):
                return [[lo, 'headline', 'original text']], True
            return [], False
        with self.assertRaisesRegex(wire.InvalidPage, 'split lost'):
            self.collect(feed)

    def test_reject_bad_row(self):
        for row in [['2026-12-08 12:15:00',None,'wrong day'], ['2019-02-28 12:15:00','title',' ']]:
            with self.subTest(row=row), self.assertRaises(wire.InvalidPage):
                self.collect(lambda lo,hi: ([row], False))

    def test_empty(self):
        self.assertEqual(self.collect(lambda lo,hi: ([],False)), [])
