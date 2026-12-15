"""Global Voices 繁體中文, publisher's China category (includes cross-border stories).

Pass the history job's robots-checked, paced client. Only GET the exact China
archive (?m=YYYYMM), zht /YYYY/MM/DD/ID/, and globalvoices.org dated English
permalinks. No retries, redirects, pagination, media or linked third-party sites.
"""
from datetime import date, datetime
from functools import lru_cache
import re

import httpx
from bs4 import BeautifulSoup, Tag

ZH = 'https://zht.globalvoices.org'
EN = 'https://globalvoices.org'
ARCHIVE = ZH + '/category/world/east-asia/china/?m='
CC = 'https://creativecommons.org/licenses/by/3.0/'
POLICY = EN + '/about/global-voices-attribution-policy/'
MONTH = '一月 二月 三月 四月 五月 六月 七月 八月 九月 十月 十一月 十二月'.split()
# A GV-hosted partner byline (e.g. Hong Kong Free Press) is NOT proof of ownership.
# Reviewed contributor profiles: regional editor, Northeast Asia; contributor, Japan News.
WRITERS = {EN+'/author/oiwan/': 'Oiwan Lam', EN+'/author/nevin-thompson/': 'Nevin Thompson'}
PARTNER = re.compile(r'republish|reprint|originally (?:appeared|published)|first (?:appeared|published)|'
                    r'with permission|in partnership|all rights reserved|转载|轉載|首刊|原載|原刊|'
                    r'授權|授权|合作協議|合作协议|原文.{0,18}(?:刊登|發表|發佈|發布)', re.I)
QUOTE = re.compile(r'''[「」『』“”‘’"'《》〈〉«»:：]|(?:圖說|圖片來源|照片來源|攝影|截圖|圖為|圖中|引述|引文)''')


def _one(root, selector):
    nodes = root.select(selector)
    if len(nodes) != 1:
        raise ValueError(f'Expected one {selector}, found {len(nodes)}')
    return nodes[0]


def _page(client, url, lang):
    data = bytearray()
    with client.stream('GET', url, follow_redirects=False) as response:
        response.raise_for_status()
        if response.headers.get('content-type', '').split(';')[0].lower() != 'text/html':
            raise ValueError(f'Not HTML: {url}')
        for chunk in response.iter_bytes(chunk_size=32768):
            if len(data) + len(chunk) > 1024 * 1024:
                raise ValueError(f'Oversized page: {url}')
            data.extend(chunk)
    html = data.decode('utf-8-sig')
    if '</html>' not in html.lower():
        raise ValueError(f'Incomplete HTML: {url}')
    doc = BeautifulSoup(html, 'html.parser')
    if _one(doc, 'html').get('lang') != lang:
        raise ValueError(f'Wrong edition: {url}')
    return doc


@lru_cache(maxsize=4)
def _month(client, year, month):
    prefix = f'{year:04d}/{month:02d}'
    index = ARCHIVE + prefix.replace('/', '')
    doc = _page(client, index, 'zht')
    label = MONTH[month-1]
    if _one(doc, 'body.archive.date.category-china .archive-title').get_text(' ', strip=True) != f'China 中國 · {label}, {year}':
        raise ValueError(f'Wrong category/month: {index}')
    link = _one(doc, f'li.archive-month-link > a[href="{index}"]')
    count = _one(link.parent, '.archive-month-count').get_text(strip=True)
    cards = doc.select('.post-archive article.gv-post-promo-card')
    if not cards or count != f'{len(cards)} 篇作品':
        raise ValueError(f'Empty or incomplete month (no pagination): {index}')
    hits = {}
    for card in cards:
        a = _one(card, '.post-title > a[rel~=bookmark][href]')
        url, title = a['href'], a.get_text(strip=True)
        match = re.fullmatch(re.escape(f'{ZH}/{prefix}/') + r'([0-9]{2})/([1-9][0-9]*)/', url)
        if not match or url in hits or not title:
            raise ValueError(f'Unexpected story link in {index}')
        day = date(year, month, int(match[1]))
        if _one(card, '.datestamp').get_text(strip=True) != f'{day.day} {label} {year}':
            raise ValueError(f'Archive date mismatch: {url}')
        hits[url] = (day, title, match[2])
    return index, hits


def _stamp(doc, prop):
    raw = _one(doc, f'head meta[property="article:{prop}_time"][content]')['content']
    if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:?[0-9]{2})', raw):
        raise ValueError(f'Missing precise {prop} timestamp: {raw}')
    return raw, datetime.fromisoformat(raw)


def _story(client, url, lang):
    doc = _page(client, url, lang)
    if _one(doc, 'head link[rel~=canonical]').get('href') != url:
        raise ValueError(f'Wrong canonical story: {url}')
    post = _one(doc, '.full-article .post')
    entry = _one(post, '.entry-container > .entry')
    if not entry.get_text(strip=True):
        raise ValueError(f'Empty article: {url}')
    credits = _one(post, '.postfooter-credits')
    licenses = [a.get('href') for a in credits.select('.license a[rel~=license]')]
    if licenses not in ([CC], [CC+'deed.zh_TW']) or PARTNER.search(entry.get_text(' ', strip=True)):
        return None
    people = []
    for by in credits.select('.contributor-name'):
        a = _one(by, 'a.user-link[href]')
        people.append((_one(by, '.credit-label').get_text(strip=True), a['href'], a.get_text(strip=True)))
    if not people:
        raise ValueError(f'Missing byline: {url}')
    return doc, post, entry, people


