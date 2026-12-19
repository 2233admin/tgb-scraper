"""Capture one recent EDGAR 8-K. Never follow links embedded in issuer documents."""
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import time
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx
from lxml import html

from sec.archive import ROOT, ACCESSION
LIMIT = 12 << 20


def select_filing(data, cik, today):
    if int(data['cik']) != int(cik):
        raise ValueError('SEC submissions issuer mismatch')
    recent = data['filings']['recent']
    keys = ('form', 'filingDate', 'accessionNumber', 'primaryDocument')
    rows = zip(*(recent[key] for key in keys), strict=True)
    eligible = [(day, acc, primary) for form, day, acc, primary in rows if form == '8-K'
                and 0 <= (today - date.fromisoformat(day)).days <= 30]
    if not eligible:
        raise ValueError('no unamended 8-K filed in the last 30 days')
    day, acc, primary = max(eligible)
    if not ACCESSION.fullmatch(acc):
        raise ValueError('invalid SEC accession')
    return day, acc, primary


def index_documents(raw, base, accession, primary):
    doc = html.fromstring(raw)
    if accession not in doc.xpath('string(//title)'):
        raise ValueError('wrong SEC filing index')
    tables = doc.xpath('//table[@summary="Document Format Files" or @summary="Data Files"]')
    docs = []
    for tr in (row for table in tables for row in table.xpath('.//tr[td]')):
        cells = tr.xpath('./td')
        if len(cells) != 5:
            raise ValueError('unexpected filing index columns')
        links = cells[2].xpath('.//a[@href]')
        if len(links) != 1:
            raise ValueError('filing index document link missing or ambiguous')
        name = links[0].text_content().strip()
        if not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,199}', name):
            raise ValueError('unexpected SEC archive filename')
        url = urljoin(base, links[0].get('href'))
        parsed = urlsplit(url)
        if parsed.netloc == 'www.sec.gov' and parsed.path in ('/ix', '/ixviewer/doc/action'):
            target, = parse_qs(parsed.query)['doc']
            url = urljoin('https://www.sec.gov/', target)
        if url != base + name:
            raise ValueError('document outside selected accession')
        kind = cells[3].text_content().strip()
        role = ('primary' if kind == '8-K' else 'exhibit' if kind.startswith('EX-') and
                not kind.startswith(('EX-101.', 'EX-104')) else 'other')
        docs.append(dict(name=name, url=url, type=kind, role=role, status='listed_only'))
    if [d['name'] for d in docs if d['role']=='primary'] != [primary]:
        raise ValueError('primary document disagrees with SEC submissions')
    if len({d['name'] for d in docs}) != len(docs):
        raise ValueError('duplicate document name in index')
    return docs


def unpack_html(raw, document):
    if not raw.lstrip().startswith(b'<DOCUMENT>'):
        return raw
    header, separator, payload = raw.partition(b'<TEXT>')
    end = re.search(br'</TEXT>\s*</DOCUMENT>\s*$', payload)
    if not separator or not end:
        raise ValueError('incomplete EDGAR document envelope')
    for tag, value in [('TYPE', document['type']), ('FILENAME', document['name'])]:
        fields = re.findall(b'(?m)^<' + tag.encode() + br'>([^\r\n]+)', header)
        if fields != [value.encode('ascii')]:
            raise ValueError('EDGAR document envelope disagrees with filing index')
    return payload[:end.start()].strip()


def html_text(raw):
    if not re.search(br'</html\s*>\s*$', raw, re.I):
        raise ValueError('missing end of HTML document')
    doc = html.fromstring(raw)
    for node in doc.xpath('//script|//style|//head|//*[name()="ix:header"]|//*[@hidden]'):
        node.drop_tree()
    body = doc.find('body')
    if body is None:
        raise ValueError('missing HTML body')
    lines = [' '.join(t.split()) for t in body.itertext() if t.strip()]
    if not lines:
        raise ValueError('empty HTML body')
    return '\n'.join(lines)+'\n'


def store(folder, name, data):
    (folder / name).write_bytes(data)
    return sha256(data).hexdigest()


def capture(cik, root, get, *, today=None):
    if not re.fullmatch(r'[0-9]{1,10}', cik) or int(cik) == 0:
        raise ValueError('expected a numeric issuer CIK')
    sub_url = f'https://data.sec.gov/submissions/CIK{int(cik):010}.json'
    data = json.loads(get(sub_url))
    day, acc, primary = select_filing(data, cik, today or date.today())
    dest = root / acc
    if dest.exists():
        raise FileExistsError(f'filing already captured, not overwritten: {dest}')
    base = f'https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace("-", "")}/'
    index_url = f'{base}{acc}-index.htm'
    index = get(index_url)
    docs = index_documents(index, base, acc, primary)
    selected = [d for d in docs if d['role'] != 'other']
    if len(selected) > 12:
        raise ValueError('single-filing document budget exceeded')
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root) as tmp:
        folder = Path(tmp) / acc
        folder.mkdir()
        index_hash = store(folder, 'index.raw', index)
        total = 0
        for i, d in enumerate(selected, 1):
            suffix = Path(d['name']).suffix.lower()
            if suffix not in ('.htm','.html','.pdf','.txt'):
                if d['role']=='primary':
                    raise ValueError('unsupported primary document format')
                d['reason'] = 'unsupported exhibit format'
                continue
            raw = get(d['url'])
            total += len(raw)
            if total > 32 << 20:
                raise ValueError('single-filing byte budget exceeded')
            raw_file = f'{i:02}.raw'
            digest = store(folder, raw_file, raw)
            if suffix == '.pdf':
                from cninfo.pdf import extract_pdf
                text = extract_pdf(folder / raw_file)
            elif suffix == '.txt':
                text = raw.decode('utf-8-sig')
            else:
                text = html_text(unpack_html(raw, d))
            if not text.strip():
                raise ValueError('no document text')
            text_file = f'{i:02}.txt'
            d.update(status='captured', raw_file=raw_file, sha256=digest, bytes=len(raw), text_file=text_file,
                     text_sha256=store(folder, text_file, text.encode('utf8')), characters=len(text))
        manifest = dict(cik=str(int(cik)), issuer=data['name'], form='8-K', accession=acc, filing_date=day,
                        observed_at=datetime.now(timezone.utc).isoformat(), submissions_url=sub_url,
                        index_url=index_url, index_sha256=index_hash, documents=docs)
        (folder/'manifest.json').write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf8')
        folder.rename(dest)
    return dest


def run(cik):
    agent = os.environ.get('SEC_USER_AGENT') or 'cn-corpus-kit/1.0 (single-filing research reader)'
    with httpx.Client(headers={'User-Agent':agent}, timeout=20, follow_redirects=False) as client:
        def get(url):
            time.sleep(.3)
            with client.stream('GET',url) as r:
                r.raise_for_status()
                data = bytearray()
                for chunk in r.iter_bytes(65536):
                    if len(data)+len(chunk)>LIMIT:
                        raise ValueError('SEC response exceeds 12 MiB')
                    data.extend(chunk)
                return bytes(data)
        return capture(cik, ROOT, get)
