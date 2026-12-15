"""Exact-day public market directory metadata and GLD quotes."""
import json
import re
from datetime import date, datetime
from functools import partial
from urllib.parse import urlencode

HOSTS = frozenset({'reportapi.eastmoney.com', 'datacenter-web.eastmoney.com', 'query1.finance.yahoo.com'})


def _one(items):
    if not isinstance(items, list) or len(items) != 1:
        raise ValueError('Expected exactly one upstream item')
    return items[0]


def _dated(value, day):
    if not isinstance(value, str) or datetime.fromisoformat(value).date() != day:
        raise ValueError('Upstream date does not match request')
    return day.isoformat()


_SIZE = 50
_MAX_PAGES = 40
_AMOUNTS = ('CLOSE_PRICE', 'CHANGE_RATE', 'BILLBOARD_BUY_AMT', 'BILLBOARD_SELL_AMT', 'BILLBOARD_NET_AMT')


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Missing Eastmoney record field')
    return value


def _report_row(row, day):
    identity = row.get('infoCode') or row.get('id')
    if type(identity) is int and identity > 0:
        identity = str(identity)
    return dict(date=_dated(row['publishDate'], day), source_id=_text(identity), title=_text(row['title']))


def _trade_row(row, day):
    code, trade_id = row['SECURITY_CODE'], row['TRADE_ID']
    if not re.fullmatch('[0-9]{6}', code) or type(trade_id) is not int or trade_id <= 0:
        raise ValueError('Invalid Eastmoney trade identity')
    record = dict(date=_dated(row['TRADE_DATE'], day), source_id=str(trade_id), security_code=code,
                  name=_text(row['SECURITY_NAME_ABBR']), reason=_text(row['EXPLANATION']))
    for key in _AMOUNTS:
        value = row.get(key)
        if value is not None:
            if type(value) not in (float, int) or not -float('inf') < value < float('inf'):
                raise ValueError(f'Invalid {key}')
            record[key.lower()] = value
    return record


def _directory(day, get, endpoint, params, trade=False):
    records, urls, seen = [], [], set()
    total = None
    for number in range(1, _MAX_PAGES + 1):
        params['pageNumber' if trade else 'pageNo'] = number
        urls.append(endpoint + '?' + urlencode(params))
        payload = json.loads(get(urls[-1]))
        try:
            if trade:
                if payload['success'] is not True:
                    raise ValueError('Eastmoney trade detail unavailable')
                page = payload['result']
                count, pages = page['count'], page['pages']
            else:
                page = payload
                count, pages = page['hits'], page['TotalPage']
                if type(page['pageNo']) is not int or page['pageNo'] != number:
                    raise ValueError('Unexpected report page number')
            if type(count) is not int or count < 0 or (total is not None and count != total):
                raise ValueError('Invalid or changing Eastmoney count')
            if type(pages) is not int or pages != (count + _SIZE - 1) // _SIZE:
                raise ValueError('Eastmoney page count mismatch')
            if pages > _MAX_PAGES:
                raise ValueError(f'Eastmoney directory exceeds {_MAX_PAGES}-page limit: {count} rows')
            total = count
            rows = page['data']
            if not isinstance(rows, list) or len(rows) != min(_SIZE, count - len(records)):
                raise ValueError('Incomplete Eastmoney page')
            for row in rows:
                if not isinstance(row, dict):
                    raise ValueError('Invalid Eastmoney row')
                record = (_trade_row if trade else _report_row)(row, day)
                if record['source_id'] in seen:
                    raise ValueError('Duplicate Eastmoney detail across directory')
                seen.add(record['source_id'])
                records.append(record)
        except (KeyError, TypeError) as exc:
            raise ValueError('Malformed Eastmoney directory response') from exc
        if len(records) == count:
            scope = '交易日龙虎榜明细' if trade else '发布日期研报目录元数据，不含正文'
            return dict(records=records, url=urls[0], page_urls=urls, scope=f'{scope}；上游共 {count} 条。', complete=True)
    raise ValueError('Eastmoney directory not exhausted')


def _report(endpoint, qtype, day, get):
    return _directory(day, get, f'https://reportapi.eastmoney.com/report/{endpoint}',
                      dict(beginTime=day, endTime=day, pageSize=_SIZE, qType=qtype))


def _longhu(day, get):
    columns = ('SECURITY_CODE', 'TRADE_DATE', 'TRADE_ID', 'SECURITY_NAME_ABBR', 'EXPLANATION', *_AMOUNTS)
    params = dict(reportName='RPT_DAILYBILLBOARD_DETAILSNEW', columns=','.join(columns), pageSize=_SIZE,
                  filter=f"(TRADE_DATE='{day}')", sortColumns='TRADE_ID', sortTypes='1')
    return _directory(day, get, 'https://datacenter-web.eastmoney.com/api/data/v1/get', params, trade=True)


def _gld(day, get):
    start = (day - date(1970, 1, 1)).days * 86400
    url = f'https://query1.finance.yahoo.com/v8/finance/chart/GLD?period1={start}&period2={start + 86400}&interval=1d'
    try:
        chart = json.loads(get(url))['chart']
        result = _one(chart['result'])
        meta = result['meta']
        if chart['error'] is not None or meta['symbol'] != 'GLD' or meta['dataGranularity'] != '1d' or meta['exchangeTimezoneName'] != 'America/New_York':
            raise ValueError('Unexpected GLD chart metadata')
        stamp = _one(result['timestamp'])
        # Regular-session NY bars are inside the same UTC day in both EST and EDT.
        if type(stamp) is not int or not start + 5 * 3600 <= stamp < start + 86400:
            raise ValueError('GLD timestamp outside requested trading day')
        quote = _one(result['indicators']['quote'])
        bar = {key: _one(quote[key]) for key in ('open', 'high', 'low', 'close', 'volume')}
        if any(type(bar[k]) not in (float, int) or not 0 < bar[k] < float('inf') for k in ('open', 'high', 'low', 'close')) or type(bar['volume']) is not int or bar['volume'] < 0:
            raise ValueError('Invalid GLD OHLCV')
        if not (bar['low'] <= min(bar['open'], bar['close']) <= max(bar['open'], bar['close']) <= bar['high']):
            raise ValueError('Inconsistent GLD OHLC range')
    except (KeyError, TypeError) as exc:
        raise ValueError('Malformed GLD chart') from exc
    return dict(records=[dict(date=day.isoformat(), symbol='GLD', **bar)], url=url,
                scope='仅 GLD 指定交易日的 Yahoo 日线 OHLCV。', complete=True)


SOURCES = {
    'eastmoney-industry': ('东方财富行业研报', '2024-06-10', partial(_report, 'list', 1)),
    'eastmoney-strategy': ('东方财富策略研报', '2024-06-10', partial(_report, 'jg', 2)),
    'eastmoney-longhu': ('东方财富龙虎榜', '2024-01-05', _longhu),
    'yahoo-gld': ('雅虎 GLD 黄金 ETF 日线', '2024-01-02', _gld),
}
