"""Incremental projection of immutable receipts into a separate, local evidence store."""
import asyncio
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import sqlite3
import time

import pyarrow as pa
import pyarrow.parquet as pq

from crawler_jobs import load_jobs
from hot_facts import FACT_RULE
from hot_semantics import MODELS, PROMPT, clean_batch
from hot_series import EPOCH, US, batch_info, export_batch
from news_organization import _record, _supported
from . import knowledge, related
from .receipts import _reader, replay


RULE = sha256(PROMPT.encode()).hexdigest()
PROFILE = json.dumps([RULE, FACT_RULE, MODELS])


def connect(root):
    path = root / 'data/pipeline.sqlite3'
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    try:
        db.execute('PRAGMA journal_mode=WAL')
        knowledge.init(db)
        related.init(db)
        db.executescript('''
            CREATE TABLE IF NOT EXISTS pipeline_batch(
                batch TEXT PRIMARY KEY, source TEXT NOT NULL, observed_us INTEGER NOT NULL,
                outcome TEXT NOT NULL, error TEXT, state TEXT NOT NULL, profile TEXT NOT NULL,
                receipt_hash TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS pipeline_row(
                batch TEXT NOT NULL REFERENCES pipeline_batch, ordinal INTEGER NOT NULL,
                observation TEXT NOT NULL REFERENCES observation, source TEXT NOT NULL,
                body TEXT NOT NULL, digest TEXT NOT NULL, profile TEXT NOT NULL,
                status TEXT NOT NULL, result TEXT NOT NULL, PRIMARY KEY(batch,ordinal));
            CREATE INDEX IF NOT EXISTS pipeline_cache ON pipeline_row(source,profile,digest,status);
            CREATE INDEX IF NOT EXISTS pipeline_evidence ON pipeline_row(observation);
            CREATE INDEX IF NOT EXISTS pipeline_review ON pipeline_row(status,batch,ordinal);
        ''')
        return db
    except BaseException:
        db.close()
        raise


def reader(root):
    path = (root / 'data/pipeline.sqlite3').resolve().as_uri()
    return sqlite3.connect(path + '?mode=ro', uri=True, timeout=30)


def check_locator(db, decision):
    row = db.execute('SELECT result, body FROM pipeline_row WHERE observation=? LIMIT 1',
                     (decision['observation'],)).fetchone()
    if not row or not row[1] or decision['locator'] != json.loads(row[0])['field']:
        raise ValueError('locator must match the observed nonempty title or text field')


def records(db, *, batch=None, status=None, source=None, limit=None):
    filters = {k: v for k, v in [('batch', batch), ('status', status), ('source', source)] if v is not None}
    query = 'SELECT result FROM pipeline_row'
    if filters:
        query += ' WHERE ' + ' AND '.join(k + '=?' for k in filters)
    for result, in db.execute(query + ' ORDER BY batch,ordinal LIMIT ?', (*filters.values(), -1 if limit is None else limit)):
        yield json.loads(result)


def _micros(value):
    instant = datetime.fromisoformat(value)
    if instant.utcoffset() is None:
        raise ValueError('missing capture timezone')
    return (instant.astimezone(timezone.utc) - EPOCH) // US


def _project(root, cache, job, batch, writer):
    if job:
        path = export_batch(cache, job, batch, root / 'data/series', writer=writer)
        info = batch_info(path)
        points = pq.ParquetFile(path).read(columns=['ordinal', 'item', 'title', 'text', 'url']).to_pylist()
        for row in points:
            row['item'] = json.dumps([info['scope'], row['item']], ensure_ascii=False) if row['item'] else None
            row['revision'] = sha256(json.dumps([row['title'], row['text'], row['url']]).encode()).hexdigest()
        return info, points
    receipt = replay(cache, batch)
    if not _supported(receipt['source'], receipt['stage']):
        raise ValueError('unsupported news capture stage: ' + receipt['stage'])
    info = dict(batch_id=batch, observed_us=_micros(receipt['captured_at']),
                **{k: receipt[k] for k in ('scope', 'source', 'outcome', 'error', 'sha256', 'stage')})
    points = []
    for i, raw in enumerate(receipt['rows'] or []):
        version, _ = _record(info['source'], batch, i, raw)
        points.append(dict(ordinal=i, item=version[2], revision=version[0],
                           title=raw.get('title') if version[3] else None,
                           text=raw.get('text') if version[4] else None, url=raw.get('url')))
    return info, points


