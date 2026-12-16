import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from nmd_runtime import record_store as store


class Snapshot(TestCase):
    def test_scope_replacement_rollback_and_warm_search(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            args = root, 'demo', 'batch1', root
            row = ('x', '2021-01-31', 'press', {'title':'寒潮预警', 'origin':'fiction.jsonl#1'})
            self.assertRaises(FileNotFoundError, store.query, root, 'demo')
            store.replace(*args, [row])
            self.assertRaises(sqlite3.IntegrityError, store.replace, *args, [row,row])
            got = store.query(root, 'demo', words='寒潮', label='press')['records']
            self.assertEqual([(r['key'], r['data']) for r in got], [('x', row[3])])
            self.assertEqual(store.query(root, 'demo', key='bad')['records'], [])
            self.assertRaises(ValueError, store.query, root, 'demo', selector='missing')
            store.replace(*args, [('new', '', 'press', {'title':'晴天'})])
            self.assertEqual(store.query(root, 'demo', words='寒潮')['records'], [])
            self.assertEqual(store.query(root, 'demo', key='new')['records'][0]['day'], '')
            self.assertEqual(store.list_scopes(root, 'demo')[0]['rows'], 1)
            self.assertRaises(ValueError, store.query, root, 'demo', limit=0)

    def test_failed_first_import_is_not_a_prepared_scope(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                store.replace(root, 'demo', None, root, [('x','bad','press',{})])
            self.assertEqual(store.list_scopes(root,'demo'), [])
            self.assertRaisesRegex(ValueError, 'not prepared', store.query, root, 'demo')

    def test_pages_and_overlapping_selections(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for selection,day in [('old','2020-01-01'),('new','2020-02-01')]:
                store.replace(root,'demo',selection,root,[('x',day,'topic',{'text':'weather report'})])
            page = store.query(root,'demo',key='x',limit=1)
            self.assertEqual(page['records'][0]['selector'],'new')
            self.assertEqual(store.query(root,'demo',key='x',offset=page['next_offset'])['records'][0]['selector'],'old')
            self.assertEqual([r['day'] for r in store.query(root,'demo',since='2020-01-01',until='2020-01-31',words='weather report')['records']], ['2020-01-01'])
            self.assertRaises(ValueError,store.index_path,root,'../outside')
