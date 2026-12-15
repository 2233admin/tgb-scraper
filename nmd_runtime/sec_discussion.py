"""Bounded, extractive SEC discussion lookup. Transport/redirect policy belongs to get."""
import json
import re
from datetime import date, timedelta
from html.parser import HTMLParser

ARCHIVE = 'https://www.sec.gov/Archives/edgar/data/'
NAME = r'[A-Za-z0-9_-][A-Za-z0-9_.-]*\.html?'
ACCESSION = r'[0-9]{10}-[0-9]{2}-[0-9]{6}'
TOPIC = re.compile(r'\b(?:cash flows?|cash (?:provided by|used in|from) (?:operating|investing|financing)|capital expenditures?|capex|capital spending)\b', re.I)
CAUSE = re.compile(r'\b(?:due to|driven by|as a result of|because|attributable to|reflect(?:ed|ing)|resulted from)\b', re.I)
FUTURE = re.compile(r'\b(?:guidance|outlook|forecast\w*|expect\w*|projected|anticipat\w*|will|may|could|would|plan(?:s|ned)?|target\w*)\b', re.I)


class Paragraphs(HTMLParser):
    blocks = {'p', 'div', 'li', 'tr', 'td', 'br', 'h1', 'h2', 'h3', 'h4'}
    ignored = {'script', 'style', 'ix:hidden', 'ix:header', 'head'}

    def __init__(self):
        super().__init__()
        self.parts = []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.ignored:
            self.depth += 1
        if tag in self.blocks and not self.depth:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in self.ignored:
            self.depth = max(0, self.depth - 1)
        elif tag in self.blocks and not self.depth:
            self.parts.append('\n')

    def handle_data(self, data):
        if not self.depth:
            self.parts.append(re.sub(r'\s+', ' ', data))


def _period(start, end):
    after = end + timedelta(days=1)
    months = (after.year - start.year) * 12 + after.month - start.month
    unit = {3: 'quarter|three months|3 months', 6: 'six months|6 months',
            9: 'nine months|9 months', 12: '(?:fiscal )?year|twelve months|12 months'}.get(months)
    terms = [unit] if unit and start.day == after.day else []
    days = (after - start).days
    if days in (91, 98, 182, 273, 364, 371):
        terms.append(f'{days // 7} weeks')
        if days in (91, 98):
            terms.append('quarter')
    if not terms:
        return None
    stamp = f'{end:%B} {end.day}, {end.year}'
    return re.compile(r'\b(?:' + '|'.join(terms) + r') ended (?:' + stamp + '|' + end.isoformat() + r')\b', re.I)


def _quotes(html, period, url, source):
    parser = Paragraphs()
    parser.feed(html)
    quotes = []
    for line in ''.join(parser.parts).splitlines():
        for text in re.split(r'(?<=[.!?])\s+', ' '.join(line.split())):
            if len(text) > 400 or not period.search(text) or not TOPIC.search(text) or not CAUSE.search(text):
                continue
            rest = period.sub('', text, count=1)
            if FUTURE.search(text) or re.search(r'\b(?:months?|quarter|years?|weeks?|trailing|year.to.date|20\d\d|three and|six and|nine and)\b', rest, re.I):
                continue
            quote = {'text': text, 'url': url, 'source': source}
            if quote not in quotes:
                quotes.append(quote)
            if len(quotes) == 3:
                return quotes
    return quotes


def _release(bundle, folder, period):
    # EDGAR's complete submission identifies the exhibit by type, not link text.
    for doc in re.findall(r'<DOCUMENT>(.*?)</DOCUMENT>', bundle, re.I | re.S):
        if not re.search(r'(?im)^<TYPE>EX-99\.1\s*$', doc):
            continue
        name = re.search(r'(?im)^<FILENAME>(' + NAME + r')\s*$', doc)
        body = re.search(r'<TEXT>(.*?)</TEXT>', doc, re.I | re.S)
        if not name or not body:
            continue
        text = re.sub('<[^>]+>', ' ', body[1][:50000])
        if re.search(r'\b(?:transcript|prepared remarks|operator:)\b', text, re.I):
            continue
        if not re.search(r'(?:reports?|announces?|reported|announced).{0,140}?(?:financial results|earnings|quarter.{0,30}results)', ' '.join(text.split()), re.I):
            continue
        return _quotes(body[1], period, folder + name[1], '8-K Exhibit 99.1 earnings release')
    return []


def explain(cik: str, start: str, end: str, filing_url: str, get) -> dict:
    """Return only explicit period-and-driver passages; unknown includes access failures."""
    unknown = {'quotes': [], 'status': 'unknown'}
    if not re.fullmatch(r'[0-9]{1,10}', cik):
        return unknown
    root = ARCHIVE + str(int(cik)) + '/'
    if not re.fullmatch(re.escape(root) + r'[0-9]{18}/' + NAME, filing_url):
        return unknown
    try:
        last = date.fromisoformat(end)
        period = _period(date.fromisoformat(start), last)
        if period is None:
            return unknown
        recent = json.loads(get(f'https://data.sec.gov/submissions/CIK{int(cik):010d}.json'))['filings']['recent']
        candidates = []
        form = None
        for i, kind in enumerate(recent['form']):
            acc = recent['accessionNumber'][i]
            if not re.fullmatch(ACCESSION, acc):
                continue
            folder = root + acc.replace('-', '') + '/'
            if kind in ('10-Q', '10-K') and recent['reportDate'][i] == end and folder + recent['primaryDocument'][i] == filing_url:
                form = kind
            if kind == '8-K' and '2.02' in re.split(r'[,;\s]+', recent['items'][i]):
                lag = (date.fromisoformat(recent['filingDate'][i]) - last).days
                if 0 <= lag <= 95:
                    candidates.append((lag, folder, acc))
        if not form:
            return unknown
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, IndexError, OverflowError):
        return unknown
    failed = False
    for url, folder in [(filing_url, None)] + [(f + a + '.txt', f) for _, f, a in sorted(candidates)[:3]]:
        try:
            html = get(url).decode('utf-8-sig')
            quotes = _release(html, folder, period) if folder else _quotes(html, period, url, form)
        except (OSError, RuntimeError, ValueError, KeyError):
            failed = True
            continue
        if quotes:
            return {'quotes': quotes, 'status': 'ok'}
    return unknown if failed else {'quotes': [], 'status': 'limited'}