def _text(point):
    for field in ('text', 'title'):
        value = point.get(field)
        if isinstance(value, str) and value.strip():
            return field, value
    return 'title', ''


async def _classify(db, info, points, external, options):
    answers = {}
    missing = []
    for point in points:
        i = point['ordinal']
        field, body = _text(point)
        digest = sha256(body.encode()).hexdigest()
        identity = dict(batch_id=info['batch_id'], ordinal=i, field=field, sha256=digest)
        cached = db.execute('''SELECT result FROM pipeline_row WHERE source=? AND profile=? AND digest=?
            AND status IN ('labeled','review') AND body=? LIMIT 1''',
            (info['source'], PROFILE, digest, body)).fetchone()
        if cached:
            previous = json.loads(cached[0])
            answers[i] = previous | identity | {'reused_from': previous.get('reused_from', [previous['batch_id'], previous['ordinal']])}
        elif not body or not external:
            answers[i] = dict(**identity, status='pending' if body else 'empty',
                              reason='local_only' if body else 'no_text', facts=[], label=None)
        else:
            missing.append(dict(batch_id=info['batch_id'], ordinal=i, text=point.get('text'), title=point.get('title')))
    if missing:
        results = await clean_batch(pa.RecordBatch.from_pylist(missing), split_invalid=True, **options)
        answers.update((r['ordinal'], r) for r in results)
    return answers


def _store(db, info, points, answers, profile):
    batch, source, observed = info['batch_id'], info['source'], info['observed_us']
    receipt_hash = sha256(json.dumps(info, sort_keys=True).encode()).hexdigest()
    old = db.execute('SELECT receipt_hash FROM pipeline_batch WHERE batch=?', (batch,)).fetchone()
    if old and old[0] != receipt_hash:
        raise ValueError('receipt identity or mapping changed')
    state = 'complete'
    for result in answers.values():
        if result['status'] == 'pending':
            state = 'local' if result['reason'] == 'local_only' else 'pending'
            break
    db.execute('''INSERT INTO pipeline_batch VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(batch)
        DO UPDATE SET state=excluded.state, profile=excluded.profile''',
        (batch, source, observed, info['outcome'], info['error'], state, profile, receipt_hash))
    available = time.time_ns() // 1000
    for point in points:
        i = point['ordinal']
        item = point['item'] or f'receipt:{batch}:{i}'
        origin_source = point.get('source', source)
        # Each receipt has its own clock. Repeated material keeps its first admission clocks.
        first = db.execute('''SELECT first_seen_at, available_at FROM observation
            WHERE source=? AND item=? AND revision=?''', (origin_source, item, point['revision'])).fetchone()
        seen_us, ready_us = first or (observed, available)
        obs = knowledge.observe(db, batch_id=batch, ordinal=i, source=origin_source, item=item,
                                revision=point['revision'], seen_us=seen_us, available_us=ready_us)
        field, text = _text(point)
        result = answers[i] | dict(source=origin_source, observed_us=observed, observation_id=obs,
                                   item=item, url=point.get('url'), scope=info['scope'])
        if result['field'] != field or result['sha256'] != sha256(text.encode()).hexdigest():
            raise ValueError('cleaning result does not match input')
        related.index(db, obs, text, result['facts'], seen_us)
        db.execute('''INSERT INTO pipeline_row VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(batch,ordinal)
            DO UPDATE SET profile=excluded.profile,status=excluded.status,result=excluded.result''',
            (batch, i, obs, origin_source, text, result['sha256'], profile, result['status'],
             json.dumps(result, ensure_ascii=False)))
    return state


