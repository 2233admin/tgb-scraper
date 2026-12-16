"""Synthetic inputs only. Exercise the same manifests, receipts and files used at index prep."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
import unittest
import zlib

from nmd_runtime.record_corpus import DATASETS, rows


def blob(obj):
    return (json.dumps(obj, ensure_ascii=False) + '\n').encode()


def digest(raw):
    return sha256(raw).hexdigest()


class CorpusRecords(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / 'workspace'
        self.root.mkdir()

    def put(self, rel, raw):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return path

    def collect(self, dataset, selector=None):
        result = list(rows(dataset, self.root, selector))
        for key, day, label, data in result:
            self.assertIsInstance(key, str)
            self.assertIsInstance(day, str)
            self.assertIsInstance(label, str)
            self.assertTrue(data['source'])
            self.assertTrue(data['origin'].startswith('data/'))
            json.dumps(data, allow_nan=False)
        self.assertEqual(len(result), len({r[0] for r in result}))
        return result

    def test_weather_preserves_each_occurrence_and_checks_both_digests_and_count(self):
        folder = Path('data/ops/weather')
        mention = dict(day=None, source='news:fixture', version='a'*64, title='Weather mention',
                       day_basis=None, terms=['rain'], topics=['weather'], locator='paper:1')
        raw = blob(mention) + blob(dict(mention, locator='paper:2', day='2020-02-29', day_basis='edition_date'))
        filename = 'mentions-' + digest(raw) + '.jsonl'
        shard = self.put(folder/filename, raw)
        manifest = dict(format='weather-news-index/1', file=filename, rows=2, sha256=digest(raw))

        def publish(meta):
            data = blob(meta)
            return digest(data), self.put(folder/('index-'+digest(data)+'.json'), data)

        release, receipt = publish(manifest)
        result = self.collect('weather')
        self.assertEqual(result, self.collect('weather', release))
        self.assertEqual([r[1:3] for r in result], [('', 'news:fixture'), ('2020-02-29', 'news:fixture')])
        self.assertEqual(result[1][3]['locator'], 'paper:2')
        bad, _ = publish(dict(manifest, rows=1))
        with self.assertRaises(ValueError):
            self.collect('weather', bad)
        with self.assertRaises(ValueError):
            self.collect('weather')  # Never choose by mtime.
        shard.write_bytes(raw.replace(b'rain', b'snow'))
        with self.assertRaises(ValueError):
            self.collect('weather', release)
        shard.write_bytes(raw)
        receipt.write_bytes(receipt.read_bytes()+b' ')
        with self.assertRaises(ValueError):
            self.collect('weather', release)

    def training(self, file_override=None):
        folder = Path('data/ops/training-releases')
        specs, shards = {}, {}
        for n, split in enumerate(('train', 'holdout')):
            name = 'publisher-local-' + split
            text = f'fixture paragraph {n}'
            obj = dict(id=str(n)*64, group='publisher-local', title='fixture', text=text, material='excerpt',
                       origins=[dict(license='local only', rights_scope='not redistribution', attribution='fixture',
                                     locator='record:1', url='https://example.org/1', text_sha256=digest(text.encode()))])
            obj.update(dict(edition_month='2020-02') if n == 0 else dict(day='2021-03-02'))
            raw = shards[name+'.jsonl'] = blob(obj)
            specs[name] = dict(file=file_override or name+'.jsonl', sha256=digest(raw), rows=1)
        manifest = blob(dict(format='local-text-release/1', purpose='local-text', shards=specs))
        release = digest(manifest)
        for name, raw in (shards | {'manifest.json': manifest}).items():
            self.put(folder/release/name, raw)
        return release

    def test_training_uses_only_selected_release_and_keeps_license_split_and_precision(self):
        release = self.training()
        self.training('../escape.jsonl')
        with self.assertRaises(ValueError):
            self.collect('training')
        train, holdout = sorted(self.collect('training', release), key=lambda r: r[0])
        self.assertEqual((train[1], train[3]['edition_month'], train[3]['split']), ('', '2020-02', 'train'))
        self.assertEqual((holdout[1], holdout[3]['split'], holdout[3]['material']), ('2021-03-02','holdout','excerpt'))
        self.assertEqual(train[3]['origins'][0]['rights_scope'], 'not redistribution')
        self.assertEqual(train[3]['text'], 'fixture paragraph 0')
        with self.assertRaises(ValueError):
            self.collect('training', self.training('../escape.jsonl'))
        with self.assertRaises(ValueError):
            self.collect('training', '../'+release)
        (self.root / train[3]['origin']).write_bytes(b'{}\n')
        with self.assertRaises(ValueError):
            self.collect('training', release)

    def test_cctv_emits_items_only_not_caption_dates_or_transcripts(self):
        items = [dict(id='R01', source='TV', kind='rundown', title='first', broadcast_date='1978-01-01'),
                 dict(id='R02', source='TV', kind='gallery', title='later', captioned_edition_dates=['1982-12-13'],
                      page_date='2008-01-01', evidence='later gallery only')]
        rel = 'data/ops/cctv-xwlb-early-archive/receipt.json'
        self.put(rel, blob(dict(items=items, counts=dict(item_references=2), dates=['1982-12-13'], transcript_access={})))
        result = self.collect('cctv-early')
        self.assertEqual([r[:2] for r in result], [('R01', '1978-01-01'), ('R02', '')])
        self.assertEqual(result[1][3]['evidence'], 'later gallery only')
        self.assertNotIn('transcript', result[1][3])
        self.put(rel, blob(dict(items=items, counts=dict(item_references=9))))
        with self.assertRaises(ValueError):
            self.collect('cctv-early')

    def history(self, name, entries):
        path = self.put(f'data/ops/{name}/job.sqlite3', b'')
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript('CREATE TABLE units(rank INTEGER PRIMARY KEY,source,day,batch,n,state);'
                             'CREATE TABLE batches(id TEXT PRIMARY KEY,source,scope,stage,captured_at,outcome,count,sha256,error);'
                             'CREATE TABLE objects(sha256 TEXT PRIMARY KEY,payload BLOB);')
            for i, (lane, material, day) in enumerate(entries):
                raw = blob([dict(key='record1', date=day, title='sample', url='https://example.org/1',
                                 material=material, source='publisher')])
                bid = f'{i:032x}'
                db.execute('INSERT INTO units VALUES(?,?,?,?,?,?)', (i, lane, day, bid, 1, 'captured'))
                db.execute('INSERT INTO batches VALUES(?,?,?,?,?,?,?,?,?)',
                           (bid, 'job:'+lane, day, 'dated_evidence_v1', '2026-01-01', 'captured', 1, digest(raw), None))
                db.execute('INSERT INTO objects VALUES(?,?)', (digest(raw), zlib.compress(raw)))
        return path

    def test_history_reads_only_checkpointed_batches_and_distinguishes_materials(self):
        self.history('mainland-history', [('bilibili-schedule', 'platform_schedule_reference','2018-01-01'),
                                        ('entertainment', 'index_reference','2018-01-01')])
        chart = self.history('history-charts', [('bili-weekly-picks','weekly_issue_member','2026-05-01'),
                                                ('bili-engagement-release','derived_message_counts','2026-11-20'),
                                                ('bili-hot-search','archived_hot_search_observation','2025-12-27')])
        self.assertEqual([r[3]['material'] for r in self.collect('entertainment')], ['index_reference'])
        self.assertEqual(len(self.collect('bilibili')), 4)
        self.assertEqual(self.collect('bilibili','bilibili-schedule')[0][3]['source'], 'publisher')
        picked, = self.collect('bilibili','bili-weekly-picks')
        self.assertEqual(picked[1], '2026-05-01')
        self.assertEqual(picked[3]['material'], 'weekly_issue_member')
        with closing(sqlite3.connect(chart)) as db, db:
            db.execute("UPDATE units SET n=2 WHERE source='bili-hot-search'")
            db.execute("UPDATE objects SET payload=x'00' WHERE sha256=(SELECT sha256 FROM batches WHERE source='job:bili-weekly-picks')")
        for lane in ('bili-hot-search','bili-weekly-picks'):
            with self.subTest(lane=lane), self.assertRaises(ValueError):
                self.collect('bilibili', lane)

    def test_social_keeps_excerpt_vs_body_and_ignores_unrecognized_files(self):
        base = Path('data/index/jiuyangongshe/2026-11-26')
        item = dict(platform='jiuyangongshe', title='同题', text='preview', url='https://example.org/1',
                    text_scope='listing_excerpt', observed_at_utc='2026-11-26T03:05:07Z', published_at_raw='2026-11-25 23:58:00')
        self.put(base/'study-publish-opencli-pilot.jsonl', blob(item))
        self.put(base/'article-body-opencli-pilot.jsonl', blob(dict(item, text_scope='article_body', text='long body')))
        self.put(base/'inventory.jsonl', b'not a record\n')
        result = self.collect('social', 'jiuyangongshe')
        self.assertEqual({r[3]['text_scope'] for r in result}, {'article_body','listing_excerpt'})
        self.assertEqual({r[1] for r in result}, {'2026-11-25'})
        self.assertEqual({r[3]['text'] for r in result}, {'preview','long body'})

    @unittest.skipUnless(shutil.which('duckdb'), 'DuckDB CLI needed for Parquet only')
    def test_social_reads_real_parquet_and_keeps_observation_fields(self):
        rel = 'data/index/douyin-search/2026-12-07/part-123456.parquet'
        path = self.root / rel
        path.parent.mkdir(parents=True)
        literal = path.as_posix().replace("'", "''")
        subprocess.run([shutil.which('duckdb'), '-init', os.devnull, '-batch', ':memory:', '-c',
                        "SET autoinstall_known_extensions=false; SET autoload_known_extensions=false; "
                        "COPY (SELECT 'demo' AS keyword, 1 AS rank, 'caption' AS \"desc\", "
                        "NULL::INT AS comments, 'https://example.org/video/1' AS url, "
                        f"'2026-12-07 12:34' AS taken_at) TO '{literal}' (FORMAT PARQUET)"], check=True)
        row, = self.collect('social','douyin-search')
        self.assertEqual(row[1:3], ('2026-12-07','douyin-search'))
        self.assertEqual((row[3]['desc'], row[3]['origin']), ('caption', rel))
        self.assertIsNone(row[3]['comments'])
        self.put('data/staging/douyin-search/run-2026-12-07-123456.json',
                 blob(dict(status='published', parquet=rel, rows=2)))
        with self.assertRaisesRegex(ValueError, 'row count'):
            self.collect('social', 'douyin-search')

    def test_missing_input_and_bad_selector_are_not_empty_success(self):
        for dataset in DATASETS:
            with self.subTest(dataset=dataset), self.assertRaises(FileNotFoundError):
                self.collect(dataset)
            with self.subTest(dataset=dataset), self.assertRaises(ValueError):
                self.collect(dataset, '../../outside')
        self.assertEqual(list(self.root.iterdir()), [])

    def test_reject_linked_data_directory(self):
        outside = self.root.parent / 'other'
        outside.mkdir()
        try:
            (self.root/'data').symlink_to(outside, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f'symlinks unavailable: {exc}')
        with self.assertRaises(ValueError):
            self.collect('cctv-early')
