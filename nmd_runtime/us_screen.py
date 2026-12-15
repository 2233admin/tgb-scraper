"""One local, replace-on-refresh SQLite snapshot; queries never contact the provider."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
import json
from pathlib import Path
import sqlite3
from tempfile import NamedTemporaryFile

from .screen_rules import predicate
from .screen_sources import BASE, EXTRA, FIELDS, NQ, YF, normalize

PATH = Path('data/market/us-screen/latest.sqlite3')
HOST = 'api.nasdaq.com'
TARGET = '/api/screener/stocks?download=true'
MAX_BYTES = 12*1024*1024
VENUES = ('a','us','crypto','hk')
EQUITY_FIELDS = BASE + ('pe','relvol_raw')
VENUE_FIELDS = {'a':EQUITY_FIELDS,'hk':EQUITY_FIELDS,'us':EQUITY_FIELDS+('afterhours','last_post_pct'),
                'crypto':('price','volume','change_pct','relvol_raw')}
CONTEXT = ('regular_time','post_time','exchange','post_close','post_price')
COLUMNS = ('symbol','name',*BASE,*EXTRA,'last_post_pct',*CONTEXT)


def watch_path(venue):
    if venue not in VENUES:
        raise ValueError('unknown market')
    return Path('data/market/watchlists') / venue / 'latest.sqlite3'


def download():
    return get_current(HOST,TARGET,MAX_BYTES)


def get_current(host, target, limit=1024*1024):
    if host not in (HOST,'quote.cnbc.com','api.exchange.coinbase.com') or not target.startswith('/'):
        raise ValueError('unsupported quote provider')
    try:
        with closing(HTTPSConnection(host,timeout=20)) as conn:
            conn.request('GET',target,headers={'User-Agent':'news-and-market-data/0.1 (current stock screener)','Accept':'application/json','Accept-Encoding':'identity'})
            with conn.getresponse() as reply:
                if reply.status != 200:
                    raise ValueError(f'{host}: HTTP {reply.status}')
                expected = reply.length
                raw = reply.read(limit+1)
                if len(raw)>limit or expected is not None and len(raw)!=expected:
                    raise ValueError(f'{host}: incomplete or oversized snapshot')
                return raw
    except HTTPException as exc:
        raise ValueError(f'{host}: invalid HTTP response') from exc


def refresh(root, *, yahoo_file=None):
    source = NQ if yahoo_file is None else YF
    if yahoo_file is None:
        raw = download()
    else:
        with Path(yahoo_file).open('rb') as f:
            raw = f.read(MAX_BYTES+1)
    if len(raw)>MAX_BYTES:
        raise ValueError('snapshot exceeds 12 MiB')
    rows, receipt = normalize(source,json.loads(raw))
    receipt['acquisition'] = 'download' if source==NQ else 'local_import'
    return store(root,PATH,rows,receipt,raw)


def store(root,path,rows,receipt,raw):
    receipt.update(snapshot_id=sha256(raw).hexdigest(),observed_at=datetime.now(timezone.utc).isoformat(timespec='seconds'),path=path.as_posix())
    dest = root / path
    dest.parent.mkdir(parents=True,exist_ok=True)
    with NamedTemporaryFile(dir=dest.parent,suffix='.sqlite3',delete=False) as f:
        tmp = Path(f.name)
    try:
        with closing(sqlite3.connect(tmp)) as db, db:
            db.execute('CREATE TABLE receipt(meta TEXT NOT NULL, source_response BLOB NOT NULL)')
            db.execute('INSERT INTO receipt VALUES (?,?)',(json.dumps(receipt),raw))
            db.execute('CREATE TABLE stocks(symbol TEXT PRIMARY KEY, name TEXT NOT NULL, price REAL, change_pct REAL, mcap REAL, volume REAL, pe REAL, relvol_raw REAL, afterhours REAL, last_post_pct REAL, regular_time TEXT, post_time TEXT, exchange TEXT, post_close REAL, post_price REAL) WITHOUT ROWID')
            db.executemany('INSERT INTO stocks VALUES ('+','.join('?' for _ in COLUMNS)+')',
                           (tuple(row.get(k) for k in COLUMNS) for row in rows))
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return receipt


def screen(root, expression, limit=25, *, venue=None):
    if not 1<=limit<=30000:
        raise ValueError('--limit must be between 1 and 30000')
    path = root / (PATH if venue is None else watch_path(venue))
    if not path.is_file():
        action = 'refresh-us' if venue is None else f'refresh {venue}'
        raise ValueError(f'no stock snapshot: run market {action} first')
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('BEGIN')
        header = db.execute('SELECT meta FROM receipt').fetchone()
        if not header:
            raise ValueError('missing stock snapshot receipt')
        receipt = json.loads(header[0])
        if receipt.get('market') != venue:
            raise ValueError('wrong market snapshot')
        fields = FIELDS[receipt['source']] if venue is None else VENUE_FIELDS[venue]
        columns = ('symbol','name',*fields,*(CONTEXT if venue is not None else CONTEXT[:2]))
        sql,args = predicate(expression, fields)
        matched, = db.execute('SELECT count(*) FROM stocks WHERE '+sql,args).fetchone()
        rows = db.execute('SELECT '+','.join(columns)+' FROM stocks WHERE '+sql+' ORDER BY symbol LIMIT ?',[*args,limit])
        return dict(receipt,expression=expression,matched=matched,matches=[dict(row) for row in rows])
