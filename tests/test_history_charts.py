from contextlib import contextmanager
from datetime import date
from hashlib import sha256
import sqlite3
import unittest
from unittest.mock import patch

import httpx
import history.charts as charts


@contextmanager
def client_for(body):
    def respond(request):
        assert str(request.url) == f'{charts.BASE}/2025-12-21.db'
        return httpx.Response(200, stream=httpx.ByteStream(body))
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        yield client


class ChartTests(unittest.TestCase):
    def test_only_selected_capture_and_platform_preserve_duplicate_keywords(self):
        db = sqlite3.connect(':memory:')
        try:
            db.execute('create table news_items(id, platform_id, title, url)')
            db.execute('create table rank_history(id, news_item_id, rank, crawl_time)')
            db.executemany('insert into news_items values(?,?,?,?)', [
                (1, charts.PLATFORM, '同词', 'https://search.bilibili.com/all?keyword=test'),
                (2, 'other', 'wrong platform', '')])
            db.executemany('insert into rank_history values(?,?,?,?)',
                           [(i, 1, i, '23-40') for i in range(30, 0, -1)] +
                           [(31, 1, 1, '00-47'), (32, 2, 1, '23-40')])
            body = db.serialize()
        finally:
            db.close()
        with patch.dict(charts.SNAPSHOTS, {'2025-12-21': ('23-40', sha256(body).hexdigest())}), client_for(body) as client:
            rows = charts.fetch(client, charts.START_DATE)
        self.assertEqual([r['rank'] for r in rows], list(range(1, 31)))
        self.assertEqual(len({r['key'] for r in rows}), 30)
        self.assertEqual({(r['title'], r['observed_at']) for r in rows}, {('同词', '2025-12-21T23:40+08:00')})

    def test_untrusted_files_rejected_before_sqlite(self):
        for body, error in [(b'not an archive', 'SHA-256'), (bytes(charts.MAX_BYTES + 1), 'size limit')]:
            with self.subTest(error=error), client_for(body) as client, patch.object(sqlite3, 'connect', side_effect=AssertionError):
                with self.assertRaisesRegex(ValueError, error):
                    charts.fetch(client, charts.START_DATE)

    def test_outside_range_never_requests(self):
        self.assertEqual(charts.fetch(None, date(2025, 12, 28)), [])
