"""Wait locally for the first attempted filing receipt from a regular Jin10 poll."""
import argparse
import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def wait_first(*, next_poll=False):
    since = datetime.now(timezone.utc).isoformat(timespec='microseconds')
    uri = (Path(__file__).resolve().parent.parent/'data/state.db').as_uri()+'?mode=ro'
    while True:
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.row_factory = sqlite3.Row
            if next_poll:
                exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jin10_poll_receipts'").fetchone()
                row = exists and db.execute('''SELECT run_id,recorded_at,classifier,argv,outcome,parsed,checked,hits,queued,part,reason
                    FROM jin10_poll_receipts WHERE recorded_at >= ? ORDER BY recorded_at,rowid LIMIT 1''', (since,)).fetchone()
                if row:
                    print(json.dumps(dict(row), ensure_ascii=False), flush=True)
                    return
            else:
                row = db.execute("""SELECT run_id,code,seed,receipt FROM flash_followups WHERE source='jin10-flash'
                    AND run_id GLOB 'poll-*' AND rule='jin10-cninfo/1' AND state='finished'
                    AND json_array_length(receipt,'$.steps')>0 ORDER BY finished_at,rowid LIMIT 1""").fetchone()
        if row:
            print(json.dumps(dict(run_id=row[0],code=row[1],seed=json.loads(row[2]),receipt=json.loads(row[3])),ensure_ascii=False),flush=True)
            return
        time.sleep(60)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--next-poll', action='store_true', help='wait for the next regular poll decision, even on no match')
    wait_first(next_poll=parser.parse_args().next_poll)
