"""Exact-day public policy index metadata and reviewed 2018 US decisions."""
from html.parser import HTMLParser
import json
import re
from xml.etree.ElementTree import Element, SubElement

from .policy_docs import VOID

HOSTS = frozenset({'sousuo.www.gov.cn', 'www.federalreserve.gov', 'www.federalregister.gov'})
POLICY = re.compile(r'https?://www\.gov\.cn/zhengce/zhengceku/(?:[\d-]+/)+content_(\d+)\.html?')
FOMC = {'2018-' + md for md in '01-31 03-21 05-02 06-13 08-01 09-26 11-08 12-19'.split()}
ORDERS = {
    '2018-01-19': ('2018-00849', 'NYSE Arca', 'JPMorgan Long/Short ETF'),
    '2018-04-19': ('2018-08153', 'The Nasdaq Stock Market LLC', 'Horizons Russell 2000 Covered Call ETF'),
    '2018-08-14': ('2018-17392', 'Cboe BZX Exchange', 'Cboe Vest S&P 500® Buffer Protect Strategy ETF'),
    '2018-10-10': ('2018-21901', 'NYSE Arca', 'Amplify BlackSwan Growth & Treasury Core ETF'),
    '2018-12-11': ('2018-26735', 'Cboe BZX Exchange', 'FormulaFolios Sector Rotation ETF'),
}


