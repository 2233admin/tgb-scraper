"""One-shot offline migration: one classification row per observation.

pipeline_row used to duplicate every observation once per ingest batch
(9.35 rows/observation on the live data). This collapses it: the newest
row per observation keeps its status/result, ingest_receipt already holds
(batch, ordinal, source, item, revision) provenance for every batch.
Run against a COPY of data/pipeline.sqlite3; on success swap the copy in.
Usage: python -m nmd_runtime.migrate_row_dedup --db data/pipeline.sqlite3-migrated
"""
import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path


def migrate(path):
    db = sqlite3.connect(path, timeout=60)
    try:
        db.executescript('PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;')
        db.execute('BEGIN IMMEDIATE')
        columns = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='pipeline_row'").fetchone()[0]
        if 'observation TEXT PRIMARY KEY' in columns.replace('observation TEXT PRIMARY KEY REFERENCES observation', 'observation TEXT PRIMARY KEY'):
            raise ValueError('pipeline_row already migrated')
        # Newest row per observation wins: max rowid is the last insert.
        db.execute('ALTER TABLE pipeline_row RENAME TO pipeline_row_old')
        db.execute('''CREATE TABLE pipeline_row(
            observation TEXT PRIMARY KEY REFERENCES observation, source TEXT NOT NULL,
            digest TEXT NOT NULL REFERENCES text_store, profile TEXT NOT NULL,
            status TEXT NOT NULL, result TEXT NOT NULL)''')
        db.execute('''INSERT INTO pipeline_row(observation, source, digest, profile, status, result)
            SELECT observation, source, digest, profile, status, result FROM pipeline_row_old old
            WHERE rowid = (SELECT max(rowid) FROM pipeline_row_old same WHERE same.observation = old.observation)''')
        # Every dropped row must be receipt-provenanced and status-uniform per observation.
        divergent = db.execute('''SELECT count(*) FROM (SELECT observation FROM pipeline_row_old
            GROUP BY observation HAVING count(DISTINCT status) > 1)''').fetchone()[0]
        if divergent:
            raise ValueError(f'{divergent} observations have divergent status; refusing to collapse')
        orphan = db.execute('''SELECT count(*) FROM pipeline_row_old o LEFT JOIN ingest_receipt ir
            ON ir.observation=o.observation AND ir.batch_id=o.batch
            WHERE ir.batch_id IS NULL''').fetchone()[0]
        if orphan:
            raise ValueError(f'{orphan} old rows lack a matching receipt; refusing to collapse')
        db.execute('DROP TABLE pipeline_row_old')
        for sql in ('''CREATE INDEX pipeline_cache ON pipeline_row(source,profile,digest,status)''',
                    '''CREATE INDEX pipeline_published ON pipeline_row(json_extract(result,'$.published_us'))''',
                    '''CREATE INDEX pipeline_review ON pipeline_row(status)'''):
            db.execute(sql)
        db.commit()
        stats = dict(
            observations=db.execute('SELECT count(*) FROM pipeline_row').fetchone()[0],
            receipts=db.execute('SELECT count(*) FROM ingest_receipt').fetchone()[0],
        )
        db.execute('VACUUM')
        return stats
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', required=True)
    args = ap.parse_args()
    t0 = time.time()
    stats = migrate(args.db)
    print(f'migrated {args.db} in {time.time()-t0:.0f}s: {stats}')


if __name__ == '__main__':
    main()
