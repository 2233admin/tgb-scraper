"""Compare ordered first-page receipts offline. A shared anchor is not proof of completeness."""
import argparse
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from nmd_runtime.acquisition_cache import _reader, replay
from newsroom.temporal import _interval

SINA = 'news:sina-finance-roll'
SOURCES = (SINA, 'news:cn-cls-telegraph', 'news:jin10-flash', 'news:cn-gelonghui-live', 'news:intl-mktnews-flash')
RULE = 'first-page/1'
LOG = 'news-coverage.sqlite3'
DATA = Path(__file__).resolve().parent.parent / 'data'
CACHE = 'acquisition-cache.sqlite3'
# Only an ordered, single-scope first page is eligible. Do not compare two different feeds.
FILTER = "source=? AND stage='parsed_rows' AND scope=''"


def _page(cache, batch):
    try:
        rec = replay(cache, batch)
    except ValueError as exc:
        return {}, str(exc)
    if rec['outcome'] != 'captured':
        return {}, rec['outcome'] + (': ' + rec['error'] if rec['error'] else '')
    page = {}
    for row in rec['rows']:
        key = row.get('_origin_key') if isinstance(row, dict) else None
        if not isinstance(key, str) or not key.startswith(('url:', 'id:')) or not key.partition(':')[2].strip():
            return {}, 'missing_identity'
        if key in page:
            return {}, 'duplicate_identity'
        page[key] = row
    return page, None


def _compare(prior, current):
    meta, page, error = current
    out = dict(rule=RULE, source=meta['source'], previous=prior[0]['id'] if prior else None,
               previous_at=prior[0]['captured_at'] if prior else None, batch=meta['id'],
               captured_at=meta['captured_at'], count=meta['count'], status='baseline',
               overlap=None, added_ranks=None, removed_ranks=None, reasons=[], items=[])
    if error:
        return out | dict(status='unassessable', reasons=[error])
    if not prior:
        return out
    if prior[2]:
        return out | dict(status='baseline_after_gap')
    old = prior[1]
    last = datetime.fromisoformat(out['previous_at'])
    if datetime.fromisoformat(out['captured_at']) <= last:
        return out | dict(status='unassessable', reasons=['non_increasing_capture_clock'])
    common = page.keys() & old.keys()
    added = [i for i, key in enumerate(page, 1) if key not in old]
    removed = [i for i, key in enumerate(old, 1) if key not in page]
    reasons = set()
    if not common:
        reasons.add('no_shared_anchor')
    else:
        if [k for k in old if k in common] != [k for k in page if k in common]:
            reasons.add('shared_order_changed')
        if removed and removed[0] <= len(common):
            reasons.add('non_tail_departure')
    passed_anchor = False
    for rank, (key, row) in enumerate(page.items(), 1):
        if key in old:
            passed_anchor = True
            continue
        flags = []
        if passed_anchor:
            flags.append('non_prefix_arrival')
        window = _interval(row.get('published_at'), row.get('published_at_precision'), row.get('published_timezone'))
        if window is None:
            flags.append('publication_clock_unavailable')
        elif window[1] <= last:
            flags.append('older_than_previous_capture')
        if flags:
            out['items'].append(dict(rank=rank, origin=key, title=row.get('title'), published_at=row.get('published_at'),
                                     observed_at=row.get('_observed_at'), reasons=flags))
            reasons.update(flags)
    return out | dict(status='review' if reasons else 'no_signal', overlap=len(common), added_ranks=added,
                      removed_ranks=removed, reasons=sorted(reasons))


def _walk(cache, metas):
    prior = None
    for meta in metas:
        current = (meta, *_page(cache, meta['id']))
        yield _compare(prior, current)
        prior = current


def _pending(db, source):
    return [json.loads(r[0]) for r in db.execute('''SELECT evidence FROM reviews WHERE acknowledged_at IS NULL
                   AND json_extract(evidence,'$.source')=? ORDER BY rowid''', (source,))]


