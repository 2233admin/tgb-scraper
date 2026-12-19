"""Backfill local facts for stored rows and rebuild the related-code/entity index.

The ingestion path now computes literal facts locally in _store (LOCAL_FACT_RULE),
but rows stored before that change have facts=[] and empty rel_code/rel_entity.
This reads each pipeline_row + text_store body, fills facts when empty, then
re-runs related.index for every rel_obs observation. Run on a COPY first.
Usage: python -m nmd_runtime.migrate_local_facts --db data/pipeline.sqlite3
"""
import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hot_facts import FACT_RULE as LOCAL_FACT_RULE, literal_facts
from nmd_runtime import related


def backfill(db):
    rows = db.execute('''SELECT r.observation, r.result, t.body FROM pipeline_row r
        JOIN text_store t ON t.digest=r.digest''').fetchall()
    filled = 0
    t0 = time.time()
    for n, (obs, result_json, body) in enumerate(rows):
        result = json.loads(result_json)
        if not result.get('facts') and body:
            result['fact_rule'] = LOCAL_FACT_RULE
            result['facts'] = literal_facts(body, 0, len(body))
            db.execute('UPDATE pipeline_row SET result=? WHERE observation=?',
                       (json.dumps(result, ensure_ascii=False), obs))
            filled += 1
        related.index(db, obs, body or '', result.get('facts') or [], result['observed_us'])
        if n % 20000 == 0 and n:
            print(f'{n}/{len(rows)} rows, {filled} filled, {time.time()-t0:.0f}s', flush=True)
    return dict(rows=len(rows), filled=filled,
                rel_code=db.execute('SELECT count(*) FROM rel_code').fetchone()[0],
                rel_entity=db.execute('SELECT count(*) FROM rel_entity').fetchone()[0])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--db', required=True)
    args = ap.parse_args()
    db = sqlite3.connect(args.db, timeout=60)
    try:
        db.executescript('PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;')
        db.execute('BEGIN IMMEDIATE')
        stats = backfill(db)
        db.commit()
        print('backfill:', stats)
        db.execute('VACUUM')
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == '__main__':
    main()
