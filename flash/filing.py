"""Bounded issuer disclosure lookup for an explicit attribution in a Jin10 wire."""
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import httpx

FILING_RULE = 'jin10-cninfo/1'
CLASSIFIER_VERSION = 'issuer-attribution/2-ir'
_QUERY = 'https://www.cninfo.com.cn/new/hisAnnouncement/query'
_NAME = r'[\u3400-\u9fffA-Za-z0-9*－-]{2,16}?'
_DOCUMENT = r'(?:《[^《》\n]{1,80}》|投资者关系活动记录表)'
_ATTR = re.compile(rf'^(?P<issuer>{_NAME})(?:\d{{1,2}}月\d{{1,2}}日)?(?:晚间|今日|近日)?'
                   rf'(?:发布(?P<document>{_DOCUMENT})?)?公告(?:称|指出|显示)?[，,:：。]')
_LEAD = re.compile(r'^(?:【[^】]{1,240}】\s*)?(?:金十数据\d{1,2}月\d{1,2}日讯[，,]\s*)?')
_MONEY = re.compile(r'(\d+(?:\.\d+)?)(亿元|万元)')


def _attribution(seed):
    body = (seed.get('text') or seed.get('title') or '').strip()
    headline = re.match(rf'【({_NAME})[：:]', body) or re.match(rf'【({_NAME})[：:]', seed.get('title') or '')
    tail = body[_LEAD.match(body).end():].lstrip()
    match = _ATTR.match(tail)
    if not match:
        return None
    issuer = match['issuer']
    if issuer == '公司' and headline:
        issuer = headline[1]
    if issuer == '公司' or (headline and headline[1] != issuer):
        return None
    if re.search(r'交易所|证监|政府|尚未|未曾|预计|[拟将未]$|未发布|未发|尚未发布', issuer):
        return None
    return issuer, tail[match.end():], (match['document'] or '').strip('《》')


def filing_issuer(seed):
    attribution = _attribution(seed)
    return attribution[0] if attribution else None


def _compact(text):
    return ''.join(unicodedata.normalize('NFKC', text).split())


def _compare(text):
    text = re.sub(r'(?<=\d),(?=\d{3}(?!\d))', '', _compact(text))
    def wanyuan(match):
        amount = Decimal(match[1]) * (10000 if match[2] == '亿元' else 1)
        return format(amount.normalize(), 'f') + '万元'
    return _MONEY.sub(wanyuan, text)


def _first_fact(body):
    # Only the opening reported fact, not a later boilerplate sentence or historical comparison.
    clauses = re.split(r'[，,。；;]', re.sub(r'(?<=\d),(?=\d{3}(?!\d))', '', body), maxsplit=4)
    for clause in clauses:
        if clause.strip() in {'近日','日前','今日','公司','经核查','经自查'}:
            continue
        return clause.strip()
    return ''


def _candidate(index, issuer, text, result):
    hits = index.get('announcements'); total = index.get('totalAnnouncement')
    if hits is None and total == 0:
        hits = []
    if not isinstance(hits, list) or type(total) is not int:
        raise ValueError('malformed disclosure index')
    if total != len(hits) or index.get('hasMore') is not False:
        result['reason'] = 'index coverage incomplete within one-page budget'
        return None
    same = [h for h in hits if _compact(re.sub('</?em>', '', h.get('secName') or '')) == _compact(issuer)]
    result['issuer_candidates'] = len(same)
    if len(same) == 1:
        return same[0]
    def topic(hit):
        return _compact(hit.get('announcementTitle') or '').removeprefix('关于').removesuffix('的公告')
    matching = [h for h in same if len(topic(h)) >= 6 and topic(h) in _compact(text)]
    if len(matching) == 1:
        return matching[0]
    result['reason'] = 'no exact issuer in index window' if not same else 'ambiguous issuer filings'
    return None


from newsroom.host_policy import Deferred