def view(data, source=SINA):
    """Recent checks plus durable open incidents; never acknowledge or advance patrol."""
    cache = data / CACHE
    recent = []
    if cache.is_file():
        with closing(_reader(cache)) as db:
            metas = db.execute(f'SELECT source,id,captured_at,count FROM batches WHERE {FILTER} ORDER BY rowid DESC LIMIT 4', (source,)).fetchall()
        recent = list(_walk(cache, reversed(metas)))[-3:]
    pending = []
    if (data / LOG).is_file():
        with closing(_reader(data / LOG)) as db:
            pending = _pending(db, source)
    return dict(rule=RULE, completeness='unknown', recent=recent, open=pending)


def patrol(data, source=SINA):
    """Persist every new review before committing the cursor. Open reviews keep the wake signal active."""
    cache = data / CACHE
    with closing(_reader(cache)) as src, closing(sqlite3.connect(data / LOG, timeout=10)) as db, db:
        # Keep an empty, readable journal even if the first inspection fails.
        db.execute('CREATE TABLE IF NOT EXISTS checkpoint(rule TEXT PRIMARY KEY, pos INTEGER NOT NULL, batch TEXT NOT NULL)')
        db.execute('''CREATE TABLE IF NOT EXISTS reviews(batch TEXT PRIMARY KEY, evidence TEXT NOT NULL,
                    detected_at TEXT NOT NULL, acknowledged_at TEXT, note TEXT)''')
        db.execute('BEGIN IMMEDIATE')
        checkpoint_key = f'{RULE}:{source}'
        if source == SINA:
            # Preserve the cursor from the original single-source patrol.
            db.execute('UPDATE checkpoint SET rule=? WHERE rule=?', (checkpoint_key, RULE))
        prior = db.execute('SELECT pos,batch FROM checkpoint WHERE rule=?', (checkpoint_key,)).fetchone()
        pos = prior[0] if prior else 0
        metas = src.execute(f'SELECT rowid AS pos,source,id,captured_at,count FROM batches WHERE {FILTER} AND rowid>=? ORDER BY rowid', (source,pos))
        cursor = None
        previous = None
        for meta in metas:
            current = (meta, *_page(cache, meta['id']))
            if prior and cursor is None and meta['id'] != prior[1]:
                raise ValueError('coverage cursor no longer matches the acquisition cache')
            already_checked = prior and cursor is None
            cursor = meta
            result = _compare(previous, current)
            previous = current
            if already_checked and result['status'] != 'unassessable':
                continue
            if result['status'] in ('review', 'unassessable'):
                db.execute('INSERT INTO reviews(batch,evidence,detected_at) VALUES (?,?,?) ON CONFLICT(batch) DO NOTHING',
                           (result['batch'], json.dumps(result,ensure_ascii=False), datetime.now(timezone.utc).isoformat()))
        if cursor is None:
            raise ValueError(f'no matching cache receipts for {source}; coverage unknown')
        db.execute('INSERT INTO checkpoint VALUES (?,?,?) ON CONFLICT(rule) DO UPDATE SET pos=excluded.pos,batch=excluded.batch',
                   (checkpoint_key, cursor['pos'], cursor['id']))
        return _pending(db, source)


def acknowledge(data, batch, note):
    if not note.strip():
        raise ValueError('a review note is required')
    with closing(sqlite3.connect((data / LOG).resolve().as_uri()+'?mode=rw', uri=True)) as db, db:
        row = db.execute('''UPDATE reviews SET acknowledged_at=?,note=? WHERE batch=? AND acknowledged_at IS NULL
                         RETURNING json_extract(evidence,'$.source')''',
                         (datetime.now(timezone.utc).isoformat(),note.strip(),batch)).fetchone()
        if row is None:
            raise ValueError('unknown or already acknowledged coverage alert')
        return row[0]


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    select = p.add_mutually_exclusive_group()
    select.add_argument('--source', choices=SOURCES)
    select.add_argument('--ack', metavar='BATCH')
    p.add_argument('--note')
    args = p.parse_args()
    if bool(args.ack) != bool(args.note):
        p.error('--ack and --note must be specified together')
    source = acknowledge(DATA, args.ack, args.note) if args.ack else args.source or SINA
    print(json.dumps(view(DATA, source), ensure_ascii=False, indent=2))
