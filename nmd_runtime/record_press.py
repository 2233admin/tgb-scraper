"""Read local source receipts once, during explicit index construction only."""
from contextlib import closing
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3

from importlib.metadata import PackageNotFoundError, version
from .pdf_reader import pages
from .key_index import checked_rows
from .receipts import replay_on
from .sec_archive import ACCESSION, manifest

DATASETS = ('markets17', 'jin10-flash', 'jin10-detail', 'domestic-documents', 'domestic-originals', 'sec-filings')
MARKETS = {'cnstock-paper': 'history-markets-2018', 'fomc-2018': 'history-fomc-2018',
           'eastmoney-wire-102': 'history-newswire', 'mainland-press': 'mainland-history',
           'chinanews-stock': 'history-cnstockwire-2018', 'us-etf-orders': 'history-etf-orders-2018'}
DOMESTIC = dict.fromkeys(('company-disclosures', 'broker-research', 'state-documents'), 'mainland-history')
JIN = 'data/ops/jin10-mcp/state.sqlite3'


def _path(root, relative):
    path = root / relative
    if path.resolve() != path:
        raise ValueError(f'linked archive path: {relative}')
    return path


def _db(path):
    # Immutable archive snapshots only: never create WAL or shared-memory sidecars.
    for suffix in ('-wal', '-journal'):
        sidecar = Path(str(path) + suffix)
        if sidecar.is_symlink() or (sidecar.exists() and sidecar.stat().st_size):
            raise ValueError(f'archive requires a checkpoint: {path.name}')
    db = sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA trusted_schema=OFF')
    return closing(db)


def _day(stamp):
    return date.fromisoformat(stamp[:10]).isoformat() if stamp else ''


def _history(dataset, root, selector):
    market = dataset == 'markets17'
    seen = set()
    for lane, folder in (MARKETS if market else DOMESTIC).items():
        category = {'company-disclosures': 'announcement', 'state-documents': 'policy'}.get(lane)
        if selector and selector not in (lane, category) and not (lane == 'broker-research' and selector in ('industry', 'strategy')):
            continue
        relative = f'data/ops/{folder}/job.sqlite3'
        path = _path(root, relative)
        if not path.is_file():
            raise FileNotFoundError(relative)
        sql = "SELECT day,batch,n FROM units WHERE state='captured' AND source=?"
        if market:
            sql += " AND day BETWEEN '2018-01-01' AND '2018-12-31'"
        with _db(path) as db:
            for day, batch, n in db.execute(sql + ' ORDER BY day', (lane,)):
                receipt = replay_on(db, batch)
                for i, row in enumerate(checked_rows(receipt, lane, day, n)):
                    if lane == 'mainland-press' and row.get('section') != '财经':
                        continue
                    label = category or lane
                    if lane == 'broker-research':
                        label = row.get('category')
                        if label not in ('industry', 'strategy') or selector not in (None, '', lane, label):
                            continue
                    namespace = 'chinanews' if lane in ('mainland-press', 'chinanews-stock') else lane
                    key = namespace + ':' + row['key']
                    if key in seen:
                        continue
                    seen.add(key)
                    fields = ('key','title','url','material','publisher','section','category','event_brief','venue','fund',
                              'published_at','use_status','rights_url','decision','target_low_pct','target_high_pct')
                    data = {k: row[k] for k in fields if k in row}
                    if row['material'] in ('full_text', 'wire_flash') and row.get('text'):
                        data['text'] = row['text']
                        if row.get('text_sha256') and sha256(data['text'].encode()).hexdigest() != row['text_sha256']:
                            raise ValueError('history text digest mismatch')
                    yield key, _day(day), label, dict(data, source=lane, origin=f'{relative}#batch={batch}&ordinal={i}',
                                                       sha256=receipt['sha256'], captured_at=receipt['captured_at'])


def _payload(text, digest):
    if sha256(text.encode()).hexdigest() != digest:
        raise ValueError('Jin10 receipt digest mismatch')
    return json.loads(text)['data']


