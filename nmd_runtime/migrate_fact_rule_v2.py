"""Re-run literal facts with the v2 index filter and rebuild rel_code/rel_entity.

literal-v1 indexed stock-exchange indices (上证指数 000001, 沪深300 000300, …) as
code/company facts. literal-v2 blacklists them. This re-extracts facts from the
text_store body for every row and rebuilds the related-code/entity postings.
Run on a COPY first. Usage: python -m nmd_runtime.migrate_fact_rule_v2 --db X
"""
import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hot.facts import FACT_RULE, literal_facts
from nmd_runtime import related


def backfill(db):
    rows = db.execute('''SELECT r.observation, r.result, t.body FROM pipeline_row r
        JOIN text_store t ON t.digest=r.digest''').fetchall()
    rewritten = 0
    t0 = time.time()
    for n, (obs, result_json, body) in enumerate(rows):
        result = json.loads(result_json)
        result['fact_rule'] = FACT_RULE
        result['facts'] = literal_facts(body or '', 0, len(body or ''))
        db.execute('UPDATE pipeline_row SET result=? WHERE observation=?',
                   (json.dumps(result, ensure_ascii=False), obs))
        related.index(db, obs, body or '', result['facts'], result['observed_us'])
        rewritten += 1
        if n % 20000 == 0 and n:
            print(f'{n}/{len(rows)} rows, {time.time()-t0:.0f}s', flush=True)
    return dict(rows=rewritten,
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
        print('fact_rule_v2 backfill:', stats)
        db.execute('VACUUM')
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == '__main__':
    main()