def inspect_filing(client, seed, *, root):
    from backfill.cninfo import announcement_form
    from cninfo.evidence import fetch
    from cninfo.pdf import extract_pdf

    steps = []
    result = dict(outcome='unknown', reason='', question='能否找到与这条快讯所引事项一致的发行人公告？', steps=steps,
                  published_at_exact=None, stop_batch=False)
    attr = _attribution(seed)
    if not attr or seed.get('source') != 'jin10-flash':
        return result | dict(reason='no explicit issuer attribution')
    issuer, claim, document = attr
    result['issuer'] = issuer
    try:
        stamp = datetime.fromisoformat(seed.get('published_at') or '')
        if stamp.tzinfo is None:
            raise ValueError('publication zone unknown')
    except ValueError:
        return result | dict(reason='publication date or zone unknown')
    day = stamp.astimezone(timezone(timedelta(hours=8))).date()
    start, end = day-timedelta(days=2), day+timedelta(days=1)
    form = announcement_form(str(start), str(end), issuer=issuer)
    ir = document == '投资者关系活动记录表'
    if ir:
        form['tabName'] = 'relation'
    try:
        index = json.loads(fetch(client, 'POST', _QUERY, form=form, root=root, steps=steps))
        hit = _candidate(index, issuer, seed.get('text') or seed.get('title') or '', result)
        if hit is None:
            return result
        code, aid, path = hit.get('secCode') or '', str(hit.get('announcementId') or ''), hit.get('adjunctUrl') or ''
        title = _compact(re.sub('</?em>', '', hit.get('announcementTitle') or ''))
        if document and _compact(document) not in title:
            return result | dict(reason='index title does not match named filing', candidate_title=title)
        m = re.fullmatch(r'finalpage/(\d{4}-\d\d-\d\d)/(\d+)\.(?i:pdf)', path)
        if not m or not str(start) <= m[1] <= str(end) or aid != m[2] or not re.fullmatch(r'\d{6}', code):
            return result | dict(reason='index lacks in-window official PDF identity')
        url = 'https://static.cninfo.com.cn/'+path
        result.update(security_code=code, announcement_id=aid, candidate_url=url, title=title,
                      index_time_raw=hit.get('announcementTime'))
        fetch(client, 'GET', url, root=root, steps=steps)
        marked = extract_pdf(Path(root)/steps[-1]['path'], ocr=lambda _: '', max_pages=32, sort=not ir)
        pages = [(int(n), _compact(t)) for n,t in re.findall(r'<!-- page (\d+) -->\n\n(.*?)(?=\n\n<!-- page |\Z)',marked,re.S)]
        cover = pages[0][1] if pages and pages[0][0] == 1 else ''
        if (not re.search(r'(?:证券|股票)代码[:：]?'+code+r'(?!\d)',cover) or _compact(issuer) not in cover
                or not title or title not in cover):
            return result | dict(reason='PDF cover does not confirm issuer, title and code')
        fact = _first_fact(claim)
        if ir:
            # Match the headline claim in the Q&A, not merely the market commentary opening the answer.
            headline = re.match(r'【[^：:】]+[：:]([^】]+)】', seed.get('title') or '')
            if headline:
                fact = next((s.strip() for s in re.split('[。；;]', claim) if headline[1] in s), fact)
        needle = _compare(fact)
        # A common headline or bare total does not identify an issuer document.
        if len(re.findall(r'[\u3400-\u9fff]', fact)) >= 10 and len(needle) >= 14:
            for page, text in pages:
                for quote in re.split(r'(?<!\d)[，,]|[，,](?!\d{3})|[。；;]', text):
                    if _compare(quote).strip() == needle:
                        return result | dict(outcome='issuer_original_matched', reason='issuer/code and explicit reported clause match PDF',
                                             evidence=dict(page=page, seed_clause=fact, quote=quote))
        return result | dict(reason='PDF acquired; opening reported fact not confirmed in body')
    except Deferred as exc:
        steps.pop()  # The request hook declined before sending this step.
        return result | dict(outcome='deferred', reason=str(exc), retry_at=exc.retry_at)
    except httpx.HTTPStatusError as exc:
        return result | dict(outcome='error', reason=f'HTTP {exc.response.status_code}', stop_batch=exc.response.status_code in (401,403,407,429,451,503))
    except httpx.TransportError as exc:
        return result | dict(outcome='error', reason=type(exc).__name__, stop_batch=True)
    except (AttributeError, ValueError, KeyError, OSError, TypeError, RuntimeError) as exc:
        return result | dict(reason=f'{type(exc).__name__}: {str(exc)[:200]}')
