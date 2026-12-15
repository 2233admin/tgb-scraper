"""State Council Gazette: dates are issue publication dates, not signature dates."""
import datetime
import re

import httpx
from lxml import html

SEARCH = 'https://sousuo.www.gov.cn/search-gov/data'
SIZE = 50
DOC = re.compile(r'https?://www\.gov\.cn/gongbao/(?:[\w-]+/)+content_(\d+)\.htm')
POLICY = re.compile(r'https?://www\.gov\.cn/zhengce/zhengceku/(?:[\d-]+/)+content_(\d+)\.html?')
KNOWN = {'otherfile', 'gongwen', 'bumenfile', 'gongbao'}


def fetch(client: httpx.Client, day: datetime.date) -> list[dict]:
    return _fetch(client, day, 'gongbao', DOC, '国务院公报')


def fetch_policy(client: httpx.Client, day: datetime.date) -> list[dict]:
    pages = {}
    council = _fetch(client, day, 'gongwen', POLICY, '国务院文件', pages)
    departments = _fetch(client, day, 'bumenfile', POLICY, '部门文件', pages)
    rows = {r['key']: r for r in council}
    for row in departments:
        if row['key'] in rows and row['title'] != rows[row['key']]['title']:
            raise ValueError('conflicting policy index titles')
        rows.setdefault(row['key'], row)
    return list(rows.values())


def _fetch(client, day, category, pattern, source, pages=None):
    if pages is None:
        pages = {}
    if not 2018 <= day.year <= 2026:
        raise ValueError('outside admitted publication years')
    date = day.isoformat()
    rows = {}
    total = None
    page = 1
    while total is None or len(rows) < total:
        if page not in pages:
            response = client.get(SEARCH, params=dict(t='zhengcelibrary', q='', timetype='timezd',
                mintime=date, maxtime=date, sort='pubtime', sortType='1', n=SIZE, p=page), follow_redirects=False)
            response.raise_for_status()
            pages[page] = response.json()
        data = pages[page]
        if data == dict(code=1001, msg='抱歉，没有找到相关结果', data=[], searchVO=None, paramsVO=None) and page == 1:
            return []
        if not isinstance(data, dict) or data.get('code') != 200:
            raise ValueError('unexpected government search status')
        try:
            cats = data['searchVO']['catMap']
            if page == 1 and isinstance(cats, dict) and cats and category not in cats and cats.keys() <= KNOWN:
                for key, sibling in cats.items():
                    hits, size = sibling['listVO'], sibling['totalCount']
                    if (sibling['catName'] != key or sibling['currentNum'] != SIZE or
                            type(size) is not int or size <= 0 or not isinstance(hits, list) or
                            len(hits) != min(size, SIZE) or any(not isinstance(hit, dict) or
                            not isinstance(hit.get('title'), str) or not hit['title'].strip() or
                            not isinstance(hit.get('url'), str) or not hit['url'].startswith(('https://', 'http://')) or
                            hit.get('pubtimeStr') != date.replace('-', '.') for hit in hits)):
                        raise ValueError('invalid sibling category in gazette search')
                return []
            bucket = cats[category]
            count, items = bucket['totalCount'], bucket['listVO']
            name = bucket['catName']
        except (KeyError, TypeError) as exc:
            raise ValueError('malformed gazette search bucket') from exc
        if (name != category or type(count) is not int or count < 0 or
                total not in (None, count) or not isinstance(items, list) or
                len(items) != min(SIZE, count - len(rows))):
            raise ValueError('inconsistent gazette pagination')
        total = count
        for item in items:
            if not isinstance(item, dict) or not all(isinstance(item.get(k), str) for k in ('url', 'title', 'pubtimeStr')):
                raise ValueError('malformed gazette hit')
            match = pattern.fullmatch(item['url'])
            title = re.sub('<br */?>', ' ', item['title']).strip()
            if not match or match[1] in rows or not title or item['pubtimeStr'].replace('.', '-') != date:
                raise ValueError('invalid or repeated gazette hit')
            url = item['url'].replace('http:', 'https:', 1)
            rows[match[1]] = dict(key=match[1], item_key=match[1], date=date, url=url, title=title,
                material='title', text='', evidence_basis=f'{source} dated index', rights_url=url)
            if category == 'gongwen':
                rows[match[1]]['pcode'] = item.get('pcode') if item.get('puborg') in ('国务院', '国务院办公厅') else None
        page += 1
    for row in rows.values():
        if category != 'bumenfile':
            _document(client, row, source)
    return list(rows.values())


def _document(client, row, source):
    # Only retain identifiable administrative instruments, never all Gazette commentary.
    policy = 'pcode' in row
    number = row.pop('pcode', None)
    if policy and (not isinstance(number, str) or not re.fullmatch(r'国[办发函令字]+〔\d{4}〕\d+号', number)):
        return
    if not re.search(r'(通知|办法|条例|公告|批复|决定|规定|命令|意见)(?:\s|$)', row['title']):
        return
    response = client.get(row['url'], follow_redirects=False)
    response.raise_for_status()
    doc = html.fromstring(response.content)
    def meta(name):
        return doc.xpath('string(//meta[@name=$name]/@content)', name=name)
    if meta('manuscriptId') != row['key'] or meta('firstpublishedtime')[:10] != row['date']:
        return
    title = re.sub(r'\s+', '', doc.xpath('string(/html/head/title)'))
    if policy:
        if not title.endswith('_国务院文件_中国政府网'):
            return
        title = title.removesuffix('_国务院文件_中国政府网')
    else:
        title = re.sub(r'__\d{4}年第\d+号国务院公报_中国政府网$', '', title)
    if title != re.sub(r'\s+', '', row['title']):
        return
    bodies = doc.xpath('//*[@id="UCAP-CONTENT" or contains(concat(" ", normalize-space(@class), " "), " pages_content ")]')
    if policy:
        bodies = doc.xpath('//*[@id="UCAP-CONTENT"]')
    if len(bodies) != 1 or bodies[0].xpath('.//img|.//iframe|.//a[@href]'):
        return
    text = '\n'.join(s.strip() for s in bodies[0].itertext() if s.strip())
    prose = re.sub(r'\s+', '', text).replace(title, '')
    if policy and number not in prose:
        return
    if len(prose) >= 40 and re.search(r'[\u4e00-\u9fff].*[。；]', prose):
        row.update(material='full_text', text=text, body_complete=True, use_status='reference_only',
                   evidence_basis=f'{source} administrative instrument; verified manuscript ID and publication date' +
                                  (f'; {number}' if policy else ''))