async def sync(root, source, *, external=False, limit=100, writer=None, **options):
    if 'prompt' in options or 'split_invalid' in options:
        raise ValueError('sync requires the registered default cleaning profile')
    if not 1 <= limit <= 1000:
        raise ValueError('limit must be 1..1000')
    job = None
    if source.startswith('hot:'):
        config = root / 'crawlers.json'
        jobs = load_jobs(config) if config.exists() else load_jobs()
        job = next((j for j in jobs if 'hot:' + j.id == source), None)
        if job is None:
            raise ValueError('unknown hot job: ' + source)
        writer = writer or os.environ.get('TGB_SERIES_WRITER') or 'hot-series'
    elif not source.startswith('news:') and source != 'tdx:jhzx':
        raise ValueError('expected a news:, hot: or tdx:jhzx source')
    root = root.resolve()
    cache = root / 'data/acquisition-cache.sqlite3'
    report = dict(complete=0, local=0, pending=0, rows=0, capture_errors=0, blocked=None)
    with closing(_reader(cache)) as reader, closing(connect(root)) as db:
        reader.execute('ATTACH DATABASE ? AS derived', ((root / 'data/pipeline.sqlite3').as_uri() + '?mode=ro',))
        # Select by missing identity, not capture time: historical imports may arrive out of order.
        ids = reader.execute('''SELECT b.id FROM batches b LEFT JOIN derived.pipeline_batch d ON d.batch=b.id
            WHERE b.source=? AND (d.batch IS NULL OR (? AND (d.state!='complete' OR d.profile!=?)))
            ORDER BY b.captured_at,b.rowid LIMIT ?''', (source, external, PROFILE, limit)).fetchall()
        for position, (batch,) in enumerate(ids):
            info, points = _project(root, cache, job, batch, writer)
            with db:
                db.execute('BEGIN IMMEDIATE')
                answers = await _classify(db, info, points, external, options)
                state = _store(db, info, points, answers, PROFILE)
            report[state] += 1
            report['rows'] += len(points)
            report['capture_errors'] += info['outcome'] == 'error'
            if state == 'pending':
                report['blocked'] = next(r['reason'] for r in answers.values() if r['status'] == 'pending')
                break
            if external and points and options.get('complete') is None and position + 1 < len(ids):
                await asyncio.sleep(60 / options.get('rpm', 60))
    return report


async def ingest_saved(root, inputs, replies, *, expected_digest=None, observed_at=None):
    """Verify original completion receipts offline, then ingest the same evidence rows."""
    from tools.replay_semantics import replay as replay_saved

    sample = json.loads(inputs)
    stamp = sample.get('observed_at') or observed_at
    if not stamp:
        raise ValueError('original observation time is required')
    verified = await replay_saved(inputs, replies, expected_digest=expected_digest)
    summary = verified['summary']
    digest = summary['input_sha256']
    answers = {r['ordinal']: r for r in verified['rows']}
    if any(r['status'] == 'pending' for r in answers.values()):
        raise ValueError('incomplete saved replies')
    points = []
    for i, raw in enumerate(sample['rows']):
        points.append(dict(ordinal=i, source=raw['source'], title=raw['title'], url=raw['url'],
                           item=raw['url'] or f'receipt:{digest}:{i}', revision=answers[i]['sha256']))
    info = dict(batch_id=digest, observed_us=_micros(stamp), source='saved:titles', scope='',
                outcome='captured', error=None, sha256=digest, replies_sha256=summary['replies_sha256'])
    with closing(connect(root)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        _store(db, info, points, answers, 'saved:' + summary['replies_sha256'])
    return summary
