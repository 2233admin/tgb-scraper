"""Public exchange directory snapshots, scoped to the listing market."""
from collections import defaultdict
from csv import DictReader
from io import BytesIO, StringIO
import re
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.parse import urlsplit

BASE = 'https://www.nasdaqtrader.com/dynamic/SymDir/'
JPX = 'https://www.jpx.co.jp/'
JP_PATH = 'markets/statistics-equities/misc/tvdivq0000001vg2-att/'
SOURCES = {
    'US': (BASE+'nasdaqlisted.txt', BASE+'otherlisted.txt'),
    'JP': (JPX+JP_PATH+'data_j.xlsx', JPX+'english/'+JP_PATH+'data_e.xlsx'),
    'KR': ('https://kind.krx.co.kr/corpgeneral/corpList.do?method=download',),
}
LIMIT = 8 << 20


class SameHostRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old,new=urlsplit(req.full_url),urlsplit(newurl)
        if new.scheme!='https' or new.netloc!=old.netloc:
            raise ValueError('unexpected source redirect')
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def get(url):
    with build_opener(SameHostRedirect()).open(Request(url, headers={'User-Agent':'news-and-market-data/0.1 public financial data reader', 'Accept-Encoding':'identity'}), timeout=25) as r:
        if urlsplit(r.url).netloc != urlsplit(url).netloc or urlsplit(r.url).scheme != 'https':
            raise ValueError('unexpected source redirect')
        data = r.read(LIMIT+1)
        if not data or len(data)>LIMIT:
            raise ValueError('empty or oversized public source')
        size = r.headers.get('Content-Length')
        if size and int(size)!=len(data):
            raise ValueError('incomplete public source')
        return data


def _us(raws):
    names, exchanges = defaultdict(set), {}
    dates = []
    for pos, raw in enumerate(raws):
        lines = raw.decode('utf-8-sig').splitlines()
        if len(lines)<3 or not lines[-1].startswith('File Creation Time:'):
            raise ValueError('incomplete Nasdaq directory')
        dates.append(lines[-1].split('|',1)[0])
        for row in DictReader(StringIO('\n'.join(lines[:-1])),delimiter='|'):
            code = row['Symbol' if pos==0 else 'ACT Symbol']
            label = row['Security Name'].strip()
            if row['Test Issue']!='N' or row['ETF']!='N':
                continue
            # One equity share class is a security; funds, warrants, units and rights are not.
            match = re.fullmatch(r'(.+?)(?:\s+-\s+|\s+)(?:(?:Class|Series)\s+\S+\s+)?(?:Common Stock|Ordinary Shares?|Common Shares?|Capital Stock)(?:\s+.*)?',label,re.I)
            if not match or not re.fullmatch(r'[A-Z0-9.\-]{1,15}',code):
                continue
            legal=match[1].strip(' ,')
            names[legal].add(code)
            short=re.sub(r'[,\s]+(?:incorporated|inc\.?|corporation|corp\.?|limited|ltd\.?|plc|co\.?)(?:\.)?$', '', legal, flags=re.I).strip(' ,')
            if short and short!=legal:
                names[short].add(code)
            exchanges[code]='NASDAQ' if pos==0 else {'N':'NYSE','A':'NYSE American','P':'NYSE Arca','Z':'Cboe BZX','V':'IEX'}.get(row['Exchange'],row['Exchange'])
    return names, exchanges, dates


def _jp(raws):
    from openpyxl import load_workbook
    if len(raws)!=2:
        raise ValueError('two JPX language snapshots required')
    names, exchanges, dates = defaultdict(set), {}, []
    for pos, raw in enumerate(raws):
        book=load_workbook(BytesIO(raw),read_only=True,data_only=True)
        try:
            rows=book.active.values
            header=next(rows)
            expected=('日付','コード','銘柄名','市場・商品区分') if pos==0 else ('Effective Date','Local Code','Name (English)','Section/Products')
            if tuple(header[:4])!=expected:
                raise ValueError('unexpected JPX columns')
            days=set()
            for when, code, label, section, *_ in rows:
                if not isinstance(section,str) or ('内国株式' not in section if pos==0 else 'Domestic' not in section):
                    continue
                code=str(code); days.add(str(when))
                # Five-character JPX codes here are preferred/bond-type share classes,
                # not the four-character common equity listing.
                if re.fullmatch(r'[0-9A-Z]{5}',code):
                    continue
                if not re.fullmatch(r'[0-9A-Z]{4}',code) or not isinstance(label,str) or not label.strip():
                    raise ValueError('invalid JPX equity row')
                names[label.strip()].add(code)
                exchanges[code]='TSE'
            if len(days)!=1:
                raise ValueError('mixed or missing JPX effective dates')
            dates.extend(days)
        finally:
            book.close()
    if len(set(dates))!=1:
        raise ValueError('JPX language snapshot dates differ')
    return names, exchanges, dates


def _kr(raws):
    from bs4 import BeautifulSoup
    soup=BeautifulSoup(raws[0].decode('cp949'),'html.parser')
    table=soup.find('table')
    if table is None:
        raise ValueError('KIND issuer table missing')
    names, exchanges=defaultdict(set), {}
    rows=table.find_all('tr')
    headers=[v.get_text(strip=True) for v in rows[0].find_all('th')]
    if headers[:3]!=['회사명','시장구분','종목코드']:
        raise ValueError('unexpected KIND issuer columns')
    for row in rows[1:]:
        cells=[v.get_text(strip=True) for v in row.find_all('td')]
        if not cells: continue
        name, exchange, code=cells[:3]
        if not name or not re.fullmatch(r'[0-9A-Z]{6}',code):
            raise ValueError('invalid KIND stock row')
        names[name].add(code)
        exchanges[code]={'코스피':'KOSPI','유가':'KOSPI','코스닥':'KOSDAQ','코넥스':'KONEX'}.get(exchange,exchange)
    return names,exchanges,[]


def parse(market, raw_sources):
    urls=SOURCES[market]
    if set(raw_sources)!=set(urls):
        raise ValueError('incomplete exchange snapshot')
    names, exchanges, dates={'US':_us,'JP':_jp,'KR':_kr}[market]([raw_sources[u] for u in urls])
    if not names or not exchanges:
        raise ValueError('empty exchange issuer directory')
    return dict(names), dict(urls=list(urls), effective_dates=dates, exchanges=exchanges)


def refresh_data(market, fetch=None):
    raw={url:(fetch or get)(url) for url in SOURCES[market]}
    names, meta=parse(market,raw)
    return names,meta,raw