def _text(obj, key):
    value = obj.get(key) if isinstance(obj, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise ValueError('missing or malformed ' + key)
    return value


def _policy(day, get):
    if not 2018 <= day.year <= 2026:
        raise ValueError('outside reviewed policy years')
    stamp = day.isoformat()
    url = ('https://sousuo.www.gov.cn/search-gov/data?t=zhengcelibrary&q=&timetype=timezd'
           f'&mintime={stamp}&maxtime={stamp}&sort=pubtime&sortType=1&n=50&p=1')
    data = json.loads(get(url))
    try:
        cats = data['searchVO']['catMap']
    except (KeyError, TypeError) as exc:
        raise ValueError('missing policy search categories') from exc
    if data.get('code') != 200 or not isinstance(cats, dict) or not cats or cats.keys() - {'gongwen', 'bumenfile', 'otherfile', 'gongbao'}:
        raise ValueError('unexpected policy search response')
    records = {}
    for category, bucket in cats.items():
        if _text(bucket, 'catName') != category:
            raise ValueError('wrong policy category')
        count, rows = bucket.get('totalCount'), bucket.get('listVO')
        if type(count) != int or count < 0 or not isinstance(rows, list) or len(rows) != min(count, 50):
            raise ValueError('inconsistent policy result count')
        seen = set()
        for hit in rows:
            if _text(hit, 'pubtimeStr') != stamp.replace('-', '.'):
                raise ValueError('policy index ignored date window')
            title = re.sub(r'<br */?>', ' ', _text(hit, 'title')).strip()
            link = _text(hit, 'url').replace('http:', 'https:', 1)
            if not title or not link.startswith('https://'):
                raise ValueError('invalid index hit')
            if category not in ('gongwen', 'bumenfile'):
                continue
            match = POLICY.fullmatch(link)
            if not match or match[1] in seen:
                raise ValueError('invalid or repeated policy document')
            seen.add(match[1])
            row = dict(date=stamp, key=match[1], title=title, url=link)
            if records.setdefault(match[1], row) != row:
                raise ValueError('conflicting policy identity')
    return dict(records=list(records.values()), url=url, complete=False,
                scope='按索引发布日期检索国务院文件及部门文件，仅各分类首页（最多50条），非政策全文。')


class _Content(HTMLParser):
    """Keep the content subtree for the reviewed field selectors, not the page chrome."""
    def __init__(self):
        super().__init__()
        self.root = Element('root')
        self.stack = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if self.stack and self.stack[-1].tag == 'p' and tag in ('ul', 'p', 'div'):
            self.stack.pop()  # HTML permits an omitted paragraph end before a block.
        if tag in VOID or not self.stack and attrs.get('id') != 'content':
            return
        self.stack.append(SubElement(self.stack[-1] if self.stack else self.root, tag, attrs))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        if self.stack:
            SubElement(self.stack[-1], '_text').text = data

    def field(self, path):
        nodes = self.root.findall(path)
        if len(nodes) != 1:
            raise ValueError('missing or ambiguous FOMC field: ' + path)
        return ''.join(nodes[0].itertext()).strip()


_RATE = r'([0-9]{1,3}(?:-(?:1/4|1/2|3/4))?)'
_DECISION = re.compile(r'\bthe Committee decided to (maintain|raise) the target range for the '
                       rf'federal funds rate (at|to) {_RATE} to {_RATE} percent\.')


def _rate(value):
    whole, _, part = value.partition('-')
    return int(whole) + {'': 0, '1/4': 0.25, '1/2': 0.5, '3/4': 0.75}[part]


def _fomc(day, get):
    stamp = day.isoformat()
    if stamp not in FOMC:
        raise ValueError('outside reviewed FOMC statement calendar')
    url = 'https://www.federalreserve.gov/newsevents/pressreleases/monetary' + stamp.replace('-', '') + 'a.htm'
    page = _Content()
    page.feed(get(url).decode('utf-8-sig'))
    page.close()
    title = page.field('.//h3[@class="title"]')
    months = 'January February March April May June July August September October November December'.split()
    expected = rf'{months[day.month-1]} 0?{day.day}, {day.year}'
    if (page.stack or len(page.root) != 1 or page.field('.//h2') != 'Press Release'
            or title != 'Federal Reserve issues FOMC statement'
            or not re.fullmatch(expected, page.field('.//p[@class="article__time"]'))):
        raise ValueError('not the dated regular statement')
    release = page.field('.//p[@class="releaseTime"]')
    clock = re.fullmatch(r'For release at 2:00 p\.m\. (EDT|EST)', release)
    paragraphs = page.root.findall('.//*[@id="article"]/div/p')
    body = '\n'.join(' '.join(''.join(p.itertext()).split()) for p in paragraphs).replace('‑', '-')
    matches = _DECISION.findall(body)
    if not clock or len(matches) != 1 or body.count('Committee decided to') != 1:
        raise ValueError('missing or ambiguous decision or release time')
    action, prep, low, high = matches[0]
    low, high = _rate(low), _rate(high)
    if low >= high or (action == 'maintain') != (prep == 'at'):
        raise ValueError('invalid policy decision')
    offset = '-04:00' if clock[1] == 'EDT' else '-05:00'
    record = dict(date=stamp, title=title, url=url, decision=action, target_low_pct=low,
                  target_high_pct=high, decision_time=stamp + 'T14:00:00' + offset)
    return dict(records=[record], url=url, complete=True, scope='仅所选日期经审核的2018年FOMC常规声明决议。')


def _etf(day, get):
    stamp = day.isoformat()
    if stamp not in ORDERS:
        raise ValueError('outside reviewed ETF order publication dates')
    number, venue, fund = ORDERS[stamp]
    url = f'https://www.federalregister.gov/api/v1/documents/{number}.json'
    doc = json.loads(get(url))
    title, link = _text(doc, 'title'), _text(doc, 'html_url')
    agencies = doc.get('agencies')
    if (doc.get('type') != 'Notice' or doc.get('document_number') != number or doc.get('publication_date') != stamp
            or not isinstance(agencies, list) or [_text(a, 'slug') for a in agencies] != ['securities-and-exchange-commission']
            or not re.fullmatch(rf'https://www\.federalregister\.gov/documents/{stamp.replace("-", "/")}/{number}/[a-z0-9-]+', link)
            or not title.startswith('Self-Regulatory Organizations; ' + venue) or '; Order Granting Approval of' not in title
            or 'to list and trade' not in title.lower() or fund not in title):
        raise ValueError('not the reviewed SEC listing-rule approval notice')
    record = dict(date=stamp, document_number=number, venue=venue, fund=fund, title=title, url=link,
                  event_kind='listing_rule_approval')
    return dict(records=[record], url=url, complete=True, scope='仅所选日期经审核的ETF上市规则批准令，日期为公报刊登日，非首个交易日。')


SOURCES = {
    'cn-gov-policy': ('中国政府网政策文件', '2018-12-29', _policy),
    'history_fomc_2018': ('2018年美联储常规决议', '2018-01-31', _fomc),
    'history_etf_orders': ('美国ETF上市规则批准令', '2018-01-19', _etf),
}
