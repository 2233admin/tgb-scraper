"""Read the first current Eastmoney report; never derive a PDF URL from an ID."""
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
import json
import re
from unicodedata import normalize


INDEX = 'https://reportapi.eastmoney.com/report/'
DETAIL = 'https://data.eastmoney.com/report/'
PDF_LINK = re.compile(r'https://pdf\.dfcfw\.com/pdf/[A-Za-z0-9_-]+\.pdf(?:\?[0-9]+\.pdf)?')
CST = timezone(timedelta(hours=8))


def _today() -> date:
    return datetime.now(CST).date()


def _compact(s):
    return ''.join(normalize('NFKC', s).casefold().split()) if isinstance(s, str) else ''


class _ReportPage(HTMLParser):
    """Only the matching heading and the provider's labelled original links matter."""
    def __init__(self):
        super().__init__()
        self.headings = []
        self.links = set()
        self.heading = None
        self.href = None
        self.label = []

    def handle_starttag(self, tag, attrs):
        if tag == 'h1':
            self.heading = []
        elif tag == 'a':
            attrs = dict(attrs)
            classes = (attrs.get('class') or '').split()
            self.href = attrs.get('href') if 'pdf-link' in classes else None
            self.label = []

    def handle_data(self, data):
        if self.heading is not None:
            self.heading.append(data)
        if self.href is not None:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == 'h1' and self.heading is not None:
            self.headings.append(_compact(''.join(self.heading)))
            self.heading = None
        elif tag == 'a' and self.href is not None:
            if _compact(''.join(self.label)) == '查看pdf原文':
                self.links.add(self.href)
            self.href = None


def _detail_url(kind, row):
    # Eastmoney's /newstatic/js/report/industry.js supplies these two detail routes.
    if kind == 'industry':
        code = row.get('infoCode')
        if isinstance(code, str) and re.fullmatch(r'AP[0-9]+', code):
            return DETAIL + 'zw_industry.jshtml?infocode=' + code
    else:
        token = row.get('encodeUrl')
        if isinstance(token, str) and re.fullmatch(r'[A-Za-z0-9+/]{1,256}={0,2}', token):
            return DETAIL + 'zw_strategy.jshtml?encodeUrl=' + token
    return None


def _cover_title(kind, title, cover):
    if _compact(title) in cover:
        return True
    # Covers can set the series, headline and subtitle in separate text boxes.
    parts = re.split(r'[:：]', title, maxsplit=1)
    if kind == 'industry' and '《' in parts[0]:
        sector, book = parts[0].split('《', 1)
        parts[:1] = [part for part in (sector, '《' + book) if part]
    return len(parts) > 1 and all(_compact(p) and _compact(p) in cover for p in parts)


def _publisher_match(row, cover, last_page):
    names = {_compact(row.get(k)) for k in ('orgName', 'orgSName')} - {''}
    if not names:
        return 'not_supplied'
    if any(name in cover for name in names):
        return 'cover'
    # A logo may have no extractable text: require the named cover byline AND imprint.
    researchers = row.get('researcher')
    authors = re.split('[,，、]', researchers) if isinstance(researchers, str) else []
    imprint = _compact(last_page)
    if (authors and all(_compact(a) and _compact(a) in cover for a in authors)
            and any(name in imprint for name in names)):
        return 'cover_byline_and_imprint'
    return None


def collect(kind, fetch, pdf):
    """At most three GETs: first row of the current window, its detail, its original."""
    if kind not in ('industry', 'strategy'):
        raise ValueError('choose industry or strategy')
    endpoint, qtype = ('list', 1) if kind == 'industry' else ('jg', 2)
    today = _today()
    start = today - timedelta(days=7)
    listing = f'{INDEX}{endpoint}?beginTime={start}&endTime={today}&pageNo=1&pageSize=1&qType={qtype}'
    result = dict(source_id='eastmoney-' + kind, publisher='Eastmoney', title='', url=listing,
                  listing_url=listing, published_at='', status='directory_only', text='', pages=0)
    stage = 'directory'
    try:
        payload = json.loads(fetch(listing, limit=128 << 10))
        rows = payload.get('data') if isinstance(payload, dict) else None
        if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
            return dict(result, reason='No current report row in directory')
        row = rows[0]
        title = row.get('title')
        if not _compact(title):
            return dict(result, reason='First directory row has no title')
        result['title'] = title.strip()
        key = row.get('infoCode') if kind == 'industry' else row.get('id')
        if not re.fullmatch(r'(?:AP)?[0-9]+', str(key)):
            return dict(result, reason='First directory row has no valid source ID')
        result['source_id'] += '-' + str(key)
        for field in ('orgName', 'orgSName'):
            if _compact(row.get(field)):
                result['publisher'] = row[field].strip()
                break
        stamp = datetime.fromisoformat(str(row.get('publishDate')))
        if stamp.tzinfo or not start <= stamp.date() <= today:
            return dict(result, reason='Directory publication date outside current window')
        result['published_at'] = stamp.replace(tzinfo=CST).isoformat()
        detail = _detail_url(kind, row)
        if not detail:
            return dict(result, reason='No provider detail key on first directory row')
        result.update(url=detail, detail_url=detail)
        stage = 'detail'
        page = _ReportPage()
        page.feed(fetch(detail, limit=1 << 20).decode('utf-8-sig'))
        page.close()
        if page.headings != [_compact(title)]:
            return dict(result, reason='Detail heading does not match directory title')
        if len(page.links) != 1:
            return dict(result, reason='No unambiguous public original link in detail markup')
        original, = page.links
        if not PDF_LINK.fullmatch(original):
            return dict(result, reason='Original link outside public PDF source')
        result['original_url'] = original
        stage = 'original PDF'
        raw = fetch(original, limit=4 << 20)
        if not raw.startswith(b'%PDF-'):
            return dict(result, reason='Original link did not return a PDF')
        stage = 'PDF extraction'
        pages = pdf(raw)
    except (ValueError, OSError, ImportError, RuntimeError) as exc:
        return dict(result, reason=f'{stage} unavailable: {type(exc).__name__}')
    if not isinstance(pages, list) or not pages or not all(isinstance(p, str) and p.strip() for p in pages):
        return dict(result, reason='PDF extraction did not yield text for every page')
    count = row.get('attachPages')
    if count is not None and str(count) != str(len(pages)):
        return dict(result, reason='PDF page count differs from directory')
    cover = _compact(pages[0])
    if not _cover_title(kind, title, cover):
        return dict(result, reason='PDF cover does not match directory title')
    publisher_match = _publisher_match(row, cover, pages[-1])
    if not publisher_match:
        return dict(result, reason='PDF publisher does not match directory institution')
    return dict(result, status='full_text', url=original, text='\n\n'.join(pages),
                pages=len(pages), publisher_match=publisher_match)
