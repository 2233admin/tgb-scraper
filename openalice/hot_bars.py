"""OpenAlice Stdio JSON v1: read a single hot-crawler US daily candle snapshot."""
import json
import math
import os
import re
import sqlite3
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

import nmd_runtime.acquisition_cache as cache

SOURCE = 'hot:eastmoney-us-kline'
CONTRACT = 'opencli:eastmoney-kline:us:day:backward:v1'
EPOCH = date(1970, 1, 1)


def capture_contract(argv, symbol, selector):
    expected = ['eastmoney', 'kline', symbol, '--period', 'day', '--adjust', 'backward', '--limit', '500']
    if selector == 'data' and argv == expected and re.fullmatch('[A-Z]{1,8}', symbol):
        return {'contract': CONTRACT}
    return {}


def snapshot(db, symbol):
    with closing(cache._reader(db)) as conn:
        latest = conn.execute('SELECT id, outcome FROM batches WHERE source=? AND stage=? AND scope=? '
                              'ORDER BY rowid DESC LIMIT 1', (SOURCE, 'opencli_records', symbol)).fetchone()
        if not latest or latest['outcome'] == 'error':
            raise ValueError('no successful current cache receipt for symbol')
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='batch_contracts'").fetchone() or not conn.execute(
                'SELECT 1 FROM batch_contracts WHERE batch=? AND contract=?', (latest['id'], CONTRACT)).fetchone():
            raise ValueError('unverified daily/backward cache receipt')
    return cache.replay(db, latest['id'])['rows']


def candle(row):
    stamp = row.get('date')
    if not isinstance(stamp, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', stamp):
        raise ValueError('invalid session date')
    values = {k: row.get(k) for k in ('open', 'high', 'low', 'close', 'volume')}
    if not all(type(v) in (int, float) and math.isfinite(v) for v in values.values()):
        raise ValueError('missing or invalid native OHLCV')
    if not (0 < values['low'] <= min(values['open'], values['close']) and
            max(values['open'], values['close']) <= values['high'] and values['volume'] >= 0):
        raise ValueError('invalid OHLCV bounds')
    return dict(time=(date.fromisoformat(stamp) - EPOCH).days * 86_400_000, date=stamp, **values)


def handle(request, db):
    if not isinstance(request, dict) or type(request.get('protocol')) is not int or request['protocol'] != 1:
        raise ValueError('expected protocol 1')
    method = request.get('method')
    if method == 'getConfig':
        return {'ok': True, 'data': {'supported_resolutions': ['1D'], 'supports_search': False,
                                     'supports_quotes': False, 'supports_depth': False, 'supports_options': False}}
    if method != 'getBars':
        return {'ok': False, 'error': 'unsupported method', 'unsupported': True}
    p = request.get('params')
    if not isinstance(p, dict) or p.get('resolution') != '1D' or not isinstance(p.get('symbol'), str) or not re.fullmatch('[A-Z]{1,8}', p['symbol']):
        raise ValueError('expected a US ticker and resolution 1D')
    start, end, count = p.get('from'), p.get('to'), p.get('countBack', 500)
    if not (all(type(n) is int for n in (start, end, count)) and 0 <= start < end <= 253402300799 and count > 0):
        raise ValueError('invalid window in Unix seconds or countBack')
    bars = sorted((candle(row) for row in snapshot(db, p['symbol'])), key=lambda b: b['time'])
    if any(a['time'] == b['time'] for a, b in zip(bars, bars[1:])):
        raise ValueError('duplicate session in cache receipt')
    selected = [b for b in bars if start*1000 <= b['time'] < end*1000][-count:]
    return {'ok': True, 'data': {'bars': selected, 'noData': not selected}}


if __name__ == '__main__':
    try:
        response = handle(json.load(sys.stdin), Path(os.environ.get('TGB_HOT_CACHE_DB', cache.DEFAULT)))
    except (ValueError, sqlite3.Error, KeyError, OverflowError) as exc:
        response = {'ok': False, 'error': str(exc)}
    print(json.dumps(response, allow_nan=False))
