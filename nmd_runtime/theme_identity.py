"""Resolve article subjects against market-scoped official issuer snapshots."""
from collections import defaultdict, Counter
from datetime import datetime, timezone
from base64 import b64encode, b64decode
from hashlib import sha256
import json
import re

from . import record_store
from .current_docs import Fetch

URL = 'https://www.cninfo.com.cn/new/data/szse_stock.json'
SSE_LIST = 'https://query.sse.com.cn/sseQuery/commonQuery.do?sqlId=COMMON_SSE_CP_GPJCTPZ_GPLB_GP_L&stockType=1,2,3&isPagination=false'
DATASET = 'cninfo-issuer-directory'
MARKETS = ('CN', 'US', 'JP', 'KR')
GLOBAL_DATASET = 'global-issuer-directory'


def _names(raw):
    names = defaultdict(set)
    for row in json.loads(raw)['stockList']:
        if row['category'] == 'A股':
            name, code = row['zwjc'], row['code']
            if not isinstance(name, str) or not name.strip() or not re.fullmatch(r'[0-9]{6}', code):
                raise ValueError('invalid CNINFO A-share directory entry')
            names[name].add(code)
    if not names:
        raise ValueError('empty CNINFO A-share directory')
    return names


def refresh(root, fetch=None, *, market='CN'):
    if market not in MARKETS:
        raise ValueError('unsupported issuer market')
    if market != 'CN':
        from .global_issuers import refresh_data
        names, data, raw = refresh_data(market, fetch)
        hashes = {url:sha256(value).hexdigest() for url,value in raw.items()}
        digest = sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest()
        meta = dict(market=market, urls=data['urls'], effective_dates=data['effective_dates'],
                    fetched_at=datetime.now(timezone.utc).isoformat(timespec='seconds'), sha256=digest,
                    source_hashes=hashes, name_code_pairs=sum(map(len,names.values())), security_count=len(data['exchanges']))
        payload=dict(meta, raw={url:b64encode(value).decode('ascii') for url,value in raw.items()})
        record_store.replace(root,GLOBAL_DATASET,market,market,[(market,'','directory',payload)])
        return meta
    raw = (fetch or Fetch())(URL, limit=4 << 20)
    names = _names(raw)
    meta = dict(url=URL, fetched_at=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                sha256=sha256(raw).hexdigest(), name_code_pairs=sum(map(len, names.values())))
    supplemental = {}
    if fetch is None:
        try:
            exchange = Fetch()(SSE_LIST,limit=8 << 20)
            _sse_status(exchange)
            meta.update(sse_url=SSE_LIST,sse_sha256=sha256(exchange).hexdigest())
            supplemental['sse_raw']=exchange.decode('utf8')
        except (OSError,ValueError,KeyError,TypeError):
            meta['sse_status']='unavailable'
    record_store.replace(root, DATASET, 'cninfo', URL, [('cninfo', '', 'directory', dict(meta, raw=raw.decode('utf8'), **supplemental))])
    return meta


def _sse_status(raw):
    data=json.loads(raw)
    rows=data['result']
    if data.get('actionErrors') or not isinstance(rows,list) or len(rows)<1000:
        raise ValueError('incomplete SSE stock directory')
    return {r['A_STOCK_CODE']:(r['STATE_CODE'],r['DELIST_DATE'],r['LIST_DATE']) for r in rows if (r.get('A_STOCK_CODE') or '').isdigit()}


def _load(root, market='CN'):
    if market not in MARKETS:
        raise ValueError('unsupported issuer market')
    if market != 'CN':
        from .global_issuers import parse, SOURCES
        unavailable=dict(status='unavailable',market=market,urls=list(SOURCES[market]))
        if not record_store.index_path(root,GLOBAL_DATASET).exists():
            return {},unavailable
        rows=record_store.query(root,GLOBAL_DATASET,selector=market,key=market)['records']
        if not rows:
            return {},unavailable
        [row]=rows
        meta=row['data'].copy()
        raw={url:b64decode(value,validate=True) for url,value in meta.pop('raw').items()}
        hashes={url:sha256(value).hexdigest() for url,value in raw.items()}
        if (meta['market']!=market or hashes!=meta['source_hashes'] or
                sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest()!=meta['sha256']):
            raise ValueError('issuer directory snapshot mismatch; refresh before use')
        names, parsed=parse(market,raw)
        return names,dict(status='exchange_directory',**meta,exchanges=parsed['exchanges'])
    if not record_store.index_path(root, DATASET).exists():
        return {}, dict(status='unavailable', url=URL)
    [row] = record_store.query(root, DATASET, selector='cninfo',key='cninfo')['records']
    data = row['data'].copy()
    raw = data.pop('raw').encode('utf8')
    if data['url'] != URL or sha256(raw).hexdigest() != data['sha256']:
        raise ValueError('CNINFO directory snapshot mismatch; refresh before use')
    supplemental=data.pop('sse_raw',None)
    if supplemental is not None:
        if data.get('sse_url')!=SSE_LIST or sha256(supplemental.encode()).hexdigest()!=data.get('sse_sha256'):
            raise ValueError('SSE directory snapshot mismatch; refresh before use')
        data['sse_listings']=_sse_status(supplemental)
    return _names(raw), dict(status='disclosure_directory', **data)


