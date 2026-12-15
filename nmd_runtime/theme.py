"""Evidence from a single article; never join unrelated mentions across articles."""
from collections import defaultdict
from hashlib import sha256
import re

from . import record_store
from . import theme_business, theme_identity

DATASET = 'theme-articles'
NAME = r'[\u4e00-\u9fffA-Za-z]{2,10}'
CODE = re.compile(rf'({NAME})[（(]([03689]\d{{5}})[）)]')
SECTION = re.compile(r'^【([^】]+)】$')
# Only compare the aspects actually discussed in each company's own section.
ASPECTS = ('索道', '机器人', '芯片', '电池', '光模块', '液冷', '减速机', '半导体设备', '稀土', '商业航天', '光伏', '织物手套', '电子皮肤', '触觉传感器')
ACTION = re.compile('项目|预计|有望|公司|产品|研发|收入|营收|产能|主业|业务|量产|投产|供应|订单|设备|布局|市占|改造|技术|出货|客户|成本|材料|制造|验证|猕猴|IP')
PASTE_LIMIT = 256 * 1024
TAG = re.compile(r'[#＃]([\w·-]{2,30})(?=[，,:：\s]|$)')
SUB_PRODUCT = re.compile(r'(?:其|公司)?(控股子公司|全资子公司|子公司)([\w·]{2,32}?公司)(?:拥有|具有|有)([^，,；;。！？?]{1,80})(?=[，,；;。！？?]|$)')


def _tagged_lead(q, ref):
    tags = list(TAG.finditer(q))
    if len(tags) != 1:
        return None
    tag = tags[0]
    tail = q[tag.end():].lstrip('，,:： ')
    if not tail.startswith(('公司', '其控股子公司', '其全资子公司', '其子公司')):
        return None
    match = SUB_PRODUCT.match(tail)
    use = re.match(r'[，,]\s*(可(?:支持|用于|服务)[^，,；;。！？?]+)', tail[match.end():]) if match else None
    return dict(issuer=tag[1], context_quote=q[:tag.start()].strip('，,：: ') or None,
                relationship=match[1] if match else None, subsidiary=match[2] if match else None,
                product=match[3] if match else None, potential_use=use[1] if use else None,
                status='source_claim_unverified', **ref)


def _preview_lines(lines):
    # A copied card often puts a truncated heading immediately before its full paragraph.
    first_two = ((n, line.strip().strip('*').strip()) for n, line in enumerate(lines, 1) if line.strip())
    n, first = next(first_two, (0, ''))
    _, second = next(first_two, (0, ''))
    prefix = re.sub(r'(?:…+|\.{3,})$', '', first)
    return [n] if first and (first == second or (prefix and prefix != first and second.startswith(prefix))) else []


def extract(article):
    body = article['text']
    tags = list(dict.fromkeys(article['tags']))
    names = {n: n for n in tags}
    names.update({n[:-1]:n for n in tags if n.endswith('A') and len(n)>2})
    names.update({m[1]:m[1] for m in CODE.finditer(body)})
    negative = re.compile('不宜|不能|无法|并非|不可|不应|是否|不对标|未对标|不构成|[？?]')
    owner = None
    evidence, comparisons, people = [], [], []
    aspects = defaultdict(dict)
    topic = re.search(r'“([^”]{1,12})”概念标的', article['title'] or '')
    lines = body.splitlines()
    omitted = _preview_lines(lines) if article.get('source_kind') == 'user_paste' else []
    leads = []
    for line_no, raw in enumerate(lines, 1):
        if line_no in omitted:
            continue
        line = raw.strip()
        h = SECTION.fullmatch(line)
        if h:
            owner = names.get(h[1])
            continue
        paragraph_owner = owner
        for match in re.finditer(r'[^。！？]+[。！？]?', line):
            q = match[0].strip()
            if not q: continue
            ref = dict(line=line_no, quote=q)
            tagged = _tagged_lead(q, ref)
            if tagged:
                leads.append(tagged)
            for p in ('马斯克','特朗普'):
                if p in q: people.append(dict(person=p, **ref))
            # Parenthesized company notes in lists have a tighter scope than the whole sentence.
            for item in re.finditer(rf'(?:^|[、，,；：\s])({NAME})[（(]([^（）()。]{{1,100}})[）)]',q):
                cmp = re.search(r'(?:对标|可比于)([\w·]{2,20})',item[2])
                if cmp and not negative.search(item[2]) and not theme_business.DISAVOWED.search(q) and not q.endswith(('？','?')):
                    comparisons.append(dict(issuer=item[1],target_phrase=cmp[1],line=line_no,quote=item[0].strip('、，,；： ')))
            found = list(dict.fromkeys(n for a,n in names.items() if a in q))
            prefix = re.match(rf'^[\s\d•●、.）)\-]*({NAME})(?:[（(][03689]\d{{5}}[）)])?[：:]', q)
            subject = names.get(prefix[1]) if prefix else None
            if prefix:
                if subject is None and re.fullmatch(r'[\u4e00-\u9fff]{2,4}(?:股份|电子|精密|科技|新材|药业)',prefix[1]):
                    subject = prefix[1]
                paragraph_owner = subject
            if subject is None and len(found)==1 and q.lstrip('•- ').startswith(found[0]): subject=found[0]
            if not found and not prefix: subject=paragraph_owner
            if tagged:
                subject = tagged['issuer']
            if not subject or not (ACTION.search(q) or any(a in q for a in ASPECTS)): continue
            idx=len(evidence)
            evidence.append(dict(issuer=subject, **ref))
            for axis in ASPECTS:
                if axis in q and paragraph_owner==subject: aspects[axis].setdefault(subject,idx)
            if topic and topic[1] in q and paragraph_owner==subject and re.search('主业|业务|主题|IP|猕猴|猴群',q):
                aspects[topic[1]].setdefault(subject,idx)
            # A comparison against a product or foreign benchmark is not necessarily an issuer edge.
            cue=re.search(r'(?:对标|可比于)([^，。；、！？）)\s]{1,32})',q)
            if cue and not negative.search(q) and not theme_business.DISAVOWED.search(q) and '（' not in q[:cue.start()] and '(' not in q[:cue.start()]:
                comparisons.append(dict(issuer=subject, target_phrase=cue[1], **ref))
    return dict(issuer_evidence=evidence, author_comparisons=comparisons, shared_axes=[dict(axis=a,kind='共同题材' if topic and a==topic[1] else '由分段归纳',issuer_evidence=refs) for a,refs in aspects.items() if len(refs)>=2],person_mentions=people,
                tagged_leads=leads, omitted_preview_lines=omitted)


