"""One-shot offline migration: split body text into text_store, rewrite pipeline_row.

Run against a COPY of data/pipeline.sqlite3; on success swap the copy in.
Usage: python -m nmd_runtime.migrate_text_store --db data/pipeline.sqlite3-migrated
"""
import argparse
import sqlite3
import sys
import time
from pathlib import Path


def migrate(path):
    db = sqlite3.connect(path, timeout=60)
    try:
        db.executescript('PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;')
        db.execute('BEGIN IMMEDIATE')
        db.execute('''CREATE TABLE IF NOT EXISTS text_store(
            digest TEXT PRIMARY KEY, body TEXT NOT NULL, first_seen_us INTEGER NOT NULL)''')
        # Backfill unique texts; first_seen_us = min observation clock among rows carrying the digest.
        db.execute('''INSERT OR IGNORE INTO text_store(digest, body, first_seen_us)
            WITH per_body AS (SELECT digest, body, min(o.first_seen_at) AS first_seen_at
                FROM pipeline_row r JOIN observation o ON o.id = r.observation
                GROUP BY r.digest, r.body)
            SELECT digest, body, first_seen_at FROM per_body''')
        # Verify: every pipeline_row body must now match its digest in text_store.
        bad = db.execute('''SELECT count(*) FROM pipeline_row r LEFT JOIN text_store t ON t.digest=r.digest
            WHERE t.body IS NULL OR t.body != r.body''').fetchone()[0]
        if bad:
            raise ValueError(f'{bad} rows failed digest verification; aborting')
        # Rewrite pipeline_row without body.
        db.execute('ALTER TABLE pipeline_row RENAME TO pipeline_row_old')
        db.execute('''CREATE TABLE pipeline_row(
            batch TEXT NOT NULL REFERENCES pipeline_batch, ordinal INTEGER NOT NULL,
            observation TEXT NOT NULL REFERENCES observation, source TEXT NOT NULL,
            digest TEXT NOT NULL REFERENCES text_store, profile TEXT NOT NULL,
            status TEXT NOT NULL, result TEXT NOT NULL, PRIMARY KEY(batch,ordinal))''')
        db.execute('''INSERT INTO pipeline_row
            SELECT batch, ordinal, observation, source, digest, profile, status, result
            FROM pipeline_row_old''')
        db.execute('DROP TABLE pipeline_row_old')
        for sql in ('''CREATE INDEX pipeline_cache ON pipeline_row(source,profile,digest,status)''',
                    '''CREATE INDEX pipeline_evidence ON pipeline_row(observation)''',
                    '''CREATE INDEX pipeline_published ON pipeline_row(json_extract(result,'$.published_us'))''',
                    '''CREATE INDEX pipeline_review ON pipeline_row(status,batch,ordinal)'''):
            db.execute(sql)
        # Prune lookup postings outside the 7d candidate window.
        try:
            from nmd_runtime import related
        except ImportError:  # direct file run without package on sys.path
            sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
            from nmd_runtime import related
        pruned = related.prune(db)
        db.commit()
        stats = dict(
            texts=db.execute('SELECT count(*) FROM text_store').fetchone()[0],
            rows=db.execute('SELECT count(*) FROM pipeline_row').fetchone()[0],
            pruned=pruned,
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
