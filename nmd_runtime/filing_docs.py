"""One current, index-linked mainland issuer filing (no archive or storage)."""
from datetime import datetime, timedelta, timezone
import json
import re

QUERY = 'https://www.cninfo.com.cn/new/hisAnnouncement/query'
STATIC = 'https://static.cninfo.com.cn/'
INDEX_LIMIT = 1 << 20
PDF_LIMIT = 4 << 20
PAGE_LIMIT = 100


def _compact(value):
    return re.sub(r'[^\w]', '', value).casefold() if isinstance(value, str) else ''


def collect(fetch, pdf):
    # Mirror backfill_cninfo.announcement_form without importing its archive dependencies.
    form = dict(pageNum=1, pageSize=30, column='szse', tabName='fulltext', plate='',
                stock='', searchkey='', secid='', category='', trade='', seDate='',
                sortName='', sortType='', isHLtitle='true')
    index = fetch(QUERY, form=form, limit=INDEX_LIMIT)
    if len(index) > INDEX_LIMIT:
        raise ValueError('CNINFO index exceeds byte limit')
    rows = json.loads(index)['announcements']
    if rows is not None and not isinstance(rows, list):
        raise ValueError('Invalid CNINFO announcements index')
    directory = dict(source_id='cninfo', publisher='CNINFO', title='', url=QUERY,
                     published_at='', status='directory_only', text='', pages=0,
                     reason='No eligible original on current index page')
    for row in (rows or [])[:form['pageSize']]:
        if not isinstance(row, dict):
            continue
        key, ticker = str(row.get('announcementId', '')), str(row.get('secCode', ''))
        title, stamp = row.get('announcementTitle'), row.get('announcementTime')
        if not (re.fullmatch('[0-9]+', key) and _compact(title) and re.fullmatch('[0-9]{6}', ticker)):
            continue
        if type(stamp) not in (int, float) or not 0 <= stamp <= 4102444800000:
            continue
        when = datetime.fromtimestamp(stamp / 1000, timezone(timedelta(hours=8)))
        path = row.get('adjunctUrl')
        directory.update(source_id='cninfo-' + key, title=title, issuer=row.get('secName'), ticker=ticker,
                         published_at=when.isoformat())
        if not isinstance(path, str) or path.lower() != f'finalpage/{when.date()}/{key}.pdf':
            continue
        url = STATIC + path
        directory['url'] = url
        try:
            raw = fetch(url, limit=PDF_LIMIT)
            if len(raw) > PDF_LIMIT or not raw.startswith(b'%PDF-'):
                return dict(directory, reason='Invalid or oversized PDF')
            pages = pdf(raw)
        except (OSError, ValueError, RuntimeError, ImportError) as exc:
            return dict(directory, reason=f'Original unavailable: {str(exc)[:200]}')
        if not isinstance(pages, list) or not 1 <= len(pages) <= PAGE_LIMIT:
            return dict(directory, reason='Missing pages or page limit exceeded')
        if not all(isinstance(p, str) and p.strip() for p in pages) or sum(map(len, pages)) > PDF_LIMIT:
            return dict(directory, reason='Incomplete or oversized extracted text')
        cover = _compact(pages[0])
        issuer = _compact(row.get('secName'))
        identified = re.search(rf'(?<!\d){ticker}(?!\d)', pages[0]) or (issuer and issuer in cover)
        if not identified or _compact(title) not in cover:
            return dict(directory, reason='Cover does not match index title and issuer')
        del directory['reason']
        return dict(directory, status='full_text', pages=len(pages), text='\n\n'.join(pages))
    return directory