def _receipt(article, offline):
    return dict(**{k:v for k,v in article.items() if k!='text'}, body_chars=len(article['text']),
                offline=offline, **extract(article))


def paste(root, text, *, model=None, offline=False, market='CN'):
    raw = text.encode('utf-8')
    if not text.strip() or len(raw) > PASTE_LIMIT or '\x00' in text:
        raise ValueError('paste must be nonempty UTF-8 text, at most 256 KiB, without NUL')
    digest = sha256(raw).hexdigest()
    if market not in theme_identity.MARKETS:
        raise ValueError('unsupported issuer market')
    key = 'paste:' + (market+':' if market!='CN' else '') + digest
    article = dict(article_id=key, source_kind='user_paste', url=None, title=None, author=None,
                   published_at_raw=None, text=text, tags=[], body_sha256=digest)
    if market!='CN': article['market']=market
    result = _receipt(article, True)
    record_store.replace(root, DATASET, key, 'user_paste', [(key, '', 'article', article)])
    directory=theme_identity.for_article(root,article)
    if model:
        result['semantic'] = theme_business.result(root, article, model, offline=offline, directory=directory)
    return theme_identity.publish(root, result, text,directory=directory)


def _key(ref):
    if re.fullmatch(r'paste:(?:(?:US|JP|KR):)?[0-9a-f]{64}',ref):
        return ref
    if re.fullmatch(r'https://www\.jiuyangongshe\.com/a/[a-z0-9]{1,64}',ref):
        return ref.rsplit('/',1)[-1]
    from .global_articles import canonical_url
    return 'url:'+sha256(canonical_url(ref).encode()).hexdigest()


def saved_article(root, ref):
    key = _key(ref)
    recs = record_store.query(root, DATASET, selector=key, key=key)['records']
    if len(recs) != 1:
        raise ValueError('article not in local snapshot')
    article = recs[0]['data']
    digest = sha256(article['text'].encode()).hexdigest()
    if ref.startswith('paste:'):
        market=article.get('market','CN')
        expected='paste:'+(market+':' if market!='CN' else '')+digest
        valid=ref==expected
    else:
        valid=_key(article['url'])==key
    if not valid or digest != article['body_sha256']:
        raise ValueError('article snapshot identity or digest mismatch')
    return article


def run(root, url, *, offline=False, model=None, market=None):
    from .theme_source import fetch_article
    from . import global_articles
    pasted = re.fullmatch(r'paste:(?:(?:US|JP|KR):)?[0-9a-f]{64}', url)
    if pasted and not offline:
        raise ValueError('use --offline to replay a paste ID')
    chinese=bool(re.fullmatch(r'https://www\.jiuyangongshe\.com/a/[a-z0-9]{1,64}', url))
    key=_key(url)
    source_market='CN' if chinese else (pasted and (url.split(':')[1] if url.count(':')==2 else 'CN')) or global_articles.market_for_url(url)
    if market is not None and market!=source_market:
        raise ValueError('market differs from article source or paste identity')
    if offline:
        article=saved_article(root, url)
    else:
        article=fetch_article(url) if chinese else global_articles.fetch_article(url)
    digest=sha256(article['text'].encode()).hexdigest()
    article['body_sha256']=digest
    if not chinese and not pasted: article['article_id']=key
    result = _receipt(article, offline)
    if not offline:
        record_store.replace(root,DATASET,key,url,[(key,(article['published_at_raw'] or '')[:10],'article',article)])
    directory=theme_identity.for_article(root,article)
    if model:
        result['semantic'] = theme_business.result(root, article, model, offline=offline,directory=directory)
    return theme_identity.publish(root, result, article['text'],directory=directory)
