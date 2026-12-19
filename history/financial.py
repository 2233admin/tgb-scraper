"""Bounded daily originals; directories and summaries are not documents."""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from shutil import disk_usage
from tempfile import NamedTemporaryFile

import httpx
import pymupdf

from backfill_cninfo import announcement_form

OPS = Path(__file__).resolve().parent.parent / 'data' / 'ops'
LIMIT = 16 * 1024 * 1024
RESERVE = 2 * 1024 ** 3
QUERY = 'https://www.cninfo.com.cn/new/hisAnnouncement/query'
STATIC = 'https://static.cninfo.com.cn/'
SCOPE = 'CNINFO first page (30); first two distinct eligible attachments in publisher order; no replacement.'


def _digest(data):
    if not data.startswith(b'%PDF-') or not data[-4096:].rstrip().endswith(b'%%EOF'):
        return None
    try:
        with pymupdf.open(stream=data, filetype='pdf') as doc:
            if doc.needs_pass or doc.is_repaired or not 0 < len(doc) <= 500:
                return None
            doc.load_page(len(doc) - 1)
    except (RuntimeError, ValueError):
        return None
    return sha256(data).hexdigest()


def _stored(path, expected):
    if path.is_file() and path.stat().st_size <= LIMIT and expected:
        return _digest(path.read_bytes()) == expected
    return False


def _original(client, url, folder, record):
    name, expected = record.get('file'), record.get('sha256')
    if name and Path(name).name == name and _stored(folder / name, expected):
        return str(folder / name), expected
    cache = OPS / 'mainland-history' / 'originals' / sha256(url.encode()).hexdigest()
    for path in sorted(cache.glob('*.pdf')):
        if (not expected or path.stem == expected) and _stored(path, path.stem):
            return str(path), path.stem
    if disk_usage(OPS).free < RESERVE + LIMIT:
        raise OSError('Financial PDF download withheld: 2 GiB free-space reserve')
    with client.stream('GET', url, follow_redirects=False) as response:
        response.raise_for_status()
        data = bytearray()
        for chunk in response.iter_bytes(65536):
            if len(data) + len(chunk) > LIMIT:
                return None
            data.extend(chunk)
    digest = _digest(bytes(data))
    if not digest or (expected and expected != digest):
        return None
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / f'{digest}.pdf'
    with NamedTemporaryFile(dir=cache, delete=False) as tmp:
        tmp.write(data)
    Path(tmp.name).replace(path)
    return str(path), digest


def _material(path, record):
    def compact(text):
        return re.sub(r'[^\w]', '', text).casefold()
    with pymupdf.open(path) as doc:
        cover = compact(doc[0].get_text())
    ticker = str(record.get('secCode') or '')
    issuer = compact(record.get('secName') or '')
    title = compact(record['announcementTitle'])
    identified = (bool(re.fullmatch('[0-9]{6}', ticker)) and ticker in cover) or (issuer and issuer in cover)
    return 'original_pdf' if identified and title and title in cover else 'reference_pdf'


def disclose(client, day) -> list[dict]:
    day = date.fromisoformat(str(day)).isoformat()
    folder = OPS / ('company-disclosures-' + day.replace('-', ''))
    receipt = folder / 'receipt.json'
    if receipt.is_file():
        source = json.loads(receipt.read_text(encoding='utf8'))
        if source.get('date') != day or source.get('publisher') != 'CNINFO':
            return []
        records = source['records']
    else:
        response = client.post(QUERY, data=announcement_form(day, day), follow_redirects=False,
                               headers={'X-Requested-With': 'XMLHttpRequest', 'Referer': 'https://www.cninfo.com.cn/'})
        response.raise_for_status()
        records = response.json()['announcements'] or []
    rows, seen = [], set()
    for r in records[:30]:
        key = str(r.get('announcementId', ''))
        title = r.get('announcementTitle')
        url = r.get('url') if receipt.is_file() else STATIC + str(r.get('adjunctUrl', ''))
        if not re.fullmatch(r'[0-9]+', key) or not title or key in seen:
            continue
        if not url or url.lower() != f'{STATIC}finalpage/{day}/{key}.pdf':
            continue
        stamp = r.get('announcementTime')
        if not isinstance(stamp, (float, int)) or not 0 <= stamp <= 4102444800000:
            continue
        if datetime.fromtimestamp(stamp / 1000, timezone(timedelta(hours=8))).date().isoformat() != day:
            continue
        seen.add(key)
        original = _original(client, url, folder, r)
        if original:
            rows.append(dict(key='cninfo-' + key, title=title, url=url, date=day, material=_material(original[0], r),
                             path=original[0], sha256=original[1], sample_scope=SCOPE))
        if len(seen) == 2:
            break
    return rows


