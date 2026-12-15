"""CFFEX CSI 300 daily bulletin and confirmed contract expiries."""

from collections import defaultdict
from datetime import date, timedelta
from hashlib import sha256
from math import isfinite
import re
from urllib.error import HTTPError
from xml.etree import ElementTree as ET


_HOST = 'http://www.cffex.com.cn'
_WINDOW = 16  # Calendar days, including exchange holidays and pre-publication today.
# With a bytes-only fetcher, recognize only the exact /error_page/error_404.html
# body. A redesigned error page must stop discovery, not silently return stale data.
_NOT_FOUND = '7f3f0a9c9177e8f4b6cc3b0453f50d20febff1bc9e1097e916c38e8e9ca6eb4b'
_SYMBOL = re.compile(r'(?:IF[0-9]{4}|IO[0-9]{4}-[CP]-[0-9]+(?:\.[0-9]+)?)')
_FIELDS = {'openprice': 'open', 'highestprice': 'high', 'lowestprice': 'low',
           'closeprice': 'close', 'settlementprice': 'settlement',
           'volume': 'volume', 'openinterest': 'open_interest'}


def fetch_cffex(fetch, today: date) -> list[dict]:
    """Return the latest published IF/IO session; never backtrack past unknown data.

    Blank no-trade prices have no rows. Expiry needs a dated exchange record:
    the third-Friday rule alone cannot establish a holiday-adjusted trading day.
    """
    for offset in range(_WINDOW):
        session = today - timedelta(days=offset)
        url = f'{_HOST}/sj/hqsj/rtj/{session:%Y%m/%d}/index.xml'
        report = _xml(fetch, url, 'dailydatas')
        if report is not None:
            break
    else:
        raise ValueError(f'CFFEX: no published daily report from {session} through {today}')

    rows, symbols, expiries = _daily(report, session, url)
    master_url = f'{_HOST}/sj/jycs/{session:%Y%m/%d}/index.xml'
    master = _xml(fetch, master_url, 'tradeproperty')
    if master is not None:
        for symbol, item in _instruments(master, session, master_url, master=True):
            if symbol not in symbols:
                continue
            if item.findtext('INSTRUMENT_MONTH') != symbol[2:6]:
                raise ValueError(f'{master_url}: {symbol} INSTRUMENT_MONTH mismatch')
            _record_expiry(expiries, symbol, item.findtext('END_TRADING_DAY'), session, master_url)

    # Calendar titles sometimes cover an entire option series (both sides, all strikes).
    missing = defaultdict(list)
    for symbol in sorted(symbols - expiries.keys()):
        missing[symbol[2:6]].append(symbol)
    for yymm, contracts in missing.items():
        month = _contract_month(yymm, session)
        calendar_url = f'{_HOST}/sj/jyrl/{month:%Y%m}/index_6782.xml'
        calendar = _xml(fetch, calendar_url, 'docs')
        if calendar is None:
            continue
        titles = {f'IF{yymm}最后交易日': 'IF', f'IO{yymm}月份合约最后交易日': 'IO'}
        for event in calendar.findall('doc'):
            product = titles.get(event.findtext('title', '').strip())
            if product:
                for symbol in contracts:
                    if symbol.startswith(product):
                        _record_expiry(expiries, symbol, event.findtext('pubdate'), session, calendar_url)

    for symbol, (end, source) in expiries.items():
        rows.append(dict(symbol=symbol, date=session.isoformat(), field='expiry',
                         value=end, unit='date', source_url=source))
    return rows


def _xml(fetch, url, root_tag):
    try:
        raw = fetch(url)
    except HTTPError as exc:
        if exc.code == 404:
            return None
        raise ValueError(f'{url}: HTTP {exc.code} {exc.reason}') from exc
    except OSError as exc:
        raise ValueError(f'{url}: fetch failed: {exc}') from exc
    if len(raw) == 2132 and sha256(raw).hexdigest() == _NOT_FOUND:
        return None
    try:
        root = ET.fromstring(raw)
    except (ET.ParseError, ValueError, LookupError) as exc:
        raise ValueError(f'{url}: expected <{root_tag}> XML: {exc}') from exc
    if root.tag != root_tag:
        raise ValueError(f'{url}: expected <{root_tag}>, got <{root.tag}>')
    return root


