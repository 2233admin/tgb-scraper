"""Fetch one current document and return a compact material receipt by default."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
from urllib.parse import urlencode, urlsplit

from . import filing_docs, pdf_reader, policy_docs, research_docs

MIB = 1024 * 1024
HOSTS = {'www.cninfo.com.cn', 'static.cninfo.com.cn', 'www.gov.cn',
         'reportapi.eastmoney.com', 'data.eastmoney.com', 'pdf.dfcfw.com'}
HOSTS.add('query.sse.com.cn')


class Fetch:
    def __init__(self):
        self.requests = 0
        self.bytes = 0

    def __call__(self, url, *, form=None, limit=MIB):
        parts = urlsplit(url)
        if parts.scheme != 'https' or parts.netloc not in HOSTS or parts.fragment:
            raise ValueError('unapproved document URL')
        if form is not None and url != 'https://www.cninfo.com.cn/new/hisAnnouncement/query':
            raise ValueError('unsupported document query')
        budget = min(limit, pdf_reader.MAX_BYTES, 16*MIB-self.bytes)
        if self.requests >= 3 or budget <= 0:
            raise ValueError('current document request budget exhausted')
        self.requests += 1
        headers = {'User-Agent': 'news-and-market-data/0.1 (current document reader)', 'Accept-Encoding':'identity'}
        if parts.hostname=='query.sse.com.cn':
            headers['Referer']='https://www.sse.com.cn/'
        body = None
        if form is not None:
            body = urlencode(form).encode('ascii')
            headers['Content-Type'] = 'application/x-www-form-urlencoded'
        try:
            with closing(HTTPSConnection(parts.hostname, timeout=15)) as conn:
                conn.request('POST' if body is not None else 'GET', parts.path + ('?'+parts.query if parts.query else ''), body, headers)
                with conn.getresponse() as reply:
                    if reply.status != 200:
                        raise ValueError(f'{parts.hostname}: HTTP {reply.status}')
                    expected = reply.length
                    if expected is not None and expected > budget:
                        raise ValueError(f'{parts.hostname}: response exceeds byte budget')
                    raw = reply.read(budget+1)
                    self.bytes += len(raw)
                    if len(raw) > budget or (expected is not None and len(raw) != expected):
                        raise ValueError(f'{parts.hostname}: incomplete or oversized response')
                    return raw
        except HTTPException as exc:
            raise ValueError(f'{parts.hostname}: invalid HTTP response') from exc


def collect(kind, *, include_text=False):
    fetch = Fetch()
    if kind == 'announcement':
        row = filing_docs.collect(fetch, pdf_reader.pages)
    elif kind == 'policy':
        row = policy_docs.collect(fetch)
    elif kind in ('industry','strategy'):
        row = research_docs.collect(kind, fetch, pdf_reader.pages)
    else:
        raise ValueError('unknown document selection')
    text = row.pop('text', None)
    if row['status'] == 'full_text':
        if not isinstance(text, str) or not text.strip():
            raise ValueError('missing verified document body')
        row.update(characters=len(text), text_sha256=sha256(text.encode()).hexdigest())
        if include_text:
            row['text'] = text
    elif row['status'] != 'directory_only' or not row.get('reason') or text:
        raise ValueError('invalid directory-only document result')
    return dict(row, kind=kind, use_status='reference_cache_only', requests=fetch.requests,
                bytes_received=fetch.bytes, fetched_at=datetime.now(timezone.utc).isoformat(timespec='seconds'))