def _prose(entry):
    paragraphs, notes = [], []
    complete = True
    quote_follows = False
    for node in entry.children:
        if not isinstance(node, Tag):
            if str(node).strip():
                complete = False
            continue
        text = ' '.join(node.get_text().split())
        # Without a marked end to an introduced quotation, skip plain continuations.
        if node.name in ('blockquote', 'h2', 'h3'):
            quote_follows = False
        elif node.name == 'p' and text.endswith(('：', ':')):
            quote_follows = True
        if node.name == 'p' and (re.fullmatch(r'譯者[：:].{1,80}', text) or
                re.fullmatch(r'本篇文章包含部分.{1,80}的研究。', text)):
            notes.append(text)
        elif (not quote_follows and node.name == 'p' and not node.attrs and text.endswith(('。','！','？')) and
              re.search(r'[\u3400-\u9fff]', text) and not QUOTE.search(text) and
              all(el.name == 'a' and el.attrs.keys() <= {'href','rel','target','title'}
                  for el in node.find_all(True))):
            paragraphs.append(text)
            continue
        complete = False
    return '\n\n'.join(paragraphs), complete, notes


def _record(client, day, index, url, title, ident):
    zh = _story(client, url, 'zht')
    if zh is None:
        return None
    doc, post, entry, people = zh
    raw, published = _stamp(doc, 'published')
    if (published.date() != day or 'category-china' not in post.get('class', []) or
            _one(doc, '.post-header h2.post-title').get_text(strip=True) != title):
        raise ValueError(f'Story disagrees with archive: {url}')
    writers = [(u, n) for role, u, n in people if role == '作者 (English)']
    translators = [(u, n) for role, u, n in people if role == '譯者 (繁體中文)']
    if (not writers or not translators or len(people) != len(writers)+len(translators) or
            any(WRITERS.get(u) != n for u, n in writers) or
            any(not n or not re.fullmatch(re.escape(ZH)+r'/author/[a-z0-9_-]+/', u) for u, n in translators)):
        return None
    original = _one(doc, '.post-header .post-translation-en a[href]')['href']
    if not re.fullmatch(re.escape(EN)+r'/[0-9]{4}/[0-9]{2}/[0-9]{2}/[a-z0-9-]+/', original):
        return None
    en = _story(client, original, 'en')
    if en is None:
        return None
    source, _, _, byline = en
    original_date = _stamp(source, 'published')[1]
    if (byline != [('Written by', u, n) for u, n in writers] or
            _one(source, '.post-header .post-translation-zht a[href]')['href'] != url or
            original_date.strftime('/%Y/%m/%d/') not in original or original_date > published):
        raise ValueError(f'Unconfirmed original edition: {original}')
    text, complete, notes = _prose(entry)
    if not text:
        return None
    changes = ('Complete Chinese article prose, HTML rendered as text.' if complete else
               'Selected Chinese prose paragraphs only; other text, quotations and media omitted.')
    names = '、'.join(n for _, n in writers)
    translation = '、'.join(n for _, n in translators)
    attribution = f'{title} — Global Voices. {names}: {original}; {translation}: {url}. ' + ' '.join(notes)
    modified = _stamp(doc, 'modified')[0] if doc.select('head meta[property="article:modified_time"]') else None
    return dict(key='gv:zht:'+ident, title=title, date=day.isoformat(), url=url, text=text,
                material='full_text' if complete else 'excerpt', body_complete=complete,
                source='Global Voices 繁體中文', scope='Cross-border reporting; publisher China category',
                index_url=index, edition='zh-Hant', edition_date=day.isoformat(), published_at=published.isoformat(),
                published_at_precision='second', published_at_raw=raw, modified_at_raw=modified,
                timestamp_provenance='Chinese edition article:published_time; not the event or English publication date',
                original_url=original, original_published_at=original_date.isoformat(),
                license='CC-BY-3.0', rights_url=CC, use_status='CC-BY-3.0', rights_scope='Retained editorial text only',
                policy_url=POLICY, attribution=attribution.strip(), changes=changes,
                evidence_basis='Dated China archive, reciprocal editions, matching writer and per-article CC BY badges')


def fetch(client: httpx.Client, day: date) -> list[dict]:
    """At most one monthly index and two article pairs. [] is not proof of no news."""
    index, hits = _month(client, day.year, day.month)
    candidates = [(u, title, ident) for u, (d, title, ident) in hits.items() if d == day]
    if len(candidates) > 2:
        raise ValueError(f'Day exceeds article budget: {day}')
    rows = []
    for url, title, ident in candidates:
        row = _record(client, day, index, url, title, ident)
        if row is not None:
            rows.append(row)
    return rows
