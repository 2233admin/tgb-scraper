"""Reviewed, signed VOA Mandarin market reports. Local reference cache only; not training data.

Call fetch with the job's robots-checked client. Dates below are the site's China-time
publication dates, not dates in slugs. We pin paragraph text, not the changing page chrome.
"""
from datetime import datetime, timedelta
from hashlib import sha256
from html import unescape
import json
import re
from typing import NamedTuple

from bs4 import BeautifulSoup

from finance_topics import VERSION, classify
from history.voa_original import HOST, candidates

INDEX = HOST + '/sitemap_412_5.xml.gz'
MAX_HTML = 512 * 1024
PUBLISHER = '美国之音中文网'


class Story(NamedTuple):
    day: str
    path: str
    title: str
    profile: str
    digest: str


_STORIES = (
    Story('2018-04-25', '/a/us-stock-20180424/4363228.html', '美国股市周二大幅走低',
          '/author/韦恩·李/mr__y', '785809f2f6fdf4259dadcbaf8204b54e9d03b0fe5d658aa9abd54482e4bfc96e'),
    Story('2018-05-30', '/a/us-stock-20180529/4415200.html', '美股大跌：有专家怀疑川普有无解决美中贸易方案',
          '/author/方冰/i-gmv', '4d03dbb8b46b1d6768c7be1a3ac452032076b8471107ff872489f12abae5aadc'),
    Story('2018-06-26', '/a/china-yuan-20180625/4454246.html', '人民币“跌跌不休”令美中贸易争端复杂化',
          '/author/林枫/oq_pv', 'eaa138268dd2ddbd9cc0656c256ab467c8a27fd08803f7a6115255306c4e514e'),
    Story('2018-08-17', '/a/us-stock-market-20180816/4532465.html', '美中重启贸易谈判  道指大涨近400点',
          '/author/方冰/i-gmv', 'e4e2c608c8b45d25c71a657411cef0edf75b90434310468840f203eb11278fd6'),
    Story('2018-10-11', '/a/us-stock-20181010/4608713.html', '道指暴跌800点 科技股重挫',
          '/author/吉兰德/qgiov', 'c7452254e5e55888c4cdd2806036690567afd8d298d069ba8590bcb67e5cb90d'),
    Story('2018-11-21', '/a/ny-stock-went-down-20181120/4667437.html', '美股连续暴跌 今年收益归零',
          '/author/方冰/i-gmv', '349f5f4b29a6a4bcfaa32ea7bfd8ac814b9d6e8fbf34b79254346eb4276ce524'),
)
_BY_URL = {HOST + story.path: story for story in _STORIES}
CATALOG = {story.day: (HOST + story.path,) for story in _STORIES}


def allowed_url(url):
    return str(url) == INDEX or str(url) in _BY_URL


def fetch(client, day):
    urls = CATALOG.get(day.isoformat(), ())
    if not urls:
        return []
    listed = candidates(client, 5)
    if not all(u in _BY_URL and u in listed for u in urls):
        raise ValueError('reviewed article missing from official sitemap')
    return [_row(url, _BY_URL[url], day, _download(client, url)) for url in urls]


fetch.reviewed_dates = tuple(CATALOG)


def _download(client, url):
    # Identity encoding bounds wire and decoded bytes together and makes the receipt unambiguous.
    with client.stream('GET', url, headers={'Accept-Encoding': 'identity'}, follow_redirects=False) as r:
        r.raise_for_status()
        if (r.status_code != 200 or str(r.url) != url or r.headers.get('content-encoding', 'identity') != 'identity'
                or r.headers.get('content-type', '').partition(';')[0].strip().lower() != 'text/html'):
            raise ValueError('unexpected VOA article response')
        raw = bytearray()
        for chunk in r.iter_bytes(16384):
            if len(raw) + len(chunk) > MAX_HTML:
                raise ValueError('oversized VOA article')
            raw.extend(chunk)
    return raw


def _one(doc, selector):
    nodes = doc.select(selector, limit=2)
    if len(nodes) != 1:
        raise ValueError('missing or ambiguous VOA field: ' + selector)
    return nodes[0]


def _analytics(doc):
    # Pangea emits a flat JS object with bare keys and JSON string values. Never execute the script.
    pattern = r'\bvar analyticsData\s*=\s*Object\.assign\(embedProperties,\s*\{([^{}]*)\}\);'
    fields, = (m[1] for script in doc.select('script') for m in re.finditer(pattern, script.string or ''))
    field = re.compile(r'\s*(\w+)\s*:\s*("(?:[^"\\]|\\.)*")\s*(,|$)')
    result = {}
    pos = 0
    while pos < len(fields):
        m = field.match(fields, pos)
        if not m or m[1] in result:
            raise ValueError('unexpected Pangea article metadata')
        result[m[1]] = json.loads(m[2])
        pos = m.end()
    return result


