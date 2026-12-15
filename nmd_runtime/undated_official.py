"""Undated official lookups: a policy title index and two reviewed 2018 collections."""
from datetime import date
from html import unescape
import json
import re
from urllib.parse import urlencode, urlsplit

from . import history_official as history

POLICY, FED, ETF = 'cn-gov-policy', 'history_fomc_2018', 'history_etf_orders'
HOSTS = history.HOSTS | {'www.gov.cn'}
PAGE_SIZE = 10
MODES = {
    POLICY: f'中国政府网政策文件库不限日期的标题检索；仅在国务院文件、部门文件的首页（各最多{PAGE_SIZE}条）匹配标题原词。日期为索引发布日期，不检索正文。',
    FED: '仅检索2018年已审核的8份FOMC常规声明，按标题、利率决议或目标区间匹配；不含纪要、其他年份或声明全文。',
    ETF: '仅检索2018年已审核的5份美国ETF上市规则批准令，按标题、基金、交易场所或公报文号匹配。日期为联邦公报刊登日，不是首个交易日。',
}
FED_INDEX = 'https://www.federalreserve.gov/monetarypolicy/fomchistorical2018.htm'
ETF_INDEX = 'https://www.federalregister.gov/api/v1/documents/' + ','.join(
    number for number, _, _ in history.ORDERS.values()) + '.json'
EMPTY = dict(code=1001, msg='抱歉，没有找到相关结果', data=[], searchVO=None, paramsVO=None)


def query(source, term, get):
    scope = MODES[source]
    term = (term or '').strip()
    if source == POLICY:
        url, rows = _policy(term, get)
    else:
        fed = source == FED
        url = FED_INDEX if fed else ETF_INDEX
        rows = []
        for stamp in sorted(history.FOMC if fed else history.ORDERS, reverse=True):
            record, = history.SOURCES[source][2](date.fromisoformat(stamp), get)['records']
            if fed:
                record['decision_zh'] = {'raise': '加息（上调）', 'maintain': '维持不变'}[record['decision']]
                record['target_range'] = f"{record['target_low_pct']:g}%–{record['target_high_pct']:g}%"
                fields = ('title', 'decision', 'decision_zh', 'target_range')
            else:
                fields = ('title', 'fund', 'venue', 'document_number')
            if any(term.casefold() in record[k].casefold() for k in fields):
                rows.append(record)
    return dict(rows=[dict(r, source=source) for r in rows], scope=scope, url=url)


def _policy(term, get):
    params = dict(t='zhengcelibrary', q=term, n=PAGE_SIZE, p=1, searchfield='title')
    url = 'https://sousuo.www.gov.cn/search-gov/data?' + urlencode(params)
    doc = json.loads(get(url))
    if doc == EMPTY:
        return url, []
    if not isinstance(doc, dict) or doc.get('code') != 200:
        raise ValueError('unexpected policy search response')
    echo = doc.get('paramsVO')
    expected = dict(params, q=term or None, timetype='timeqb', mintime=None, maxtime=None)
    if not isinstance(echo, dict) or not expected.items() <= echo.items():
        raise ValueError('policy search did not confirm the undated title query')
    search = doc.get('searchVO')
    cats = search.get('catMap') if isinstance(search, dict) else None
    if not isinstance(cats, dict) or not cats or cats.keys() - {'gongwen', 'bumenfile', 'otherfile', 'gongbao'}:
        raise ValueError('unexpected policy search categories')
    records = {}
    for category, bucket in cats.items():
        if history._text(bucket, 'catName') != category or bucket.get('currentNum') != PAGE_SIZE:
            raise ValueError('wrong policy category or page size')
        count, hits = bucket.get('totalCount'), bucket.get('listVO')
        if type(count) != int or count < 0 or not isinstance(hits, list) or len(hits) != min(count, PAGE_SIZE):
            raise ValueError('inconsistent policy result count')
        seen = set()
        for hit in hits:
            title = unescape(re.sub(r'</?em>', '', re.sub(r'<br\s*/?>', ' ', history._text(hit, 'title')))).strip()
            stamp = history._text(hit, 'pubtimeStr')
            if not re.fullmatch(r'[0-9]{4}\.[0-9]{2}\.[0-9]{2}', stamp) or not title:
                raise ValueError('invalid policy date or title')
            day = date.fromisoformat(stamp.replace('.', '-')).isoformat()
            link = history._text(hit, 'url').replace('http:', 'https:', 1)
            parts = urlsplit(link)
            if parts.scheme != 'https' or parts.netloc != 'www.gov.cn':
                raise ValueError('not an official policy index link')
            if category not in ('gongwen', 'bumenfile'):
                continue
            match = history.POLICY.fullmatch(link)
            if not match or match[1] in seen:
                raise ValueError('invalid or repeated policy document')
            key = match[1]
            seen.add(key)
            row = dict(key=key, title=title, date=day, url=link)
            if records.setdefault(key, row) != row:
                raise ValueError('conflicting policy document identity')
    return url, [r for r in records.values() if term.casefold() in r['title'].casefold()]
