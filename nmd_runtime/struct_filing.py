"""Latest Moutai periodic filing from CNInfo's public issuer index."""
from datetime import datetime, timedelta, timezone
import io
import json
import re
import unicodedata
from urllib.parse import urlencode

from .filing_docs import QUERY, STATIC, INDEX_LIMIT
from .pdf_reader import MAX_BYTES

ENDS = {'第一季度': '03-31', '半年度': '06-30', '第三季度': '09-30', '年度': '12-31'}


def _latest(index, today):
    candidates = []
    if index.get('hasMore'):
        raise ValueError('Incomplete CNInfo index')
    for item in index['announcements'] or []:
        if (item['secCode'], item['secName']) != ('600519', '贵州茅台'):
            continue
        title = item['announcementTitle']
        match = re.fullmatch(r'贵州茅台(\d{4})年(第一季度|第三季度|半年度|年度)报告(?:[（(](?:修订版|更新版|更正版)[）)])?', title)
        if not match:
            continue
        year, kind = match.groups()
        end = f'{year}-{ENDS[kind]}'
        published = datetime.fromtimestamp(item['announcementTime'] / 1000, timezone(timedelta(hours=8))).date()
        if end <= published.isoformat() and published <= today:
            candidates.append((end, published.isoformat(), item['adjunctUrl'], year, kind, title))
    return max(candidates, default=None)


def _front_pages(raw):
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError('install news-and-market-data[pdf] to read the original filing') from exc
    if len(raw) > MAX_BYTES or not raw.startswith(b'%PDF-'):
        raise ValueError('Invalid or oversized CNInfo PDF')
    reader = PdfReader(io.BytesIO(raw))
    return [unicodedata.normalize('NFKC', p.extract_text()) for p in reader.pages[:9]]


def _values(pages, year, kind):
    cover = ''.join(pages[0].split())
    if not all(s in cover for s in ('600519', '贵州茅台酒股份有限公司', f'{year}年{kind}报告')):
        raise ValueError('Filing cover does not match index')
    headers = {'第一季度': '项目本报告期上年同期', '半年度': '主要会计数据本报告期(1-6月)上年同期',
               '年度': f'主要会计数据{year}年{int(year)-1}年', '第三季度': '项目本报告期本报告期比上年同期'}
    for page in pages:
        table = re.search(r'单位:\s*元\s*币种:\s*人民币([^\d]{0,150}[\s\S]{0,130}?)\n营业收入[ \t]+([^\n]+)', page)
        if not table:
            continue
        header = ''.join(table[1].split()).replace('−', '-')
        cells = table[2].split()
        if not header.startswith(headers[kind]) or len(cells) != (4 if kind in ('年度', '第三季度') else 3):
            continue
        if kind == '第三季度' and '%)年初至报告期末年初至报告期末比上年同期' not in header:
            continue
        amounts = [cells[0], cells[2]] if kind == '第三季度' else [cells[0]]
        if all(re.fullmatch(r'(?:\d+|\d{1,3}(?:,\d{3})+)\.\d{2}', a) for a in amounts):
            return [a.replace(',', '') for a in amounts]
    raise ValueError('Unsupported 营业收入 table in latest filing')


def fetch_filing(fetch, today):
    form = dict(pageNum=1, pageSize=30, column='sse', tabName='fulltext', stock='600519,gssh0600519', plate='',
                category='category_ndbg_szsh;category_bndbg_szsh;category_yjdbg_szsh;category_sjdbg_szsh',
                seDate=f'{today-timedelta(days=365)}~{today}', isHLtitle='true')
    raw = fetch(QUERY, headers={'Content-Type': 'application/x-www-form-urlencoded'}, data=urlencode(form).encode())
    if len(raw) > INDEX_LIMIT:
        raise ValueError('Oversized CNInfo index')
    latest = _latest(json.loads(raw), today)
    if not latest:
        return []
    end, published, path, year, kind, title = latest
    if not re.fullmatch(rf'finalpage/{published}/[0-9]+\.pdf', path, re.I):
        raise ValueError('Invalid CNInfo original URL')
    url = STATIC + path
    amounts = _values(_front_pages(fetch(url)), year, kind)
    rows = []
    if kind in ('第一季度', '第三季度'):
        rows.append(('revenue_quarter', '07-01' if kind == '第三季度' else '01-01', amounts[0]))
    rows.append(('revenue_ytd', '01-01', amounts[-1]))
    return [dict(symbol='600519', date=end, field=field, value=value, unit='CNY', period_start=f'{year}-{start}',
                 published_date=published, source_url=url, filing_title=title, source_label='营业收入')
            for field, start, value in rows]
