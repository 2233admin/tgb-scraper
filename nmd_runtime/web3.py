"""Independent Web3 sources: bounded news, project releases and cited definitions."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import re
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

from . import history_download, record_store

DATASET = 'web3-sources'
RAW = 'https://raw.githubusercontent.com/'
ETH = RAW + 'ethereum/ethereum-org-website/dev/public/content/translations/zh/'
# slug, heading anchor and explicit aliases for offline concept questions
DOCS = {
    'web3': ('web3', 'what-is-web3', 'Web3'),
    'pos': ('developers/docs/consensus-mechanisms/pos', 'what-is-pos', '权益证明 PoS 质押'),
    'gas': ('developers/docs/gas', 'what-is-gas', 'Gas 手续费'),
    'contracts': ('developers/docs/smart-contracts', 'what-is-a-smart-contract', '智能合约'),
    'rollups': ('developers/docs/scaling/zk-rollups', 'what-are-zk-rollups', '零知识卷叠 ZK-rollup'),
    'defi': ('defi', 'what-is-defi', '去中心化金融 DeFi'),
}
URLS = {k: ETH + slug + '/index.md' for k, (slug, _, _) in DOCS.items()}
URLS.update({
    'panews': 'https://www.panewslab.com/rss.xml?type=NEWS&lang=zh',
    'ef-blog': 'https://blog.ethereum.org/en/feed.xml',
    'fisco-releases': 'https://api.github.com/repos/FISCO-BCOS/FISCO-BCOS/releases?per_page=5',
    'fisco-doc': RAW + 'FISCO-BCOS/FISCO-BCOS-DOC/master/docs/introduction.md',
    'bitcoin': RAW + 'bitcoin-dot-org/developer.bitcoin.org/master/devguide/block_chain.rst',
})


def fetch(url):
    return history_download._get(url, {urlsplit(url).netloc})


def entry(kind, source, title, url, *, stamp=None, excerpt='', terms='', region='global'):
    return dict(kind=kind, source=source, title=title, url=url, source_time=stamp,
                excerpt=excerpt, terms=terms, region=region)


def reference(key, text):
    if key in DOCS:
        slug, anchor, terms = DOCS[key]
        header = re.match(r'^---\r?\n(.*?)\r?\n---\r?\n', text, re.S)
        title = re.search(r'^title: "([^"\n]+)"$', header[1], re.M) if header else None
        section = re.search(r'^#{1,6} [^\n]+\{#' + re.escape(anchor) + r'\}\s*\n(.+?)(?=\n#|\n<|\Z)', text, re.M | re.S) if '{#'+anchor+'}' in text else None
        if not title or not section or 'lang: zh' not in header[1]:
            raise ValueError('protocol document or definition section changed')
        excerpt = section[1].strip().split('\n\n')[:3 if key == 'gas' else 1]
        excerpt = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', ' '.join(excerpt)).replace('**','')
        return entry('reference', 'ethereum.org', title[1], f'https://ethereum.org/zh/{slug}/#{anchor}', excerpt=excerpt[:700], terms='Ethereum 以太坊 '+terms)
    if key == 'bitcoin':
        paragraphs = [p for p in text.split('\n\n') if p.startswith('Because each output of a particular transaction')]
        if not text.startswith('Block Chain') or len(paragraphs) != 1:
            raise ValueError('Bitcoin UTXO definition changed')
        return entry('reference', 'Bitcoin Developer Guide', 'Bitcoin UTXO（未花费交易输出）', 'https://developer.bitcoin.org/devguide/block_chain.html', excerpt=re.sub(r':term:`([^<`]+?)(?:\s*<[^>]+>)?`', r'\1', paragraphs[0]), terms='比特币 双花 UTXO')
    p = next((p for p in text.splitlines() if p.startswith('FISCO BCOS') and '联盟链' in p), None)
    if not p:
        raise ValueError('FISCO introduction changed')
    return entry('reference', 'FISCO BCOS', 'FISCO BCOS 平台介绍', URLS[key], excerpt=p[:700], terms='联盟链', region='china')


def events(key, raw):
    if key == 'fisco-releases':
        records = json.loads(raw)
        if not isinstance(records, list):
            raise ValueError('invalid release list')
        for row in records[:5]:
            if row['draft'] or row['prerelease']:
                continue
            tag = row['tag_name']
            if not re.fullmatch(r'[\w.-]+', tag) or row['html_url'] != 'https://github.com/FISCO-BCOS/FISCO-BCOS/releases/tag/'+tag:
                raise ValueError('unexpected release identity')
            stamp = datetime.fromisoformat(row['published_at'])
            if stamp.tzinfo is None:
                raise ValueError('release time lacks timezone')
            yield entry('release', 'FISCO BCOS', 'FISCO BCOS '+tag, row['html_url'], stamp=stamp.isoformat(), region='china', terms='联盟链 软件版本')
        return
    if b'<!DOCTYPE' in raw.upper():
        raise ValueError('unexpected RSS DTD')
    root = ET.fromstring(raw.decode('utf-8-sig'))
    channel, path = ('PANews RSS', 'https://www.panewslab.com/zh/articles/') if key=='panews' else ('Ethereum Foundation Blog','https://blog.ethereum.org/')
    if root.tag!='rss' or root.findtext('channel/title')!=channel:
        raise ValueError('unexpected RSS publisher')
    for item in root.findall('channel/item')[:25]:
        title, url = (item.findtext('title') or '').strip(), item.findtext('link') or ''
        if not title or not url.startswith(path) or len(url)==len(path):
            raise ValueError('unexpected news title or original URL')
        stamp = parsedate_to_datetime(item.findtext('pubDate') or '')
        if not stamp.tzinfo:
            raise ValueError('undated RSS item')
        yield entry('industry' if key=='panews' else 'announcement', channel, title, url, stamp=stamp.isoformat())


def sync(root, sources=None):
    receipts = []
    for key in sources or URLS:
        url = URLS[key]
        try:
            raw = fetch(url)
            rows = list(events(key, raw)) if key in ('panews','ef-blog','fisco-releases') else [reference(key, raw.decode('utf-8-sig'))]
            seen = datetime.now(timezone.utc).isoformat(timespec='seconds')
            for row in rows:
                row.update(observed_at=seen, source_url=url)
            record_store.replace(root, DATASET, key, url, [(r['url'], (r['source_time'] or '')[:10], r['title'], r) for r in rows])
            receipts.append(dict(source=key, ok=True, rows=len(rows)))
        except (KeyError, ValueError, OSError, TypeError, ET.ParseError) as exc:
            receipts.append(dict(source=key, ok=False, error=str(exc)))
    return dict(ok=all(r['ok'] for r in receipts), sources=receipts)


def search(root, term, *, region=None, kind=None, limit=25):
    if not 1 <= limit <= 100:
        raise ValueError('limit must be 1..100')
    items = []
    for scope in record_store.list_scopes(root, DATASET):
        result = record_store.query(root, DATASET, selector=scope['selector'], words=term or None, limit=100)
        items.extend(r['data'] for r in result['records'] if (region is None or r['data']['region']==region) and (kind is None or r['data']['kind']==kind))
    items.sort(key=lambda r: r['source_time'] or '', reverse=True)
    return dict(items=items[:limit], matched=len(items))


def dialog(root, question):
    query = question.strip().rstrip('?？。').strip()
    match = re.fullmatch(r'(?:查|看)?本地\s*Web3(?:[：:]\s*(.+))?', query, re.I)
    if match:
        result = search(root, match[1] or '')
    else:
        concept = re.fullmatch(r'(?:什么是\s*(.+?)|(.+?)\s*是什么)', query, re.I)
        if not concept:
            return None
        word = (concept[1] or concept[2]).strip()
        aliases = {w.casefold() for _, _, tags in DOCS.values() for w in tags.split()} | {'utxo','联盟链'}
        if word.casefold() not in aliases:
            return None
        result = search(root, word, kind='reference')
    lines = [f"[{r['kind']}] {r['source']} | {r['source_time'] or '参考文档'} | {r['title']}\n{r['excerpt']} {r['url']}" for r in result['items']]
    return dict(domain='web3',status='ok',message='\n'.join(lines) or '本地快照无匹配，未联网。',**result)