def _contract_month(yymm, session):
    # Currently listed CSI 300 contracts mature within the next year. This also
    # bounds monthly calendar requests and avoids guessing the century of YYMM.
    year = session.year + (int(yymm[:2]) - session.year % 100) % 100
    month = date(year, int(yymm[2:]), 1)
    if not 0 <= (year - session.year) * 12 + month.month - session.month <= 12:
        raise ValueError(f'contract month {yymm} outside listing window at {session}')
    return month


def _instruments(root, session, url, *, master=False):
    tag, day, code, product_id = (('INDEX', 'TRADING_DAY', 'INSTRUMENT_ID', 'PRODUCT_ID') if master
                                  else ('dailydata', 'tradingday', 'instrumentid', 'productid'))
    stamp = session.strftime('%Y%m%d')
    seen = set()
    for item in root:
        if item.tag != tag or item.findtext(day) != stamp:
            raise ValueError(f'{url}: expected <{tag}> for {stamp}, got <{item.tag}> for {item.findtext(day)!r}')
        symbol = item.findtext(code, '').strip()
        product = item.findtext(product_id, '').strip()
        if product not in ('IF', 'IO') and not symbol.startswith(('IF', 'IO')):
            continue
        if not _SYMBOL.fullmatch(symbol) or symbol[:2] != product or symbol in seen:
            raise ValueError(f'{url}: invalid or duplicate {product} contract {symbol!r}')
        try:
            _contract_month(symbol[2:6], session)
        except ValueError as exc:
            raise ValueError(f'{url}: invalid {symbol}: {exc}') from exc
        seen.add(symbol)
        yield symbol, item


def _daily(root, session, url):
    rows, symbols, expiries = [], set(), {}
    for symbol, item in _instruments(root, session, url):
        symbols.add(symbol)
        for tag, field in _FIELDS.items():
            text = item.findtext(tag)
            if text is not None:
                text = text.strip()
            if text == '' and field in ('open', 'high', 'low') and item.findtext('volume') == '0':
                continue
            count = field in ('volume', 'open_interest')
            if not re.fullmatch(r'[0-9]+' if count else r'[0-9]+(?:\.[0-9]+)?', text or ''):
                raise ValueError(f'{url}: {symbol} invalid {tag}: {text!r}')
            value = int(text) if count else float(text)
            if not count and not isfinite(value):
                raise ValueError(f'{url}: {symbol} non-finite {tag}')
            rows.append(dict(symbol=symbol, date=session.isoformat(), field=field, value=value,
                             unit='contracts' if count else 'points', source_url=url))
        _record_expiry(expiries, symbol, item.findtext('expiredate'), session, url)
    if {s[:2] for s in symbols} != {'IF', 'IO'}:
        raise ValueError(f'{url}: missing IF or IO contracts in daily report')
    return rows, symbols, expiries


def _record_expiry(expiries, symbol, text, session, url):
    if not text or not text.strip():
        return
    try:
        text = text.strip()
        if not re.fullmatch(r'[0-9]{8}|[0-9]{4}-[0-9]{2}-[0-9]{2}', text):
            raise ValueError('expected YYYYMMDD or YYYY-MM-DD')
        end = date.fromisoformat(text)
        if end < session or end.replace(day=1) != _contract_month(symbol[2:6], session):
            raise ValueError('date outside contract month or before session')
    except ValueError as exc:
        raise ValueError(f'{url}: {symbol} invalid expiry {text!r}: {exc}') from exc
    previous = expiries.setdefault(symbol, (end.isoformat(), url))
    if previous[0] != end.isoformat():
        raise ValueError(f'{url}: conflicting expiry for {symbol}: {end} vs {previous}')
