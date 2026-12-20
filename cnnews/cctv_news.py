"""Direct Tushare Pro broadcast segments. Dates identify broadcasts, not release times."""
from contextlib import closing
from datetime import date, timedelta
import hashlib
import json
import sqlite3

import httpx

from nmd_runtime.acquisition_cache import capture, replay

SOURCE = 'news:tushare-official-cctv_news'
API = 'https://api.tushare.pro/'
FIELDS = ('date', 'title', 'content')
STAGE = 'history_rows'


class InvalidDay(ValueError):
    pass


def segments(payload, day, token):
    if not isinstance(payload, dict) or type(payload.get('code')) is not int:
        raise InvalidDay('invalid Tushare envelope')
    if payload['code'] != 0:
        raise InvalidDay(f"Tushare code {payload['code']}")
    data = payload.get('data')
    if not isinstance(data, dict) or data.get('has_more') or payload.get('has_more'):
        raise InvalidDay('missing or truncated Tushare data')
    fields, items = data.get('fields'), data.get('items')
    if (not isinstance(fields, list) or not all(isinstance(f, str) for f in fields)
            or sorted(fields) != sorted(FIELDS) or not isinstance(items, list)):
        raise InvalidDay('invalid fields or items')
    rows = []
    for item in items:
        if not isinstance(item, list) or len(item) != len(fields):
            raise InvalidDay('invalid segment width')
        row = dict(zip(fields, item)); raw, title, text = (row[f] for f in FIELDS)
        if raw != day.strftime('%Y%m%d') or not all(isinstance(v, str) and v.strip() for v in (title, text)):
            raise InvalidDay('wrong broadcast date or missing title/content')
        if any(token in v for v in (title, text)):
            raise InvalidDay('credential echoed in segment')
        identity = json.dumps([raw, title, text], ensure_ascii=False, separators=(',', ':')).encode()
        rows.append(dict(title=title, text=text, broadcast_date=raw, published_at=str(day),
                         published_at_raw=json.dumps(raw), published_at_precision='day',
                         timestamp_provenance='cctv_news:broadcast_date', body_complete=False,
                         material_role='broadcast_segment', use_status='reference_only',
                         observation_key=hashlib.sha256(identity).hexdigest()))
    return rows


def _fetch(db, client, token, day):
    body = dict(api_name='cctv_news', token=token, params={'date':day.strftime('%Y%m%d')}, fields=','.join(FIELDS))
    reason = None
    try:
        response = client.post(API, json=body, follow_redirects=False, timeout=30)
        if not response.is_success:
            raise InvalidDay(f'HTTP {response.status_code}')
        rows = segments(response.json(), day, token)
    except (ValueError, httpx.RequestError) as exc:
        rows = None
        reason = str(exc) if isinstance(exc, InvalidDay) else type(exc).__name__
    batch = capture(db, SOURCE, rows, stage=STAGE, scope=str(day), error=reason)
    if rows is not None and replay(db, batch)['rows'] != rows:
        raise ValueError('broadcast batch readback mismatch')
    status = 'error' if reason else ('candidates' if rows else 'empty_unknown')
    return dict(day=str(day), status=status, retained=len(rows or []), batch=batch, reason=reason)


def _captured(db, since, end):
    if not db.exists():
        return {}
    with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        return dict(conn.execute("""SELECT scope,id FROM batches WHERE source=? AND stage=?
            AND scope BETWEEN ? AND ? AND outcome='captured' AND count>0 ORDER BY rowid""",
            (SOURCE, STAGE, str(since), str(end))))


def backfill(db, client, token, end, since):
    if not date(2017, 1, 1) <= since <= end:
        raise ValueError('cctv_news requires 2017-01-01 <= since <= end')
    if not token or not token.strip():
        raise ValueError('missing TUSHARE_TOKEN')
    prior = _captured(db, since, end)
    day = end
    while day >= since:
        if batch := prior.get(str(day)):
            stored = replay(db, batch)['rows']
            if not stored or not all(r.get('broadcast_date') == day.strftime('%Y%m%d') for r in stored):
                raise ValueError('cached broadcast date mismatch')
            from newsroom.organization import replay_batch
            replay_batch(db, batch)  # Acquisition and projection commit separately; recover interrupted projections.
            report = dict(day=str(day), status='reused', retained=len(stored), batch=batch)
        else:
            report = _fetch(db, client, token, day)
        yield report
        if report['status'] == 'error':
            return
        day -= timedelta(days=1)
