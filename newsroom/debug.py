"""Read-only shell view of news/hot acquisition, host restrictions and TDX progress."""
import argparse
import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone, timedelta
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / 'data'
CST = timezone(timedelta(hours=8))


def ro(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=1))


def clock(ts):
    if isinstance(ts, str):
        ts = datetime.fromisoformat(ts).timestamp()
    return datetime.fromtimestamp(ts, CST).strftime('%m-%d %H:%M:%S')


def frame(data=DATA):
    yield f'NEWS / HOT DEBUG   read-only   screen {clock(time.time())} Beijing   Ctrl+C to stop'
    yield 'CACHE TIME      SOURCE                       OUTCOME    ROWS   BATCH (not publication time)'
    with ro(data/'acquisition-cache.sqlite3') as db:
        for prefix in ('news:', 'hot:'):
            for ts, src, status, count, batch in db.execute('SELECT captured_at,source,outcome,count,id FROM batches WHERE source GLOB ? ORDER BY rowid DESC LIMIT 5', (prefix+'*',)):
                yield f'{clock(ts)}  {src:28} {status:9} {str(count):>4}   {batch}'
    health = json.loads((data/'health.json').read_bytes())
    for name, state in sorted(health.items()):
        if state.get('reason') in ('HTTP 401','HTTP 403','HTTP 429'):
            yield f"LAST HTTP   {name}  {state['reason']}  at {clock(state['last'])}"
    policy = data/'news-host-policy.sqlite3'
    if not policy.exists():
        yield 'HOST POLICY   no runtime database yet (not proof of zero restrictions)'
    else:
        with ro(policy) as db:
            holds = list(db.execute('SELECT host,review,retry_at,reason FROM host_policy WHERE review OR retry_at>0 ORDER BY host'))
            legacy = list(db.execute('SELECT source FROM legacy_review WHERE reviewed=0 ORDER BY source'))
        yield f'HOST POLICY   {len(holds)} tracked hosts, {len(legacy)} legacy holds'
        for host, review, until, reason in holds:
            label = 'permission review' if review else ('cooldown until '+clock(until) if until>time.time() else 'eligible for recovery check')
            yield f'  {host}: {reason} / {label}'
        for (src,) in legacy:
            yield f'  {src}: permission review (legacy receipt)'
    for path in sorted((data/'news-roll/tdx-jhzx').glob('progress-*.json')):
        p = json.loads(path.read_bytes()); windows = p['windows']
        earliest = windows[-1]['range'][0] if windows else 'none'
        yield f"TDX {p['status']}  verified through {earliest}  {len(windows)} windows  {sum(w['rows'] for w in windows)} index rows  checkpoint {clock(p['updated_at'])}"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--watch', action='store_true', help='refresh local view every five seconds')
    args = ap.parse_args()
    try:
        while True:
            try:
                output = '\n'.join(frame())
            except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
                output = f'Local evidence unavailable: {type(exc).__name__}: {exc}'
                if not args.watch:
                    ap.exit(1, output+'\n')
            print(('\x1b[2J\x1b[H' if args.watch else '')+output, flush=True)
            if not args.watch:
                break
            time.sleep(5)
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
