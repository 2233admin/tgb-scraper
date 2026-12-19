"""Bounded discovery of dated VOA Mandarin canonical article candidates (not rights clearance)."""
from datetime import date, datetime, timedelta
import hashlib
import json
from bs4 import BeautifulSoup
import gzip
import io
import re
from functools import lru_cache

import httpx
from lxml import etree

HOST = 'https://www.voachinese.com'
NS = '{http://www.sitemaps.org/schemas/sitemap/0.9}'
ARTICLE = re.compile(re.escape(HOST) + r'/a/[A-Za-z0-9_-]*?(201[89][0-9]{4})[A-Za-z0-9_-]*/[0-9]+\.html')


@lru_cache(maxsize=2)
def candidates(client, shard):
    if shard not in (4, 5):
        raise ValueError('unapproved shard')
    compressed = io.BytesIO()
    with client.stream('GET', f'{HOST}/sitemap_412_{shard}.xml.gz', follow_redirects=False) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes(65536):
            if compressed.tell() + len(chunk) > 8 << 20:
                raise ValueError('oversized compressed sitemap')
            compressed.write(chunk)
    compressed.seek(0)
    urls = []
    parser = etree.XMLPullParser(events=('end',), tag=NS+'url', resolve_entities=False, no_network=True)
    with gzip.GzipFile(fileobj=compressed) as xml:
        while chunk := xml.read(65536):
            if xml.tell() > 52_428_800:
                raise ValueError('oversized sitemap')
            parser.feed(chunk)
            for _, node in parser.read_events():
                url = node.findtext(NS+'loc') or ''
                if ARTICLE.fullmatch(url):
                    urls.append(url)
                node.clear()
                while node.getprevious() is not None:
                    del node.getparent()[0]
    root = parser.close()
    if root.tag != NS+'urlset' or root.getroottree().docinfo.doctype:
        raise ValueError('unexpected sitemap format')
    return tuple(urls)


URL = HOST + '/a/us-stock-surge-20181226/4717312.html'
DAY = date(2018, 12, 27)
DIGEST = '8d8ea98f9df12dcd89c4cecaa209c9ef9fff37a1de3ea38858a65f62c1ed35e9'


def fetch(client, day):
    """One reviewed Washington dispatch; no claim of daily or mainland coverage."""
    if day != DAY or URL not in candidates(client, 5):
        return []
    response = client.get(URL, follow_redirects=False)
    response.raise_for_status()
    doc = BeautifulSoup(response.content.decode('utf-8'), 'html.parser')
    article, = [json.loads(s.string) for s in doc.select('script[type="application/ld+json"]')]
    body, = doc.select('.wsw')
    dateline, = body.select('.dateline')
    if dateline.get_text(strip=True) != '华盛顿 —':
        raise ValueError('changed dispatch dateline')
    dateline.decompose()
    if any(n.name != 'p' or n.find(True) for n in body.find_all(True)):
        raise ValueError('unreviewed body markup')
    if any(str(n).strip() for n in body.children if n.name is None):
        raise ValueError('unreviewed body text')
    text = '\n\n'.join(p.get_text(strip=True) for p in body.select('p'))
    pub, = doc.select('time[pubdate]')
    stamp = datetime.fromisoformat(pub['datetime'])
    canonical, = doc.select('link[rel="canonical"]')
    heading, = doc.select('h1')
    title = heading.get_text(strip=True)
    if not (article['@type'] == 'NewsArticle' and article['inLanguage'] == 'zh-CN'
            and URL == canonical['href'] == article['url'] == article['mainEntityOfPage']
            and title == article['headline'] == '圣诞过后 失血过多的美国股市调头暴涨'
            and article['author']['url'] == HOST + '/author/魏之/qogmi' and article['author']['name'] == '魏之'
            and article['publisher']['url'] == HOST and stamp.utcoffset() == timedelta(hours=8)
            and stamp == datetime.fromisoformat(article['datePublished']) and stamp.date() == day
            and abs((day - datetime.strptime(ARTICLE.fullmatch(URL)[1], '%Y%m%d').date()).days) <= 1
            and hashlib.sha256(text.encode()).hexdigest() == DIGEST):
        raise ValueError('reviewed VOA article changed')
    return [dict(key='voa:4717312', article_id='4717312', title=title, date=day.isoformat(), url=URL,
                 text=text, source='美国之音中文网', author='魏之', edition='zh-CN', published_at=stamp.isoformat(),
                 published_at_raw=article['datePublished'], modified_at_raw=article['dateModified'],
                 published_at_precision='second', material='full_text', body_complete=True, dateline='华盛顿',
                 evidence_basis='Canonical article, signed byline, matching issue time and reviewed five-paragraph SHA-256',
                 revision=DIGEST,
                 rights_url='https://www.voanews.com/p/5338.html', use_status='VOA-produced text only',
                 attribution=f'美国之音中文网，魏之：{title}。{URL}', index_url=HOST+'/sitemap_412_5.xml.gz',
                 scope='Bounded sample: one reviewed US market dispatch, not a mainland publisher')]


if __name__ == '__main__':
    from history.sources import client_for_job
    with client_for_job() as client:
        row, = fetch(client, DAY)
        print(row['key'], row['published_at'], len(row['text']), row['body_complete'])
