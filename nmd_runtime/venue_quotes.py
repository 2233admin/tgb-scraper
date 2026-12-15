"""Current watchlist observations from CNBC, Nasdaq post sessions and Coinbase spot."""
from datetime import datetime
import json
import re
from urllib.parse import urlencode

from .screen_sources import number
from .us_screen import VENUE_FIELDS, get_current, store, watch_path

MARKETS = {
    'a': ('CNY', r'(?:60[0-9]{4}|68[0-9]{4}|00[0-9]{4}|30[0-9]{4})-CN', {'Shanghai Stock Exchange','Shenzhen Stock Exchange'}),
    'us': ('USD', r'[A-Z]{1,5}(?:\.[A-Z])?', {'NASDAQ','NYSE','NYSE American','NYSE MKT'}),
    'hk': ('HKD', r'[0-9]{1,5}-HK', {'Hong Kong Stock Exchange'}),
    'crypto': ('USD', r'[A-Z0-9]{2,12}-USD', {'Coinbase Exchange'}),
}


def scaled(value):
    text = str(value).strip()
    scale = {'K':1e3,'M':1e6,'B':1e9,'T':1e12}.get(text[-1:])
    n = number(text[:-1] if scale else text,positive=True)
    return n * (scale or 1) if n is not None else None


def equity(q,market):
    currency,pattern,exchanges = MARKETS[market]
    if (q.get('code') != 0 or q.get('type') != 'STOCK' or not re.fullmatch(pattern,q['symbol']) or
        q.get('exchange') not in exchanges or q.get('currencyCode') != currency):
        raise ValueError(f'quote identity does not match {market}: {q.get("symbol")}')
    when = datetime.fromisoformat(q['last_time'])
    if when.utcoffset() is None or when.utcoffset().total_seconds() not in ((-18000,-14400) if market=='us' else (28800,)):
        raise ValueError('expected local exchange time and offset')
    price = number(q.get('last'),positive=True)
    if price is None: raise ValueError('missing equity quote')
    vol, avg = number(q.get('volume'),nonnegative=True), scaled(q.get('tendayavgvol'))
    return dict(symbol=q['symbol'], name=q['name'],exchange=q['exchange'],regular_time=when.isoformat(), price=price,
                pe=number(q.get('pe')), mcap=scaled(q.get('mktcapView')), volume=vol, relvol_raw=vol/avg if vol is not None and avg else None,
                change_pct=0 if q.get('change_pct')=='UNCH' else number(q.get('change_pct')))


def post_session(payload, row):
    if payload['status']['rCode'] != 200: raise ValueError('Nasdaq returned invalid session status')
    data = payload.get('data') or {}
    table = data.get('infoTable') or {}
    if not table.get('rows'): return
    if table['headers']['consolidated'] != 'After-Hours Consolidated Last Trade':
        raise ValueError('not a Nasdaq after-hours observation')
    money = r'([\d,]+(?:\.\d+)?)'
    close = re.fullmatch(r'\s*Market Close:\s*\$'+money+r'\s*',data.get('previousInfo') or '')
    updates = data.get('lastUpdateInfo') or []
    stamp = re.fullmatch(r'Data last updated ([A-Za-z]{3} \d{1,2}, \d{4} \d{1,2}:\d{2} [AP]M) ET\.', updates[0] if updates else '')
    text = table['rows'][0].get('consolidated') or ''
    price = re.match(r'\$'+money+r'(?:\s|$)',text)
    if not (stamp and close and price): return
    dt = datetime.strptime(stamp[1],'%b %d, %Y %I:%M %p')
    p,c = number(price[1],positive=True),number(close[1],positive=True)
    if not (p and c): return
    pct = (p-c)/c*100
    printed = re.search(r'\(([+-]?[\d.]+)%\)',text)
    if printed and abs(float(printed[1])-pct)>.011:
        raise ValueError('Nasdaq post price disagrees with its close and percentage')
    regular = datetime.fromisoformat(row['regular_time']).replace(tzinfo=None)
    row.update(last_post_pct=pct,post_price=p,post_close=c,post_time=dt.isoformat()+' ET')
    if dt.date()==regular.date() and dt >= regular and abs(c-row['price']) <= max(.005,c*.00005):
        row['afterhours'] = pct


def spot(q,symbol):
    price,opening = number(q['last'],positive=True),number(q['open'],positive=True)
    vol, total = number(q['volume'],nonnegative=True),number(q['volume_30day'],positive=True)
    if price is None: raise ValueError('missing spot quote')
    return dict(symbol=symbol,name=symbol,exchange='Coinbase Exchange',price=price,volume=vol,
                change_pct=(price-opening)/opening*100 if opening else None,relvol_raw=vol/(total/30) if total and vol is not None else None)


PROVIDERS = {'us':'cnbc+nasdaq-post','a':'cnbc','hk':'cnbc','crypto':'coinbase-exchange'}


def refresh(root,market,symbols):
    path = watch_path(market)
    currency,pattern,_ = MARKETS[market]
    if not 1<=len(symbols)<=8 or len(set(symbols))!=len(symbols) or not all(re.fullmatch(pattern,s) for s in symbols):
        raise ValueError(f'expected 1–8 distinct {market} provider symbols')
    captures = {}
    def fetch(host,target):
        raw = get_current(host,target)
        captures['https://'+host+target] = raw.decode('utf8')
        return json.loads(raw)
    try:
        if market=='crypto':
            rows=[spot(fetch('api.exchange.coinbase.com',f'/products/{s}/stats'),s) for s in symbols]
        else:
            query=urlencode(dict(symbols='|'.join(symbols),requestMethod='itv',noform=1,partnerId=2,fund=1,exthrs=1,output='json'))
            payload=fetch('quote.cnbc.com','/quote-html-webservice/restQuote/symbolType/symbol?'+query)
            rows=[equity(q,market) for q in payload['FormattedQuoteResult']['FormattedQuote']]
            if sorted(r['symbol'] for r in rows)!=sorted(symbols): raise ValueError('incomplete or unexpected CNBC symbols')
            if market=='us':
                for r in rows:
                    payload=fetch('api.nasdaq.com',f'/api/quote/{r["symbol"]}/extended-trading?assetclass=stocks&markettype=post&limit=1')
                    post_session(payload,r)
    except (KeyError,TypeError,AttributeError,IndexError) as exc:
        raise ValueError(f'invalid {market} quote response') from exc
    fields=VENUE_FIELDS[market]
    receipt=dict(market=market,source=PROVIDERS[market],
                 scope='requested symbols', symbols=list(symbols), currency=currency, securities=len(rows),requests=len(captures),
                 missing={f:sum(r.get(f) is None for r in rows) for f in fields},
                 not_applicable={'a':['afterhours'],'hk':['afterhours'],'crypto':['pe','afterhours'],'us':[]}[market],
                 relvol_basis='rolling 24h base units / (30-day base units / 30)' if market=='crypto' else 'session shares / 10-day average daily shares',
                 pe_basis=None if market=='crypto' else 'TTM', acquisition='download')
    return store(root,path,rows,receipt,json.dumps(captures,sort_keys=True,ensure_ascii=False).encode())
