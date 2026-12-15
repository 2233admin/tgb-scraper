"""Shanghai Securities News issue contents, not article text or intraday timestamps."""
from hashlib import sha256
import re

from bs4 import BeautifulSoup

HOST = 'paper.cnstock.com'

def issue(day):
    return f'https://{HOST}/html/{day:%Y-%m/%d}/node_3.htm'


def fetch(client, day):
    from finance_topics import VERSION, classify
    url = issue(day)
    r = client.get(url, follow_redirects=False)
    if r.status_code in (404, 410):
        return []  # empty_unknown, not proof there was no issue
    r.raise_for_status()
    text = r.content.decode('utf-8-sig')
    if '</html>' not in text.lower():
        raise ValueError('incomplete issue index')
    doc = BeautifulSoup(text, 'lxml')
    prefix = url.rsplit('/', 1)[0] + '/'
    base, edition = doc.select_one('base[href]'), doc.select_one('meta[name=description]')
    if (not base or base['href'] != prefix or not edition or edition.get('content') != f'第{day}期'
            or not doc.title or doc.title.get_text(strip=True) != day.strftime('%Y年%m月%d日|上海证券报')):
        raise ValueError('issue identity mismatch')
    digest = sha256(r.content).hexdigest()
    rows = {}
    sections = doc.select('.paper-list .section')
    if not sections:
        raise ValueError('missing issue sections')
    for section in sections:
        anchor = section.select_one(':scope > h2 > a[href]')
        if not anchor or not re.fullmatch(r'node_\d+\.htm', anchor['href']):
            raise ValueError('unrecognized section')
        native = ' '.join(anchor.stripped_strings)
        if re.search(r'披露|公告|广告|招股|招募说明|净值表', native):
            continue
        for link in section.select(':scope > ul > li > h3 > a[href]'):
            m = re.fullmatch(r'content_(\d+)\.htm', link['href'])
            if not m:
                raise ValueError('unexpected issue member URL')
            title = ' '.join(link.get_text(' ', strip=True).split())
            if not title or title.endswith(('的公告','提示性公告','遗失声明')):
                continue
            key = 'cnstock-paper:' + m[1]
            row = dict(key=key, date=str(day), edition_date=str(day), publisher='上海证券报',
                       title=title, url=prefix+link['href'], index_url=url, section=native,
                       material='index_reference', use_status='reference_only', body_complete=False,
                       timestamp_provenance='publisher_issue_date', response_sha256=digest,
                       topic_evidence=classify(title), taxonomy=VERSION)
            if key in rows and rows[key]['title'] != title:
                raise ValueError('conflicting title for issue member')
            rows.setdefault(key, row)
    if not rows:
        raise ValueError('issue had no verified editorial records')
    return list(rows.values())
