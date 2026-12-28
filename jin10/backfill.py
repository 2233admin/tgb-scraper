"""Replay a saved Jin10 window offline; share history ingestion with Gelonghui."""
import argparse
import hashlib
import json
import re
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import httpx
import pyarrow as pa
import pyarrow.parquet as pq

from nmd_runtime.acquisition_cache import _reader, capture, replay
from jin10.item_reconciliation import CN, SOURCE
from newsroom.list_coverage import FILTER

FMT = '%Y-%m-%d %H:%M:%S'
LIMIT = 4


def history_window(lo, hi, fetch, *, pages_limit=LIMIT):
    if lo.utcoffset() is None or hi.utcoffset() is None or lo >= hi:
        raise ValueError('invalid capture window')
    cursor = hi.astimezone(CN).replace(microsecond=0) + timedelta(seconds=1)
    anchor = None
    result = {}
    for _ in range(pages_limit):
        payload = fetch(cursor.strftime(FMT))
        rows = payload.get('data')
        if payload.get('status') != 200 or not isinstance(rows, list) or not rows:
            raise ValueError('empty or unsuccessful history page')
        stamps = [datetime.strptime(r['time'], FMT).replace(tzinfo=CN) for r in rows]
        ids = [str(r['id']) for r in rows]
        if any(not re.fullmatch('[0-9]+', k) for k in ids) or len(set(ids)) != len(ids):
            raise ValueError('invalid history IDs')
        if stamps[0] > cursor or stamps != sorted(stamps, reverse=True):
            raise ValueError('unexpected history order or cursor')
        if anchor is not None and anchor not in zip(ids, stamps):
            raise ValueError('history pages lost shared boundary')
        for k, t, row in zip(ids, stamps, rows):
            if lo < t <= hi:
                result.setdefault(k, row)
        if stamps[-1] <= lo:
            return result
        next_cursor = stamps[-1] + timedelta(seconds=1)
        if next_cursor >= cursor:
            raise ValueError('history cursor stalled')
        anchor = ids[-1], stamps[-1]
        cursor = next_cursor
    raise ValueError('history page budget reached')


def live_ids(batch, source=SOURCE):
    if (batch['source'], batch['stage'], batch['scope'], batch['outcome']) != (source, 'parsed_rows', '', 'captured'):
        raise ValueError('not a successful live list')
    keys = [r.get('_origin_key', '') for r in batch['rows']]
    if not keys or len(keys) != len(set(keys)) or not all(re.fullmatch('id:[0-9]+', k) for k in keys):
        raise ValueError('invalid live IDs')
    return {k[3:] for k in keys}


def ingest(data, db, src, items, missing, closing_id, evidence, replayed, *, identity_known_by=None):
    from news import NEWS_BASE_SCHEMA, map_items, partition_rows_by_month, record_observations
    namespace = 'news:' + src['id']
    label = {'jin10-flash':'jin10-history','cn-gelonghui-live':'gelonghui-history'}[src['id']]
    mapped = map_items(src, [items[k] for k in missing])
    if [r['_origin_key'] for r in mapped] != ['id:'+k for k in missing]:
        raise ValueError('mapped identities differ from history')
    for k, r in zip(missing, mapped):
        ref, observed = evidence[k]
        r.update(source=label, acquisition_mode='backfill', history_ref=ref,
                 upstream_id=k, closing_batch=closing_id, body_complete=bool(r.get('_body_at')))
        if identity_known_by:
            r.update(known_by=identity_known_by, _legacy_known=True)
        if replayed:
            # A saved reconciliation proves identity by this time, not the original page arrival.
            r.update(known_by=observed, _legacy_known=True)
        else:
            r['_observed_at'] = observed
        if r.pop('_body_at', None) and not replayed:
            r['_body_at'] = observed
    if not mapped:
        return dict(written=[], already_present=[], part=None, batch=None)
    batch = capture(data/'acquisition-cache.sqlite3', namespace, mapped, stage='history_rows', scope=closing_id)
    with db:
        db.execute('BEGIN IMMEDIATE')
        new, present = [], []
        for r in mapped:
            old = db.execute('SELECT board FROM seen WHERE code=? AND floor=1', (r['code'],)).fetchone()
            if old and old[0] != src['id']:
                raise ValueError('identity collision across sources')
            if old:
                present.append(r['_origin_key'][3:])
            else:
                new.append(r)
        record_observations(db, namespace, new)
        written_parts = []
        if new:
            schema = NEWS_BASE_SCHEMA
            for name in ('acquisition_mode','upstream_id','known_by','history_ref','closing_batch'):
                schema = schema.append(pa.field(name,pa.string()))
            schema = schema.append(pa.field('body_complete',pa.bool_()))
            buckets = partition_rows_by_month(new)
            for month in sorted(buckets):
                chunk = buckets[month]
                dest = data/'parquet/board=news'/month
                dest.mkdir(parents=True, exist_ok=True)
                key = hashlib.sha256(','.join(sorted(r['code'] for r in chunk)).encode()).hexdigest()[:20]
                part = dest/f"part-history-{closing_id}-{key}-{src['id']}.parquet"
                tmp = part.with_suffix('.tmp')
                try:
                    pq.write_table(pa.Table.from_pylist(chunk, schema=schema), tmp, compression='snappy')
                    tmp.replace(part)
                finally:
                    tmp.unlink(missing_ok=True)
                written_parts.append(part)
            db.executemany('INSERT INTO seen(code,floor,board) VALUES (?,1,?)', [(r['code'],src['id']) for r in new])
    part_rels = [p.relative_to(data).as_posix() for p in written_parts]
    return dict(written=[r['_origin_key'][3:] for r in new], already_present=present,
                part=part_rels[0] if part_rels else None, parts=part_rels, batch=batch)


