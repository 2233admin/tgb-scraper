"""Refresh TDX JHZx news indexes and fill missing (edition, channel) pairs within a window."""
import argparse
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import uuid

from nmd_runtime.acquisition_cache import DEFAULT, capture, replay

SOURCE = 'tdx:jhzx'
KEYS = ('2', '3', '4')


def query(exe, name, *args):
    raw = subprocess.run([exe, 'news-zx', '--query', name, *args, '--json'],
                         capture_output=True, timeout=20, check=True).stdout
    doc = json.loads(raw)
    if doc.get('ok') is not True or doc.get('partial') is not False or not isinstance(doc.get('items'), list):
        raise ValueError('incomplete TDX response')
    return doc['items']


def legacy_indexes(folder):
    if folder is None:
        return {}
    meta = json.loads((folder/'receipt.json').read_text(encoding='utf-8'))['tdx']
    groups = defaultdict(list)
    for line in (folder/'tdx-jhzx.jsonl').read_text(encoding='utf-8').splitlines():
        r = json.loads(line)
        if r['source_id'] == 'tdx-jhzx':
            groups[(r['edition_date'], r['edition_key'])].append(r)
    result = {}
    for e in meta['editions']:
        key = e['date'], e['key']; rows = groups[key]
        if rows and len({r['upstream_id'] for r in rows}) == len(rows) == e['rows']:
            result[key] = rows
    return result


def collect(exe, end, days, db, out, prior=None, fetch=query, *, reuse_empty=False):
    if not 1 <= days <= 7:
        raise ValueError('days must be 1..7')
    run = out/uuid.uuid4().hex
    run.mkdir(parents=True)
    old = legacy_indexes(prior)
    receipts = []
    normalized = []
    stage = 'jhzx_dates'; scope = ''; source = SOURCE
    try:
        dates = fetch(exe, stage)
        latest = {str(r['t004']):datetime.strptime(str(r['newdate']), '%Y%m%d').date() for r in dates}
        if not all(k in latest for k in KEYS):
            raise ValueError('no edition boundary for selected channels')
        catalog = capture(db, source, dates, stage=stage)
        for offset in range(days):
            day = end-timedelta(days=offset)
            for k in KEYS:
                stage = 'jhzx_list'; scope = f'{day.isoformat()}:{k}'
                row = dict(edition_date=str(day), edition_key=k)
                if day > latest[k]:
                    receipts.append(dict(row, status='beyond_reported_date')); continue
                batch = None
                if day < latest[k]:
                    with closing(sqlite3.connect(db)) as con:
                        found = con.execute('SELECT id FROM batches WHERE source=? AND stage=? AND scope=? AND outcome IN (?,?) ORDER BY rowid DESC LIMIT 1',
                                            (source,stage,scope,'captured','empty' if reuse_empty else 'captured')).fetchone()
                    batch = found[0] if found else None
                    if not batch and (str(day),k) in old:
                        rows = old[str(day),k]
                        normalized.extend(rows)
                        receipts.append(dict(row,status='prior_evidence',rows=len(rows),file=str(prior/'tdx-jhzx.jsonl'))); continue
                cached = bool(batch)
                if not batch:
                    items = fetch(exe, stage, '--key',k,'--date',day.strftime('%Y%m%d'))
                    if not all(isinstance(r,dict) and type(r.get('rec_id')) is int and r['rec_id']>0 and isinstance(r.get('title'),str) and r['title'].strip() for r in items):
                        raise ValueError('malformed JHZx index row')
                    batch = capture(db, source, items, stage=stage,scope=scope)
                obs = replay(db,batch)
                for r in obs['rows']:
                    normalized.append(dict(row,source_id='tdx-jhzx',upstream_id=str(r['rec_id']),info_type=r.get('info_type'),title=r['title'],
                                           published_at=None,url=None,verified_at_utc=obs['captured_at'],batch_id=batch))
                receipts.append(dict(row,status='cached' if cached else obs['outcome'],rows=obs['count'],batch_id=batch))
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError) as exc:
        receipts.append(dict(scope=scope,stage=stage,status='error',reason=type(exc).__name__))
    manifest=dict(source=source,window=[str(end-timedelta(days=days-1)),str(end)],keys=KEYS,stopped_on_error=any(r['status']=='error' for r in receipts),
                  dates_batch=locals().get('catalog'),editions=receipts,rows=len(normalized),unique_ids=len({r['upstream_id'] for r in normalized}))
    (run/'index.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in normalized),encoding='utf-8')
    (run/'receipt.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    return run, manifest


if __name__ == '__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--cli',default=os.environ.get('TDX_CLI') or shutil.which('tdx-cli'))
    ap.add_argument('--end',type=date.fromisoformat,default=datetime.now(timezone(timedelta(hours=8))).date())
    ap.add_argument('--days',type=int,choices=range(1,8),default=3)
    ap.add_argument('--prior',type=Path,help='previous verified TDX recovery directory')
    a=ap.parse_args()
    if not a.cli: ap.error('provide --cli or TDX_CLI')
    folder,m=collect(a.cli,a.end,a.days,DEFAULT,DEFAULT.parent/'news-roll/tdx-jhzx',a.prior)
    print(json.dumps({'run':str(folder),**m},ensure_ascii=False))
    raise SystemExit(int(m['stopped_on_error']))
