"""Bounded public-source lookup for one Jin10 flash; no queue or persistence."""
import hashlib
import re
from datetime import datetime, timezone
from time import monotonic
from urllib.parse import parse_qs, quote, urlsplit

import httpx
from lxml import etree, html

DETAIL = re.compile(r'https://flash\.jin10\.com/detail/([0-9]+)')
ARTICLE = re.compile(r'https://news\.cctv\.com/[0-9]{4}/[0-9]{2}/[0-9]{2}/ARTI[A-Za-z0-9]+\.shtml')
SEARCH = 'https://search.cctv.com/search.php?type=web&qtext='
LIMIT = 2 * 1024 * 1024
CCTV = r'央视(?:新闻(?:客户端)?)?'
CREDIT = re.compile(rf'(?:[（(]({CCTV})[）)]|来源\s*[：:]\s*({CCTV}))[。\s]*$')
BRACKET = re.compile(r'【([^【】\n]{4,160})】')
VIP = re.compile(r'VIP|会员专享|开通会员|付费查看|解锁全文', re.I)


from newsroom.host_policy import Deferred


def _text(node):
    return ' '.join(node.text_content().split())


def _fetch(client, url, result):
    step = {'url': url}
    result['steps'].append(step)
    headers = {'Accept-Encoding': 'identity'}
    if DETAIL.fullmatch(url):
        headers['User-Agent'] = f'python-httpx/{httpx.__version__}'
    request = httpx.Request('GET', url, headers=headers,
                            extensions={'timeout': httpx.Timeout(5).as_dict()})
    start = monotonic()
    response = client.send(request, auth=None, stream=True, follow_redirects=False)
    try:
        status = response.status_code
        step.update(status=status, fetched_at=datetime.now(timezone.utc).isoformat())
        if status != 200:
            result['stop_batch'] = status in (401, 403, 407, 429, 451, 503)
            raise ValueError(f'HTTP {status}')
        if response.headers.get('content-encoding', 'identity').lower() != 'identity':
            raise ValueError('unsupported content encoding')
        body = bytearray()
        chunks = (response.content,) if response.is_stream_consumed else response.iter_raw()
        for chunk in chunks:
            if monotonic() - start > 10:
                raise TimeoutError('response deadline exceeded')
            if len(body) + len(chunk) > LIMIT:
                raise ValueError('response exceeds byte limit')
            body.extend(chunk)
        step.update(bytes=len(body), sha256=hashlib.sha256(body).hexdigest())
        return html.document_fromstring(body.decode(response.charset_encoding or 'utf-8'))
    finally:
        response.close()


def _clean(doc):
    for el in list(doc.iterdescendants()):
        if not isinstance(el.tag, str):
            continue
        cls = el.get('class', '').lower()
        style = re.sub(r'\s+', '', el.get('style', '').lower())
        if (el.tag in {'script','style','template','noscript','iframe','aside','nav','footer'}
                or 'hidden' in el.attrib or el.get('aria-hidden') == 'true'
                or re.search(r'hidden|recommend|related', cls)
                or 'display:none' in style or 'visibility:hidden' in style):
            el.drop_tree()
    return doc