def recover(data, db, src, before, after, *, saved, expected, known_at):
    prev, curr = live_ids(before), live_ids(after)
    if prev & curr:
        return None
    lo, hi = [datetime.fromisoformat(b['captured_at']) for b in (before,after)]
    work = data/'ops/jin10-backfill'/after['id']/uuid4().hex
    work.mkdir(parents=True)
    report = dict(previous=before['id'], closing=after['id'], start=lo.isoformat(), end=hi.isoformat(),
                  mode='saved', pages=[], completeness='unknown')
    evidence = {}

    def fetch(cursor):
        index = len(report['pages'])
        url = httpx.URL(src['config']['url']).copy_merge_params({'max_time':cursor})
        entry = dict(cursor=cursor, url=str(url))
        report['pages'].append(entry)
        path = saved[index]
        raw = path.read_bytes()
        at = known_at
        ref = path.relative_to(data).as_posix()
        entry.update(file=ref, sha256=hashlib.sha256(raw).hexdigest(), known_by=at)
        payload = json.loads(raw)
        for r in payload.get('data') or []:
            evidence.setdefault(str(r['id']), (ref,at))
        return payload

    try:
        if not hi < datetime.fromisoformat(known_at) <= datetime.now(timezone.utc):
            raise ValueError('invalid retrospective observation time')
        items = history_window(lo,hi,fetch)
        missing = sorted(items.keys()-prev-curr)
        if missing != sorted(expected):
            raise ValueError('history difference disagrees with reconciliation receipt')
        report.update(history_count=len(items), history_only=missing)
        report.update(ingest(data,db,src,items,missing,after['id'],evidence,True), status='reconciled')
    except Exception as exc:
        report.update(status='incomplete', reason=f'{type(exc).__name__}: {exc}')
    report.update(recorded_at=datetime.now(timezone.utc).isoformat(), receipt=(work/'receipt.json').relative_to(data).as_posix())
    tmp = work/'receipt.tmp'
    tmp.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    tmp.replace(work/'receipt.json')
    return report


def after_poll(data, db, src, batch_id, client):
    if src['id'] != 'cn-gelonghui-live':
        raise ValueError('only Gelonghui supports live history recovery')
    from backfill.gelonghui_backfill import recover as history
    cache = data/'acquisition-cache.sqlite3'
    with closing(_reader(cache)) as reader:
        prior = reader.execute(f'''SELECT id,outcome FROM batches WHERE {FILTER}
            AND rowid < (SELECT rowid FROM batches WHERE id=?) ORDER BY rowid DESC LIMIT 1''', ('news:'+src['id'],batch_id)).fetchone()
    if prior and prior['outcome']=='captured':
        return history(data,db,src,replay(cache,prior['id']),replay(cache,batch_id),client=client)


if __name__ == '__main__':
    from news import ROOT, open_state
    p = argparse.ArgumentParser(description='Ingest a saved Jin10 reconciliation; no network requests.')
    p.add_argument('receipt', type=Path)
    args=p.parse_args()
    path=args.receipt.resolve()
    doc=json.loads(path.read_bytes())
    data=ROOT.resolve()/'data'
    retro=doc['retrospective']
    src=next(s for s in json.loads((ROOT/'sources.json').read_bytes())['sources'] if s['id']=='jin10-flash')
    src = src | {'config': src['legacyReplayConfig']}
    batches=[replay(data/'acquisition-cache.sqlite3',doc[k]) for k in ('previous_batch','closing_batch')]
    with closing(open_state(data/'state.db')) as db:
        result=recover(data,db,src,*batches,saved=[path.parent/f for f in retro['history_files']],
                       expected=retro['history_only'],known_at=retro['checked_at'])
    print(json.dumps(result,ensure_ascii=False))
    raise SystemExit(0 if result and result['status']=='reconciled' else 1)