def _body(doc, digest):
    body = _one(doc, '#article-content > .wsw')
    # Datelines and embedded photo/video players are not paragraphs of the report.
    for node in body.select(':scope > span.dateline, :scope > div.wsw__embed'):
        node.decompose()
    paragraphs = []
    for node in body.children:
        if node.name is None and not str(node).strip():
            continue
        if node.name != 'p' or any(tag.name != 'strong' for tag in node.find_all(True)):
            raise ValueError('unreviewed VOA body markup')
        text = node.get_text().strip()
        if text:
            paragraphs.append(text)
    text = '\n\n'.join(paragraphs)
    if sha256(text.encode()).hexdigest() != digest:
        raise ValueError('reviewed VOA paragraphs changed')
    return text


_NOT_VOA = re.compile(r'(?:不是|并非|非|未经)(?:由)?\s*美国之音.{0,12}(?:制作|撰写|采写|原创)'
                      r'|not (?:produced|written) by (?:the )?(?:voice of america|voa)', re.I)


def _row(url, story, day, raw):
    doc = BeautifulSoup(raw.decode('utf-8'), 'html.parser')
    if doc.select_one('[id*="captcha" i], [class*="captcha" i], [id*="paywall" i], [class*="paywall" i]'):
        raise ValueError('access challenge or paywall on VOA page')
    if _NOT_VOA.search(doc.get_text(' ', strip=True)):
        raise ValueError('marked as not VOA-produced')
    article = json.loads(_one(doc, 'script[type="application/ld+json"]').get_text())
    author = story.profile.split('/')[2]
    article_id = story.path.rsplit('/', 1)[1].removesuffix('.html')
    byline = _one(doc, '.publishing-details a')
    if not (article['@type'] == 'NewsArticle' and article['isAccessibleForFree'] is True
            and article['inLanguage'] == 'zh-CN' and article['publisher']['url'] == HOST
            and article['publisher']['name'] == PUBLISHER and article['author']['@type'] == 'Person'
            and article['author']['name'] == byline.get_text(strip=True) == author
            and article['author']['url'] == HOST + story.profile and byline.get('href') == story.profile
            and _one(doc, 'meta[property="og:site_name"]').get('content') == '美国之音'
            and _one(doc, 'link[rel="canonical"]').get('href') == url == article['url'] == article['mainEntityOfPage']
            and article['headline'] == _one(doc, 'h1').get_text(strip=True) == story.title):
        raise ValueError('VOA article identity or byline changed')
    expected = dict(url=url, article_uid=article_id, page_title=story.title, byline=author,
                    page_type='article', domain='www.voachinese.com', entity='voa', language_service='voa mandarin',
                    copied='no', copied_article='not set', copied_title='not set', pub_datetime=article['datePublished'])
    analytics = _analytics(doc)
    if not all(analytics.get(k) == v for k, v in expected.items()):
        raise ValueError('Pangea no longer identifies this original dispatch')
    pub = datetime.fromisoformat(_one(doc, '.publishing-details time[pubdate]')['datetime'])
    if (pub.utcoffset() != timedelta(hours=8) or pub.date() != day
            or pub != datetime.fromisoformat(article['datePublished'])):
        raise ValueError('VOA publication time mismatch')
    text = _body(doc, story.digest)
    evidence = classify(story.title + '\n' + text)
    return dict(key='voa:' + article_id, article_id=article_id, url=url, index_url=INDEX,
                title=story.title, text=text, date=day.isoformat(), author=author, publisher=PUBLISHER,
                source=PUBLISHER, edition='zh-CN', native_section=unescape(article['articleSection']),
                published_at=pub.isoformat(), published_at_raw=article['datePublished'], published_at_precision='second',
                timestamp_provenance='VOA China-time pubdate corroborated by JSON-LD and Pangea UTC time',
                body_complete=True, material='full_text', use_status='reference_cache_only', training_eligible=False,
                attribution=f'{PUBLISHER}，{author}：{story.title}。{url}', text_sha256=story.digest,
                response_sha256=sha256(raw).hexdigest(), taxonomy=VERSION, topic_evidence=evidence,
                categories=list(evidence))