def for_article(root, article):
    market=article.get('market','CN')
    names,meta=_load(root,market)
    listings=meta.pop('sse_listings',{})
    day=re.sub(r'[^0-9]','',(article.get('published_at_raw') or '')[:10])
    if len(day)==8 and listings:
        names=dict(names)
        resolved={}
        for name,codes in names.items():
            if len(codes)<2 or not codes<=listings.keys() or re.search(re.escape(name)+r'\s*[（(]',article.get('text','')):
                continue
            active={c for c in codes if listings[c][0]=='2' and listings[c][1]=='-' and
                    re.fullmatch(r'\d{8}',listings[c][2] or '') and listings[c][2]<=day}
            if len(active)==1 and all(listings[c][0]=='3' and re.fullmatch(r'\d{8}',listings[c][1] or '') and listings[c][1]<day for c in codes-active):
                names[name]=active
                if name in article.get('text','') or name in (article.get('title') or ''):
                    resolved[name]={c:dict(listed=listings[c][2],delisted=listings[c][1]) for c in sorted(codes)}
        if resolved:
            meta['sse_disambiguation']=resolved
    publisher=article.get('publisher_name')
    legal=article.get('publisher_legal') or publisher
    if market!='CN' and publisher and legal and len(names.get(legal,()))==1:
        # The official page gives its display and legal name; only the exact
        # legal name in the directory is authority for the stock identity.
        if publisher not in names or names[publisher]==names[legal]:
            names=dict(names,**{publisher:names[legal]})
    if market=='CN' and names and article.get('title'):
        aliases={}
        for tag in article.get('tags',()):
            alias=re.sub(r'(集团|股份|控股)$','',tag)
            if alias==tag or len(alias)<2 or len(names.get(tag,()))!=1 or alias not in article['title'] or alias not in article.get('text',''):
                continue
            # Only a source tag uniquely tied to the directory can corroborate a short alias.
            candidates={code for name,codes in names.items() if name==alias or re.sub(r'(集团|股份|控股)$','',name)==alias for code in codes}
            if candidates==names[tag]: aliases[alias]=tag
        if aliases:
            names=dict(names,**{alias:names[tag] for alias,tag in aliases.items()})
            meta=dict(meta,article_aliases=aliases)
    return names,meta


def publish(root, result, text, *, directory=None):
    names, meta = directory if directory is not None else for_article(root,result)
    market=result.get('market','CN')
    exchanges=meta.get('exchanges',{})
    rejected = Counter()
    resolved = {}

    def code(name):
        if name not in resolved:
            options = names.get(name, set())
            pattern = re.escape(name) + r'\s*[（(]\s*(?:(?:SH|SZ|BJ)\.?\s*)?([0-9]{6})(?:\.(?:SH|SZ|BJ))?\s*[)）]'
            explicit = set(re.findall(pattern, text, re.I)) if options and market=='CN' else set()
            if not names: reason = 'directory_unavailable'
            elif not options: reason = 'no_exact_name'
            elif explicit and (len(explicit) != 1 or not explicit <= options): reason = 'code_conflict'
            elif len(explicit or options) != 1: reason = 'ambiguous_name'
            else: reason = None
            resolved[name] = None if reason else next(iter(explicit or options))
            if reason: rejected[reason] += 1
        return resolved[name]

    def rows(items, field):
        return [dict(row, code=matched, **({'market':market,'exchange':exchanges.get(matched)} if market!='CN' else ({'issuer_name':meta['article_aliases'][row[field]]} if row[field] in meta.get('article_aliases',{}) else {}))) for row in items if (matched := code(row[field]))]

    result['tags'] = [n for n in result['tags'] if code(n)]
    old = result['issuer_evidence']
    indices = {old_i:new_i for new_i,old_i in enumerate(i for i,r in enumerate(old) if code(r['issuer']))}
    result['issuer_evidence'] = rows(old, 'issuer')
    result['tagged_leads'] = rows(result['tagged_leads'], 'issuer')
    result['author_comparisons'] = [dict(r, target_code=c) for r in rows(result['author_comparisons'], 'issuer') if (c := code(r['target_phrase']))]
    axes=[]
    for axis in result['shared_axes']:
        refs={n:indices[i] for n,i in axis['issuer_evidence'].items() if i in indices}
        if len(refs)>=2: axes.append(dict(axis, issuer_evidence=refs))
    result['shared_axes'] = axes
    if 'semantic' in result:
        sem=result['semantic']
        sem['company_claims'] = rows(sem['company_claims'], 'company')
        claims = sem['company_claims']
        result['operating_statements'] = [r for r in claims if r['kind']=='business']
        result['business_expectations'] = [r for r in claims if r['kind']=='expectation']
        result['author_comparisons'] = [dict(r, issuer=r['company'], target_code=code(r['target_phrase']) if r['target_phrase'] in names else None)
                                        for r in claims if r['kind']=='comparison']
    result['issuer_registry'] = dict({k:v for k,v in meta.items() if k!='exchanges'}, rejected_names_by_reason=dict(rejected))
    return result