def _reviewed_research(client, day) -> list[dict]:
    """Use reviewed weekly receipts, never infer PDF links from report directories."""
    day = date.fromisoformat(str(day))
    monday = day - timedelta(days=day.weekday())
    folder = OPS / f'research-originals-{monday:%Y%m%d}'
    receipt = folder / 'receipt.json'
    if not receipt.is_file():
        return []
    categories = {'个股': ('stock', 'company_research'), '行业': ('sector_thematic', 'sector_thematic'),
                  '策略': ('daily_market_view', 'daily_market_view')}
    rows, selected, blocked = [], set(), set()
    for r in json.loads(receipt.read_text(encoding='utf8'))['documents']:
        cat = r.get('category')
        if r.get('issue_date') != day.isoformat() or cat not in categories or cat in selected:
            continue
        url = r['original_url']
        if not re.fullmatch(r'https://(?:www\.chiefgroup\.com\.hk/financial/GetRecordFile\?fileNo=[0-9]+|research\.cyberquote\.com\.hk/page/htm/kc/researchnews/img/[\w.-]+\.pdf)', url):
            continue
        if not re.fullmatch('[0-9a-f]{64}', r.get('sha256', '')):
            continue
        selected.add(cat)
        host = httpx.URL(url).host
        if host in blocked and not _stored(folder / Path(r['path']).name, r['sha256']):
            continue
        try:
            original = _original(client, url, folder, dict(file=r['path'], sha256=r['sha256']))
        except httpx.HTTPError:
            blocked.add(host)
            continue
        if original:
            category, kind = categories[cat]
            rows.append(dict(key=r['id'], title=r['title'], url=url, date=day.isoformat(),
                             material='original_pdf', path=original[0], sha256=original[1],
                             filename=r['path'], publisher=r.get('publisher') or r.get('issuer'),
                             category=category, document_type=kind, native_section=r.get('native_section') or r.get('native_label'),
                             sample_scope='Reviewed weekly broker receipts only; first retained original per stock/industry/strategy bucket. No directory discovery.'))
    return rows


def research(client, day) -> list[dict]:
    day = date.fromisoformat(str(day)).isoformat()
    rows = _reviewed_research(client, day)
    if client is None:
        return rows
    for category, endpoint, qtype in [('industry', 'list', 1), ('strategy', 'jg', 2), ('stock', 'list', 0)]:
        params = dict(beginTime=day, endTime=day, pageNo=1, pageSize=1, qType=qtype)
        response = client.get(f'https://reportapi.eastmoney.com/report/{endpoint}', params=params, follow_redirects=False)
        response.raise_for_status()
        payload = response.json()
        records, hits = payload['data'], payload.get('hits')
        if not isinstance(records, list) or len(records) > 1 or (hits is not None and (
                type(hits) is not int or hits < 0 or bool(hits) != bool(records))):
            raise ValueError(f'Malformed Eastmoney {category} response for {day}')
        for r in records:
            if not isinstance(r, dict) or not isinstance(r.get('title'), str) or not r['title'].strip() or str(r.get('publishDate')).split(' ')[0] != day:
                raise ValueError(f'Invalid Eastmoney {category} result for {day}')
            source_id = r.get('infoCode') or r.get('id')
            fallback = [r['title'], r.get('orgName'), r.get('researcher'), r.get('publishDate')]
            identity = str(source_id) if source_id else sha256(json.dumps(fallback).encode()).hexdigest()
            rows.append(dict(key=f'eastmoney-{category}-{day}-{identity}', reported_hits=hits,
                             infoCode=r.get('infoCode'), source_id=str(source_id) if source_id else None,
                             date=day, title=r['title'], url=str(response.url), category=category,
                             material='directory_only', publisher=r.get('orgName'),
                             sample_scope='First directory result per category; PDF archival permission not established.'))
    return rows