def _detail(doc, url, result):
    paths = set(doc.xpath('//head/link[@rel="canonical"]/@href'))
    routes = set()
    for script in doc.xpath('//script[contains(text(), "routePath")]'):
        raw = (script.text or '').replace(r'\u002F','/').replace(r'\/','/')
        if '__NUXT__' in raw or script.get('id') == '__NUXT_DATA__':
            routes.update(re.findall(r'''\broutePath["']?\s*:\s*["']([^"']+)["']''', raw))
    path = urlsplit(url).path
    if (not paths and not routes) or paths - {url} or routes - {path}:
        return dict(outcome='unknown', reason='native identity absent or mismatched')
    result.update(native_id=path.split('/')[-1], identity_method='canonical' if paths else 'routePath')
    _clean(doc)
    titles = doc.xpath('//head/meta[@property="og:title" or @name="title"]/@content | //head/title/text()')
    title = next((t.strip()[:240] for t in titles if t.strip()), '')
    blocks = doc.find_class('detail-content')
    if title:
        result['public_title'] = title
    marked = any(VIP.search(_text(block)) or any(VIP.search(n.get('class', ''))
                 for n in block.iter() if isinstance(n.tag, str)) for block in blocks)
    if VIP.search(title) or marked:
        return dict(outcome='restricted', reason='public VIP or paywall marker')
    summary = _text(blocks[0]) if len(blocks) == 1 else ''
    if summary:
        result['summary'] = summary[:800]
        if not title and (m := BRACKET.match(summary)):
            result['public_title'] = m[1]
    sources = doc.find_class('detail-source')
    scoped = [summary] + ([_text(sources[0])] if len(sources) == 1 else [])
    for line in scoped:
        credit = CREDIT.search(line)
        named = re.search(r'来源\s*[：:]\s*([\w· ]{2,40})[。\s]*$', line)
        if credit or named:
            result['attribution'] = next(g for g in (credit or named).groups() if g).strip()
            break
    for area in (blocks if len(blocks) == 1 else []) + (sources if len(sources) == 1 else []):
        for a in area.xpath('.//a[@href]'):
            if (_text(a) in {'原文','来源','查看原文'} or _text(a) == result.get('attribution')) and re.fullmatch(r'https?://[A-Za-z0-9.-]+/[^\s<>]*', a.get('href')):
                result['citation'] = a.get('href')
                break
    if summary or title:
        return dict(outcome='same_source', reason='public detail only; not independent corroboration')
    return dict(outcome='unknown', reason='no scoped public content')


def _target(doc, title):
    targets = set()
    for a in _clean(doc).xpath('//a[@href]'):
        href = a.get('href')
        if _text(a) != title or not re.match(r'^(?:https://search\.cctv\.com)?/link_p\.php\?', href):
            continue
        values = parse_qs(urlsplit(href).query, keep_blank_values=True).get('targetpage', [])
        if len(values) == 1 and ARTICLE.fullmatch(values[0]):
            targets.add(values[0])
    return targets.pop() if len(targets) == 1 else None


def inspect_seed(client, seed) -> dict:
    """Use a synchronous httpx.Client with a non-retrying transport and no auth hooks."""
    result = dict(outcome='unknown', question='能否核对金十单条公开详情？', reason='', steps=[], stop_batch=False)
    url = seed.get('url')
    if seed.get('source') != 'jin10-flash' or not isinstance(url,str) or not DETAIL.fullmatch(url):
        return result | dict(outcome='error', reason='unsupported seed source or URL')
    lines = [seed.get(k) or '' for k in ('title','text')]
    titles = {m[1].strip() for line in lines if (m := BRACKET.match(line.strip()))}
    try:
        if len(titles) != 1 or not any(CREDIT.search(line) for line in lines):
            fields = _detail(_fetch(client,url,result), url, result)
            return result | fields
        title = titles.pop()
        result.update(question='央视是否有原标题完全相同的文章？', original_title=title)
        target = _target(_fetch(client, SEARCH+quote(title,safe=''), result), title)
        if not target:
            return result | dict(reason='no unique exact-title allowed target')
        article = _clean(_fetch(client,target,result))
        if [_text(n) for n in article.xpath('//h1')] != [title]:
            return result | dict(reason='article heading absent or mismatched')
        for a in article.xpath('//a[@href]'):
            if (_text(a) in {'央视新闻','央视新闻客户端'} and
                    re.search(r'来源\s*[：:]\s*$', a.xpath('string(preceding-sibling::text()[1])')) and
                    re.fullmatch(r'https?://ysxw\.cctv\.cn/article\.html\?[^\s<>]+', a.get('href'))):
                result['citation'] = a.get('href')
                break
        return result | dict(outcome='matched_article', reason='exact search and article headings', article_title=title)
    except Deferred as exc:
        result['steps'].pop()  # Not an upstream HTTP attempt.
        return result | dict(outcome='deferred', reason=str(exc), retry_at=exc.retry_at)
    except (httpx.TransportError, TimeoutError, ConnectionError) as exc:
        return result | dict(outcome='error', reason=type(exc).__name__, stop_batch=True)
    except (ValueError, LookupError, etree.ParserError, httpx.HTTPError) as exc:
        return result | dict(outcome='error', reason=f'{type(exc).__name__}: {exc}')
