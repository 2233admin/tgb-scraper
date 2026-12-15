"""Synchronize published observations; exact local keys never imply current market data."""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from http.client import HTTPException
from importlib import import_module
import json
import math
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from . import record_store

SOURCES = ('csi300', 'cffex', 'cftc', 'filing')
DATASET = 'official-series'
RAW_DIR = Path('data/official-series/raw')
HOSTS = {'www.csindex.com.cn', 'www.cffex.com.cn', 'publicreporting.cftc.gov',
         'www.moutaichina.com', 'www.cninfo.com.cn', 'static.cninfo.com.cn'}


def _approved(url):
    parts = urlsplit(url)
    if parts.netloc not in HOSTS or not (parts.scheme == 'https' or
            (parts.scheme == 'http' and parts.netloc == 'www.cffex.com.cn')):
        raise ValueError('unexpected structured-data URL')


class _PublicRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _approved(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, headers=None, data=None):
    _approved(url)
    req = Request(url, data=data, headers={'User-Agent': 'news-and-market-data (public data reader)',
                                           'Accept-Encoding': 'identity', **(headers or {})})
    try:
        with build_opener(_PublicRedirect()).open(req, timeout=15) as response:
            body = response.read((16 << 20) + 1)
            size = response.headers.get('Content-Length')
            if not body or len(body) > 16 << 20 or (size and int(size) != len(body)):
                raise ValueError('incomplete or oversized response: ' + url)
            return body
    except HTTPException as exc:
        raise ValueError('invalid HTTP response: ' + url) from exc


def shanghai_today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def fetch_index(fetch, today):
    start = today - timedelta(days=20)
    url = ('https://www.csindex.com.cn/csindex-home/perf/index-perf?indexCode=000300'
           f'&startDate={start:%Y%m%d}&endDate={today:%Y%m%d}')
    result = json.loads(fetch(url))
    if result.get('code') != '200' or result.get('success') is not True or not result.get('data'):
        raise ValueError('CSI 300: no published data in requested window')
    by_day = {}
    for item in result['data']:
        day = datetime.strptime(item['tradeDate'], '%Y%m%d').date()
        if item['indexCode'] != '000300' or not start <= day <= today or day in by_day:
            raise ValueError('unexpected CSI 300 index, date or duplicate')
        by_day[day] = item
    day = max(by_day)
    item = by_day[day]
    rows = []
    for field in ('open', 'high', 'low', 'close'):
        value = item[field]
        if type(value) not in (float, int) or not math.isfinite(value) or value <= 0:
            raise ValueError('invalid CSI 300 ' + field)
        rows.append(dict(symbol='000300', date=day.isoformat(), field=field,
                         value=value, unit='points', source_url=url))
    return rows


def _raw_path(root, digest):
    if len(digest) != 64 or any(ch not in '0123456789abcdef' for ch in digest):
        raise ValueError('invalid source digest')
    path = root / RAW_DIR / digest
    if path.resolve() != path:
        raise ValueError('raw path must not cross links')
    return path


def sync(root, source):
    if source not in SOURCES:
        raise ValueError('unknown structured source')
    today = shanghai_today()
    raw = {}

    def fetch(url, headers=None, data=None):
        body = download(url, headers, data)
        digest = sha256(body).hexdigest()
        path = _raw_path(root, digest)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or sha256(path.read_bytes()).hexdigest() != digest:
            with NamedTemporaryFile(dir=path.parent, delete=False) as f:
                tmp = Path(f.name)
                f.write(body)
            try:
                tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)
        raw[url] = dict(sha256=digest, raw_path=path.relative_to(root).as_posix())
        return body

    collect = fetch_index if source == 'csi300' else getattr(
        import_module('.struct_' + source, __package__), 'fetch_' + source)
    rows = collect(fetch, today)
    if not rows:
        raise ValueError(f'{source}: no published observations returned')
    days = {r['date'] for r in rows}
    if len(days) != 1:
        raise ValueError('expected exactly one observation date per update')
    day, = days
    stamp = datetime.now(timezone.utc).isoformat(timespec='seconds')
    def records():
        for r in rows:
            yield (r['symbol'] + ':' + r['field'], day, r['field'],
                   dict(r, **raw[r['source_url']], fetched_at=stamp, source=source))
    record_store.replace(root, DATASET, source + ':' + day, source, records())
    return dict(source=source, date=day, fetched_at=stamp, observations=len(rows),
                symbols=sorted({r['symbol'] for r in rows}), fields=sorted({r['field'] for r in rows}), raw=raw)


def get(root, source, symbol, day, field):
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError('expected YYYY-MM-DD')
    if not record_store.index_path(root, DATASET).is_file():
        raise ValueError('no structured data; run structured sync first')
    result = record_store.query(root, DATASET, selector=source + ':' + day, since=day, until=day,
                                key=symbol + ':' + field, label=field, limit=1)['records']
    if not result:
        raise ValueError('no exact observation for requested symbol/date/field')
    row = result[0]['data']
    if (row['source'], row['symbol'], row['date'], row['field']) != (source, symbol, day, field):
        raise ValueError('structured observation key mismatch')
    path = _raw_path(root, row['sha256'])
    if path.relative_to(root).as_posix() != row['raw_path'] or sha256(path.read_bytes()).hexdigest()!=row['sha256']:
        raise ValueError('structured observation source hash mismatch')
    return row


def arguments(groups):
    group = groups.add_parser('structured', help='同步官方结构化数据、离线精确读取字段').add_subparsers(dest='action', required=True)
    for op in ('sync', 'get'):
        sub = group.add_parser(op, help='联网同步来源已发布数据' if op=='sync' else '按代码、日期、字段离线查询')
        sub.add_argument('source', choices=SOURCES)
        if op == 'get':
            for key in ('symbol','date','field'):
                sub.add_argument(key)