def _jin(dataset, root, selector):
    path = _path(root, JIN)
    if not path.is_file():
        raise FileNotFoundError(JIN)
    with _db(path) as db:
        if dataset == 'jin10-flash':
            sql = "SELECT id,payload,sha256,observed_at FROM receipts WHERE tool='list_flash'"
            params = ()
            if selector:
                sql += ' AND cast(id as text)=?'
                params = (str(selector),)
            for rid, text, digest, at in db.execute(sql + ' ORDER BY id', params):
                for i, item in enumerate(_payload(text, digest)['items']):
                    if not re.fullmatch(r'https://flash\.jin10\.com/detail/[0-9]+', item['url']):
                        raise ValueError('unexpected flash URL')
                    yield f'{rid}:{i}', _day(item['time']), dataset, dict(text=item['content'], url=item['url'],
                        published_at=item['time'], material='wire_flash', observed_at=at, sha256=digest,
                        origin=f'{JIN}#receipts:{rid}&ordinal={i}')
            return
        for review in sorted(path.parent.glob('news-detail-review-*.json')):
            relative = review.relative_to(root).as_posix()
            raw = _path(root, relative).read_bytes()
            if review.stem != 'news-detail-review-' + sha256(raw).hexdigest():
                raise ValueError('review digest mismatch')
            report = json.loads(raw)
            list_id = report['list_receipt']
            page = db.execute("SELECT payload,sha256 FROM receipts WHERE id=? AND tool='list_news'", (list_id,)).fetchone()
            if not page or page['sha256'] != report['list_sha256']:
                raise ValueError('review list mismatch')
            ids = {str(it['id']) for it in _payload(*page)['items']}
            for entry in report['items']:
                rid, key = entry['detail_receipt'], entry['id']
                if selector and str(selector) != str(rid):
                    continue
                hit = db.execute("SELECT args,payload,sha256,observed_at FROM receipts WHERE id=? AND tool='get_news'", (rid,)).fetchone()
                if not hit or key not in ids or hit['sha256'] != entry['sha256'] or str(json.loads(hit['args'])['id']) != key:
                    raise ValueError('review detail mismatch')
                item = _payload(hit['payload'], hit['sha256'])
                if str(item['id']) != key or item['url'] != f'https://xnews.jin10.com/details/{key}':
                    raise ValueError('detail identity mismatch')
                yield str(rid), _day(item['time']), dataset, dict(id=key, title=item['title'], url=item['url'],
                    published_at=item['time'], material='reference', form=entry['form'], characters=entry['characters'],
                    use_status='restricted_detail_metadata_only', review=relative, list_receipt=list_id,
                    observed_at=hit['observed_at'], sha256=hit['sha256'], origin=f'{JIN}#receipts:{rid}')


def _sec(root, selector):
    base = _path(root, 'data/ops/sec-filings')
    if not base.is_dir():
        raise FileNotFoundError(base)
    for directory in sorted(base.iterdir()):
        key = directory.name
        if not ACCESSION.fullmatch(key) or selector and selector != key:
            continue
        relative = f'data/ops/sec-filings/{key}/manifest.json'
        if not _path(root, relative).is_file():
            raise FileNotFoundError(relative)
        stored = manifest(key, base)
        data = {k: stored[k] for k in ('accession','cik','issuer','form','filing_date','observed_at','index_url','index_sha256') if k in stored}
        data['documents'] = []
        for item in stored['documents']:
            doc = {k: item[k] for k in ('name','url','type','role','status','sha256','bytes','text_file','text_sha256','characters') if k in item}
            data['documents'].append(doc)
            if doc.get('status') != 'captured' or not doc.get('text_file'):
                continue
            name = doc['text_file']
            if not re.fullmatch(r'[0-9]+\.txt', name):
                raise ValueError('invalid SEC text filename')
            path = _path(root, directory.relative_to(root) / name)
            if not path.is_file():
                raise FileNotFoundError(path)
            raw = path.read_bytes()
            if sha256(raw).hexdigest() != doc['text_sha256']:
                raise ValueError('SEC text digest mismatch')
            doc.update(text=raw.decode('utf-8'), text_status='verified')
        yield key, _day(data['filing_date']), 'sec-filings', dict(data, origin=relative, material='manifest')


