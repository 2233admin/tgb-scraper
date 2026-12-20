"""Continue a finite TDX news-index backfill backwards, checkpointing verified windows."""
import argparse
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import time

from nmd_runtime.acquisition_cache import DEFAULT, replay
from tdx.history import KEYS, SOURCE, collect, query

DAY = timedelta(days=1)


def _save(path, state):
    tmp = path.with_suffix('.tmp')
    state['updated_at'] = datetime.now(timezone.utc).isoformat()
    with tmp.open('w', encoding='utf-8') as stream:
        json.dump(state, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)


def _verify(run, db, start, end):
    receipt = json.loads((run/'receipt.json').read_text(encoding='utf-8'))
    if receipt['stopped_on_error']:
        raise RuntimeError(f"partial window: {receipt['editions'][-1]}")
    dates = {str(start + DAY*i) for i in range((end-start).days+1)}
    required = {(d,k) for d in dates for k in KEYS}
    editions = receipt['editions']
    if (receipt['source'] != SOURCE or receipt['window'] != [str(start), str(end)] or len(editions) != len(required)
            or required != {(r['edition_date'],r['edition_key']) for r in editions}):
        raise ValueError('edition coverage mismatch')
    indexed = defaultdict(list)
    with (run/'index.jsonl').open(encoding='utf-8') as stream:
        for line in stream:
            r = json.loads(line)
            indexed[r['batch_id']].append((r['edition_date'],r['edition_key'],r['upstream_id'],r['title']))
    empty = rows = 0
    for e in editions:
        d,k = e['edition_date'],e['edition_key']
        if e['status'] not in ('captured','cached','empty'):
            raise ValueError(f'unverified edition: {d}:{k}')
        obs = replay(db,e['batch_id'])
        if (obs['source'],obs['stage'],obs['scope']) != (SOURCE,'jhzx_list',f'{d}:{k}') or obs['rows'] is None:
            raise ValueError('cached scope mismatch')
        expected = [(d,k,str(r['rec_id']),r['title']) for r in obs['rows']]
        if len(expected) != e['rows'] or expected != indexed.pop(e['batch_id'], []):
            raise ValueError(f'index mismatch: {d}:{k}')
        rows += len(expected)
        empty += not expected
    if indexed or rows != receipt['rows']:
        raise ValueError('unexpected index rows')
    return dict(range=receipt['window'], run=run.name, editions=len(editions), empty=empty, rows=rows)


def backfill(exe, end, since, db, out, *, fetch=query):
    if since > end:
        raise ValueError('since must be on or before end')
    out.mkdir(parents=True, exist_ok=True)
    path = out/f'progress-{end}-{since}.json'
    # Separate lock database: crash releases the OS lock; ordinary news/cache writers never share it.
    with closing(sqlite3.connect(out/'continuation-lock.sqlite3',timeout=0)) as lock:
        lock.execute('BEGIN IMMEDIATE')
        state = (json.loads(path.read_text(encoding='utf-8')) if path.exists() else
                 dict(end=str(end), since=str(since), next_end=str(end), windows=[], status='ready'))
        cursor = end
        for w in state['windows']:
            start = max(since,cursor-6*DAY)
            if cursor < since or w['range'] != [str(start),str(cursor)]:
                raise ValueError('broken checkpoint chain')
            cursor = start-DAY
        if state['next_end'] != (str(cursor) if cursor >= since else None):
            raise ValueError('checkpoint cursor mismatch')
        while cursor >= since:
            start = max(since,cursor-6*DAY)
            state.update(status='running', error=None, active_window=[str(start),str(cursor)])
            _save(path,state)
            run = None
            try:
                run, _ = collect(exe,cursor,(cursor-start).days+1,db,out,fetch=fetch,reuse_empty=True)
                window = _verify(run,db,start,cursor)
            except (Exception, KeyboardInterrupt) as exc:
                state.update(status='paused',error=f'{type(exc).__name__}: {exc}',failed_run=run.name if run else None)
                _save(path,state)
                raise
            cursor = start-DAY
            state['windows'].append(window)
            state.update(next_end=str(cursor) if cursor >= since else None, active_window=None,
                         status='ready' if cursor >= since else 'complete', failed_run=None)
            _save(path,state)
            print(json.dumps({'verified':window,'next_end':state['next_end']}),flush=True)
        return state


def paced_query(exe, name, *args):
    time.sleep(1)
    return query(exe,name,*args)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--end',required=True,type=date.fromisoformat)
    ap.add_argument('--since',required=True,type=date.fromisoformat)
    ap.add_argument('--cli',default=os.environ.get('TDX_CLI') or shutil.which('tdx-cli'))
    args = ap.parse_args()
    if not args.cli:
        ap.error('provide --cli or TDX_CLI')
    backfill(args.cli,args.end,args.since,DEFAULT,DEFAULT.parent/'news-roll/tdx-jhzx',fetch=paced_query)
