"""One read-only provider sample; no credential lookup, persistence or fallback."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.client import HTTPException, HTTPSConnection
import json
from urllib.parse import urlencode

_LIMIT = 1024 * 1024
_FIELDS = ('date', 'title', 'content')
_BAD = 'Malformed provider sample'


def _request(host, method, path, headers, body=None):
    try:
        with closing(HTTPSConnection(host, timeout=8)) as conn:
            conn.request(method, path, body=body, headers=headers)
            with closing(conn.getresponse()) as response:
                status = response.status
                raw = response.read(_LIMIT + 1) if status == 200 else b''
    except (OSError, HTTPException, ValueError):
        raise ValueError('Provider connection failed') from None
    if status != 200:
        raise ValueError(f'Provider HTTP {status}')
    if len(raw) > _LIMIT:
        raise ValueError('Provider sample too large')
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        raise ValueError(_BAD) from None


def _news_count(p, date, key):
    if not isinstance(p, dict) or type(p.get('code')) is not int:
        raise ValueError(_BAD)
    if p['code'] != 0:
        raise ValueError(f"Provider error code {p['code']}")
    data = p.get('data')
    if not isinstance(data, dict) or data.get('has_more') or p.get('has_more'):
        raise ValueError(_BAD)
    fields, rows = data.get('fields'), data.get('items')
    if not (isinstance(fields, list) and len(fields) == 3 and all(f in fields for f in _FIELDS) and isinstance(rows, list)):
        raise ValueError(_BAD)
    for row in rows:
        if not isinstance(row, list) or len(row) != len(fields):
            raise ValueError(_BAD)
        values = dict(zip(fields, row))
        if values['date'] != date or not all(isinstance(v, str) and v.strip() and key not in v for v in (values['title'], values['content'])):
            raise ValueError(_BAD)
    return len(rows)


def _validate_key(key):
    if not isinstance(key, str) or not key or not key.isascii() or not key.isprintable() or key.strip() != key:
        raise ValueError('Invalid provider key')


def _sample_day():
    return datetime.now(timezone(timedelta(hours=8))).date() - timedelta(days=1)


def sample(provider: str, key: str) -> str:
    """Return a verified symbol/count or broadcast date/count; otherwise raise ValueError."""
    _validate_key(key)
    if provider == 'fmp':
        path = '/stable/search-symbol?' + urlencode(dict(query='AAPL', limit=1, apikey=key))
        rows = _request('financialmodelingprep.com', 'GET', path, {})
        if rows == []:
            raise ValueError('AAPL: no rows')
        if isinstance(rows, dict) and 'Error Message' in rows:
            raise ValueError('Provider rejected symbol search')
        if not (isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict) and rows[0].get('symbol') == 'AAPL'):
            raise ValueError(_BAD)
        return 'FMP AAPL: 1 row'
    if provider != 'tushare-pro':
        raise ValueError('Unsupported sample provider')
    day = _sample_day()
    date = day.strftime('%Y%m%d')
    fields = ','.join(_FIELDS)
    body = json.dumps(dict(api_name='cctv_news', token=key, params={'date': date}, fields=fields))
    payload = _request('api.tushare.pro', 'POST', '/', {'Content-Type': 'application/json'}, body)
    count = _news_count(payload, date, key)
    if not count:
        raise ValueError(f'{provider} {day}: no rows')
    return f'{provider} {day}: {count} rows'
