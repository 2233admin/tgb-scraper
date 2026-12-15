from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
import zlib
from unittest.mock import patch

from nmd_runtime.news_archive import inspect, prepare
from release_tooling.templates import make_demo as demo


class ChangedCheckpoint(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.ops = Path(tmp.name)
        folder = self.ops / 'body-cache-2018-safe-qa'
        demo.write_news(folder)
        self.db = sqlite3.connect(folder / 'job.sqlite3'); self.addCleanup(self.db.close)
        self.original = self.read(demo.KEY, day=demo.DAY)

    def read(self, key, **kwargs):
        return inspect('safe-qa', key, ops=self.ops, **kwargs)

    def add_receipt(self, key, day, batch):
        row = dict(self.original, key=key, date=day)
        raw = json.dumps([row]).encode(); digest = sha256(raw).hexdigest()
        with self.db:
            self.db.execute('INSERT INTO objects VALUES (?,?)',(digest,zlib.compress(raw)))
            self.db.execute("INSERT INTO batches VALUES (?,'job:safe-qa',?,?,?,'captured',1,?,NULL)",
                            (batch,day,demo.STAGE,demo.AT,digest))

    def test_concurrent_build_and_replacement(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(self.read, [demo.KEY]*4)), [self.original]*4)
        self.add_receipt('new', demo.DAY, 'new-batch')
        with self.assertRaises(KeyError):
            self.read('new')  # uncheckpointed receipt
        with self.db:
            self.db.execute("UPDATE units SET batch='new-batch' WHERE rank=1")
        with patch('zlib.decompress', wraps=zlib.decompress) as dec:
            with self.assertRaises(KeyError):
                self.read(demo.KEY)
            self.assertEqual(dec.call_count, 1)  # only replacement indexed
            self.assertEqual(self.read('new'), self.read('new', day=demo.DAY))
        with self.db:
            self.db.execute('DELETE FROM units WHERE rank=1')
        with patch('zlib.decompress', wraps=zlib.decompress) as dec:
            with self.assertRaises(KeyError): self.read('new')
            self.assertEqual(dec.call_count, 0)

    def test_incremental_failure_does_not_publish_false_miss(self):
        self.assertEqual(prepare('safe-qa',ops=self.ops)['indexed_keys'],1)
        day = '2018-04-13'
        self.add_receipt(demo.KEY, day, 'duplicate')
        with self.db:
            self.db.execute("INSERT INTO units(rank,source,day,state,batch,n) VALUES (2,'safe-qa',?,'captured','duplicate',1)",(day,))
        for key in ['absent',demo.KEY]:
            with self.assertRaisesRegex(ValueError,'duplicate article key'): self.read(key)
        with self.db:
            self.db.execute("UPDATE units SET state='pending' WHERE rank=2")
        self.assertEqual(self.read(demo.KEY),self.original)

    def test_implicit_replace_removes_displaced_rank(self):
        self.read(demo.KEY)
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO units(rank,source,day,state,n) VALUES(2,'safe-qa',?,'pending',0)",(demo.DAY,))
        with self.assertRaises(KeyError): self.read(demo.KEY)
