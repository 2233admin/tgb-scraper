"""Normalize two distinct current stock screener formats. No implicit enrichment."""
from datetime import datetime, timezone, timedelta
import math

BASE = ('price','change_pct','mcap','volume')
EXTRA = ('pe','relvol_raw','afterhours')
NQ, YF = 'nasdaq-stock-screener', 'yahoo-most-actives-import'
FIELDS = {NQ: BASE, YF: BASE+EXTRA}


def number(value, *, positive=False, nonnegative=False):
    if type(value) not in (str,int,float):
        return None
    try:
        v = float(str(value).strip().removeprefix('$').removesuffix('%').replace(',',''))
    except ValueError:
        return None
    if not math.isfinite(v) or positive and v<=0 or nonnegative and v<0:
        return None
    return v


def stamp(v):
    if type(v) is int and 0 < v < 4102444800:
        return datetime.fromtimestamp(v, timezone.utc)
    return None


def _yahoo(q):
    regular, post = stamp(q.get('regularMarketTime')), stamp(q.get('postMarketTime'))
    # Use the provider's exchange offset, not the host timezone or a UTC date rollover.
    offset = q.get('gmtOffSetMilliseconds')
    valid_post = (regular and post and type(offset) is int and offset in (-14400000,-18000000)
                  and post >= regular and (post+timedelta(milliseconds=offset)).date()==(regular+timedelta(milliseconds=offset)).date()
                  and q.get('marketState') in ('POST','POSTPOST','CLOSED'))
    vol = number(q.get('regularMarketVolume'),nonnegative=True)
    avg = number(q.get('averageDailyVolume3Month'),positive=True)
    return dict(symbol=q['symbol'], name=q.get('longName') or q.get('shortName') or q['symbol'],
                price=number(q.get('regularMarketPrice'),positive=True),change_pct=number(q.get('regularMarketChangePercent')),
                volume=vol,mcap=number(q.get('marketCap'),positive=True),pe=number(q.get('trailingPE')),
                relvol_raw=vol/avg if vol is not None and avg else None,
                afterhours=number(q.get('postMarketChangePercent')) if valid_post else None,
                regular_time=regular.isoformat() if regular else None,post_time=post.isoformat() if valid_post else None)


def normalize(source, payload):
    try:
        if source == NQ:
            data = payload['data']
            if payload['status']['rCode'] != 200 or not {'lastsale','marketCap','pctchange','volume'} <= data['headers'].keys():
                raise ValueError('invalid Nasdaq download headers or status')
            quotes = data['rows']
            rows = [dict(symbol=q['symbol'],name=q['name'],price=number(q['lastsale'],positive=True),
                         change_pct=number(q['pctchange']),mcap=number(q['marketCap'],positive=True),
                         volume=number(q['volume'],nonnegative=True)) for q in quotes]
            as_of, total = data.get('asOf') or data.get('asof'), data.get('totalrecords')
        elif source == YF:
            result, = payload['finance']['result']
            quotes, total = result['quotes'], result['total']
            if (payload['finance']['error'] is not None or result['canonicalName'] != 'MOST_ACTIVES' or result['start'] != 0 or
                result['count'] != len(quotes) or type(total) is not int or total < len(quotes)):
                raise ValueError('expected first page of Yahoo Most Actives')
            rows = [_yahoo(q) for q in quotes if (q.get('quoteType'),q.get('market'),q.get('currency'))==('EQUITY','us_market','USD')]
            as_of = None
        else:
            raise ValueError('unknown snapshot source')
        symbols = [r['symbol'] for r in rows]
        if (not rows or len(quotes)>30000 or any(not isinstance(s,str) or not s.strip() for s in symbols) or
            len(set(symbols)) != len(symbols) or not any(r['price'] is not None for r in rows)):
            raise ValueError('empty, duplicate or invalid stock universe')
        return rows, dict(source=source, source_as_of=as_of, source_rows=len(quotes), provider_total=total,
                          securities=len(rows), missing={f:sum(r[f] is None for r in rows) for f in FIELDS[source]},
                          unavailable=sorted(set(BASE+EXTRA+('relvol',))-set(FIELDS[source])))
    except (KeyError,TypeError,AttributeError) as exc:
        raise ValueError('malformed stock screener response') from exc
