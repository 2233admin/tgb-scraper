from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zlib

from nmd_runtime import receipts
from nmd_runtime import news_archive as archive
from release_tooling.templates import make_demo as demo


class DayLookup(unittest.TestCase):
    def test_known_day_skips_unrelated_objects_but_validates_its_own(self):
        with TemporaryDirectory() as tmp:
            ops = Path(tmp)
            folder = ops/'body-cache-2018-safe-qa'
            demo.write_news(folder)
            with closing(sqlite3.connect(folder/'job.sqlite3')) as db, db:
                target = archive.inspect('safe-qa', demo.KEY, ops=ops, day=demo.DAY)
                for i in range(1, 9):
                    day, batch = f'2018-03-{i:02}', f'earlier-{i}'
                    row = dict(target, key=f'other:{i}', date=day)
                    raw = json.dumps([row]).encode(); digest = sha256(raw).hexdigest()
                    db.execute('INSERT INTO objects VALUES (?,?)', (digest,zlib.compress(raw)))
                    db.execute("INSERT INTO batches VALUES (?,'job:safe-qa',?,?,?,'captured',1,?,NULL)", (batch,day,demo.STAGE,demo.AT,digest))
                    db.execute("INSERT INTO units(rank,source,day,state,batch,n) VALUES (?,'safe-qa',?,'captured',?,1)", (-i,day,batch))
                db.commit()
                with patch.object(receipts.zlib, 'decompress', wraps=zlib.decompress) as read:
                    archive.prepare('safe-qa', ops=ops)
                    self.assertEqual(read.call_count, 9)
                    read.reset_mock()
                    self.assertEqual(archive.inspect('safe-qa', demo.KEY, ops=ops), target)
                    self.assertEqual(read.call_count, 1)
                    read.reset_mock()
                    with self.assertRaises(KeyError):
                        archive.inspect('safe-qa', 'absent', ops=ops)
                    self.assertEqual(read.call_count, 0)
                    self.assertEqual(archive.inspect('safe-qa', demo.KEY, ops=ops, day=demo.DAY), target)
                    self.assertEqual(read.call_count, 1)
                db.execute('UPDATE objects SET payload=? WHERE sha256=(SELECT sha256 FROM batches WHERE id=?)',(b'bad',demo.BATCH)); db.commit()
                with self.assertRaisesRegex(ValueError, 'corrupt batch'):
                    archive.inspect('safe-qa', demo.KEY, ops=ops, day=demo.DAY)
                with self.assertRaisesRegex(ValueError, 'corrupt batch'):
                    archive.inspect('safe-qa', demo.KEY, ops=ops)
