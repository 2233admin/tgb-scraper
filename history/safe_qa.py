"""Public SAFE foreign-exchange Q&As. Cache the newsdesk's entire textual answer, not its description."""
from collections import defaultdict
from datetime import date
from hashlib import sha256
import re

from bs4 import BeautifulSoup

from finance_topics import VERSION, classify

HOST = 'https://www.safe.gov.cn'
INDEX = tuple(f'{HOST}/safe/sjjd/index_{i}.html' for i in range(37,43))
PATH = re.compile(r'/safe/2018/([0-9]{4})/([0-9]+)\.html')


def allowed(url):
    return str(url) in INDEX or (str(url).startswith(HOST) and PATH.fullmatch(str(url)[len(HOST):]) is not None)


def _html(client, url):
    if not allowed(url):
        raise ValueError('not a SAFE archive URL')
    with client.stream('GET', url, follow_redirects=False) as r:
        r.raise_for_status()
        raw = bytearray()
        for chunk in r.iter_bytes(65536):
            raw.extend(chunk)
            if len(raw) > 2 << 20:
                raise ValueError('oversize SAFE page')
    if b'</html>' not in raw.lower():
        raise ValueError('incomplete SAFE page')
    return BeautifulSoup(raw.decode('utf-8-sig'), 'lxml'), sha256(raw).hexdigest()


def discover(client):
    found = defaultdict(list)
    seen = set()
    listed_days = []
    for url in INDEX:
        doc, digest = _html(client, url)
        rows = doc.select('.list_conr > ul > li')
        if not rows:
            raise ValueError('missing SAFE data interpretation index')
        for item in rows:
            link = item.select_one('dt a[href][title]')
            stamp = date.fromisoformat(item.select_one('dd').get_text(strip=True))
            listed_days.append(stamp)
            if stamp.year != 2018 or '答记者问' not in link['title'] or not link['title'].startswith('国家外汇管理局'):
                continue
            m = PATH.fullmatch(link['href'])
            if not m or m[2] in seen:
                raise ValueError(f'SAFE member mismatch: {url} {stamp} {link["href"]}')
            seen.add(m[2])
            found[str(stamp)].append(dict(url=HOST+link['href'], title=link['title'].strip(), index_url=url, index_sha256=digest))
    if not (listed_days == sorted(listed_days,reverse=True) and listed_days[0].year > 2018 > listed_days[-1].year and found):
        raise ValueError('archive no longer brackets 2018; review index range')
    return dict(found)


def fetch_article(client, day, entry):
    url = entry['url']
    m = PATH.fullmatch(url.removeprefix(HOST))
    if not m or day.year != 2018:
        raise ValueError('not a member for requested date')
    doc, digest = _html(client, url)
    def meta(name):
        node, = doc.select(f'meta[name="{name}"]')
        return node.get('content','').strip()
    title = meta('ArticleTitle')
    heading, = doc.select('.detail_tit')
    source = meta('ContentSource')
    official_qa = (not source and re.match(r'^国家外汇管理局(?:新闻发言人|有关负责人)', title)
                   and meta('SiteIDCode') == 'bm74000001' and doc.select_one('dd#ly') is not None
                   and not doc.select_one('dd#ly').get_text(strip=True))
    if not (title == entry['title'] == heading.get_text(strip=True) and meta('PubDate') == str(day)
            and meta('columndisplayname') == '数据解读' and (official_qa or source in ('国家外汇管理局','国家外汇管理'))
            and title.startswith('国家外汇管理局') and '答记者问' in title):
        raise ValueError('SAFE article identity or source mismatch: '+url)
    body, = doc.select('div#content.detail_content')
    if body.select('script, iframe, img, table, a[href], object, video'):
        raise ValueError('non-text or multipart Q&A: '+url)
    for br in body.select('br'):
        br.replace_with('\n')
    for p in body.select('p'):
        p.insert_after('\n')
    text = '\n\n'.join(t.strip() for t in body.get_text().split('\n') if t.strip())
    if not (re.search(r'问\s*[0-9]*\s*[：:]',text) and re.search(r'答\s*[：:]',text) and text.endswith(('。','）',')','！'))
            and len(text)>100 and '\ufffd' not in text and not re.search(r'(?:来源|转载自)\s*[:：]',text)):
        raise ValueError('unverified SAFE Q&A body: '+url)
    return dict(key='safe:'+m[2],title=title,date=str(day),published_at=str(day),published_at_precision='day',
                timestamp_provenance='SAFE PubDate and archive date',publisher='国家外汇管理局',section='外汇新闻 / 数据解读',
                source_label=source, document_role='spokesperson_qa',
                genre='官方答记者问',url=url,text=text,text_sha256=sha256(text.encode()).hexdigest(),response_sha256=digest,
                index_url=entry['index_url'],index_sha256=entry['index_sha256'],material='full_text',body_complete=True,
                taxonomy=VERSION,topic_evidence=classify(title),use_status='reference_cache_only')
