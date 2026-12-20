"""Offline ID reconciliation for two Jin10 live batches and a saved same-channel history page."""
import argparse
import hashlib
import json
from pathlib import Path
from datetime import datetime, timezone, timedelta
from nmd_runtime.acquisition_cache import replay

SOURCE = 'news:jin10-flash'
CN = timezone(timedelta(hours=8))
RECEIPT = 'ops/jin10-item-reconciliation.json'


def compare(before, after, history):
    for b in (before, after):
        if (b['source'], b['stage'], b['scope'], b['outcome']) != (SOURCE, 'parsed_rows', '', 'captured'):
            raise ValueError('expected a captured Jin10 list batch')
    lo, hi = [datetime.fromisoformat(b['captured_at']) for b in (before, after)]
    if lo >= hi or history['status'] != 200:
        raise ValueError('invalid window or unsuccessful history page')
    live = {}
    pages = []
    for b in (before, after):
        keys = set()
        for rank, r in enumerate(b['rows'], 1):
            key = r['_origin_key'].removeprefix('id:')
            if not key.isdigit() or key in keys:
                raise ValueError('missing or duplicate live identity')
            keys.add(key)
            if lo < datetime.fromisoformat(r['published_at']) <= hi:
                live.setdefault(key, dict(id=key, published_at=r['published_at'], observed_at=r['_observed_at'], batch=b['id'], rank=rank))
        pages.append(keys)
    hist = {}
    times = []
    for rank, r in enumerate(history['data'], 1):
        stamp = datetime.strptime(r['time'], '%Y-%m-%d %H:%M:%S').replace(tzinfo=CN)
        times.append(stamp)
        if lo < stamp <= hi:
            key = str(r['id'])
            if not key.isdigit() or key in hist:
                raise ValueError('invalid history identity')
            hist[key] = dict(rank=rank, published_at=stamp.isoformat())
    if not times or times != sorted(times, reverse=True) or times[0] > hi or times[-1] >= lo:
        raise ValueError('history page does not establish requested cursor window')
    return dict(source=SOURCE, previous_batch=before['id'], closing_batch=after['id'], start_exclusive=lo.isoformat(), end_inclusive=hi.isoformat(),
                at_close=dict(overlap=len(set.intersection(*pages)), completeness='unknown', items=list(live.values())),
                retrospective=dict(matched=len(hist.keys() & live.keys()), history_only=sorted(hist.keys()-live.keys()), live_only=sorted(live.keys()-hist.keys()),
                                   items=[dict(id=k, history=hist.get(k), live=live.get(k), result='matched' if k in hist and k in live else 'history_only' if k in hist else 'live_only') for k in sorted(live.keys()|hist.keys())]))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('previous', 'closing', 'history'):
        p.add_argument(name)
    args = p.parse_args()
    data = Path(__file__).resolve().parent.parent/'data'
    raw = Path(args.history).read_bytes()
    report = compare(*(replay(data/'acquisition-cache.sqlite3', k) for k in (args.previous,args.closing)), json.loads(raw))
    report['retrospective'].update(checked_at=datetime.now(timezone.utc).isoformat(), history_file=Path(args.history).name, history_sha256=hashlib.sha256(raw).hexdigest())
    with (data/RECEIPT).open('x',encoding='utf-8') as f:
        json.dump(report,f,ensure_ascii=False,indent=2)
    print(data/RECEIPT, report['retrospective']['matched'])
