import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from nmd_runtime import history_download
from nmd_runtime.history_search import search


class HistorySearchTests(unittest.TestCase):
    source = 'eastmoney-longhu'
    url = 'https://datacenter-web.eastmoney.com/only-in-url'

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def save(self, day, *records, complete=True):
        result = dict(records=[dict(row, date=day) for row in records], url=self.url,
                      scope='first page' if not complete else 'daily directory', complete=complete)
        with patch.dict(history_download.SOURCES, {self.source: ('fixture', day, lambda *_: result)}):
            receipt = history_download.download(self.root, self.source, day)
        return self.root / receipt['path']

    def test_two_reasons_for_one_security_and_grouped_metadata(self):
        day = '2024-01-05'
        self.save(day, dict(security_code='600001', reason='Straße [A]'),
                  dict(security_code='600001', reason='Volume'),
                  dict(security_code='600002', reason='Volume'))
        groups = (('600001',), ('STRASSE [a]', 'volume'))
        result = search(self.root, groups=groups)
        self.assertEqual([r['record']['reason'] for r in result['rows']], ['Straße [A]', 'Volume'])
        self.assertEqual(result['matched'], 2)
        for term in (day, 'only-in-url', 'reason', 'Stra.*'):
            self.assertEqual(search(self.root, groups=((term,),))['matched'], 0)

    def test_partial_missing_damaged_and_day_scope(self):
        old, absent, damaged, new = [f'2024-01-0{i}' for i in range(1, 5)]
        self.save(old, dict(title='older'))
        self.save(damaged, dict(title='bad')).write_text('{}')
        self.save(new, dict(title='newer'), complete=False)
        result = search(self.root, start=old, end=new, limit=1)
        self.assertEqual((result['days'], result['matched']), (2, 2))
        self.assertEqual(result['rows'], [dict(source=self.source, date=new, url=self.url,
                         scope='first page', record=dict(title='newer', date=new))])
        self.assertTrue(any(damaged in e for e in result['errors']))
        for day, days in [(absent, 0), (old, 1)]:
            scoped = search(self.root, start=day, end=day)
            self.assertEqual((scoped['days'], scoped['errors']), (days, []))

    def test_rejects_arbitrary_sources(self):
        with self.assertRaises(ValueError):
            search(self.root, sources=['../elsewhere'])