def _originals(root, selector):
    try:
        extract_pdf = version('pypdf') == '7.3.1'
    except PackageNotFoundError:
        extract_pdf = False
    batches = ('research-originals-20191118', 'research-originals-20191125',
               'company-disclosures-20191204', 'company-disclosures-20191205')
    for batch in batches:
        if selector and selector != batch:
            continue
        relative = f'data/ops/{batch}/receipt.json'
        receipt = json.loads(_path(root, relative).read_bytes())
        research = batch.startswith('research-')
        for i, r in enumerate(receipt['documents' if research else 'records']):
            if research:
                label = {'策略':'strategy', '行业':'industry'}.get(r['category'])
                if not label:
                    continue
                day, key, title, url = r['issue_date'], r['id'], r['title'], r['original_url']
                name = r['path']
            else:
                day, key, title, url = receipt['date'], str(r['announcementId']), r['announcementTitle'], r['url']
                if receipt['publisher'] != 'CNINFO' or url.lower() != f'https://static.cninfo.com.cn/finalpage/{day}/{key}.pdf':
                    raise ValueError('CNINFO receipt identity mismatch')
                name, label = r.get('file'), 'announcement'
            data = dict(title=title, url=url, origin=f'{relative}#ordinal={i}', material='reference')
            if name:
                if not re.fullmatch(r'[^/\\:]+\.pdf', name, re.I):
                    raise ValueError('invalid original filename')
                pdf = _path(root, Path(relative).parent / name)
                content = pdf.read_bytes()
                if not content.startswith(b'%PDF-') or sha256(content).hexdigest() != r['sha256']:
                    raise ValueError('original PDF mismatch')
                data.update(material='verified_pdf', pdf=pdf.relative_to(root).as_posix(), sha256=r['sha256'])
                data['text_status'] = 'requires_pinned_pdf_reader'
                if extract_pdf:
                    try:
                        extracted = pages(content)
                    except ValueError:
                        data['text_status'] = 'unreadable_text_layer'
                    else:
                        data.update(text_status='extracted', text='\n\n'.join(extracted), pages=len(extracted))
                if r.get('first_page_excerpt'):
                    data['first_page_excerpt'] = r['first_page_excerpt']
            yield f'{batch}:{key}', _day(day), label, data
    if not selector or selector == 'gazette':
        relative = 'data/news-roll/cn-gazette-2026-32-official-texts.jsonl'
        with _path(root, relative).open(encoding='utf-8-sig') as f:
            for i, line in enumerate(f, 1):
                r = json.loads(line)
                if not r['text'].strip() or not r['url'].startswith('https://www.gov.cn/gongbao/'):
                    raise ValueError('invalid gazette document')
                data = {k: r[k] for k in ('title','issuer','text','url','effective_on') if k in r}
                yield r['url'], _day(r['document_date']), 'policy', dict(data, material='full_text', origin=f'{relative}:{i}')


def rows(dataset, root, selector=None):
    """Stream once during index construction, never during a lookup. Selectors are exact."""
    root = Path(root).resolve(strict=True)
    if dataset in ('markets17', 'domestic-documents'):
        yield from _history(dataset, root, selector)
    elif dataset in ('jin10-flash', 'jin10-detail'):
        yield from _jin(dataset, root, selector)
    elif dataset == 'domestic-originals':
        yield from _originals(root, selector)
    elif dataset == 'sec-filings':
        yield from _sec(root, selector)
    else:
        raise ValueError(f'unknown press dataset: {dataset}')
