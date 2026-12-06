"""Bounded, single-attempt CNINFO downloads with content-addressed evidence."""
from contextlib import closing
from copy import deepcopy
from datetime import date, datetime, timezone
from hashlib import sha256
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from time import monotonic

import httpx

_QUERY = 'https://www.cninfo.com.cn/new/hisAnnouncement/query'
_PDF = re.compile(r'https://static\.cninfo\.com\.cn/finalpage/([0-9]{4}-[0-9]{2}-[0-9]{2})/[0-9]+\.(?i:pdf)')


def _store(root, name, data):
    root.mkdir(parents=True, exist_ok=True)
    dest = root / name

    def verify_existing():
        if dest.is_symlink() or not dest.is_file() or dest.stat().st_size != len(data) or dest.read_bytes() != data:
            raise OSError(f'Conflicting evidence artifact: {dest}')

    if dest.exists():
        verify_existing()
        return
    tmp = NamedTemporaryFile(dir=root, delete=False)
    try:
        with tmp:
            tmp.write(data)
        try:
            os.link(tmp.name, dest)
        except FileExistsError:
            verify_existing()
    finally:
        os.unlink(tmp.name)


def fetch(client, method, url, *, form=None, root, steps) -> bytes:
    """Return raw response bytes. On failure inspect steps[-1]; path is relative to root."""
    step = dict(method=method, url=url, form=deepcopy(form), status=None,
                fetched_at=None, sha256=None, path=None, bytes=None)
    steps.append(step)
    deadline = monotonic() + 30
    try:
        pdf = method == 'GET' and _PDF.fullmatch(url)
        if pdf and form is None:
            date.fromisoformat(pdf[1])
            limit = 4 << 20
        elif method == 'POST' and url == _QUERY:
            limit = 1 << 20
        else:
            raise ValueError('Request outside CNINFO evidence allowlist')
        request = httpx.Request(method, url, data=form, headers={
            'User-Agent': f'cninfo-evidence/1.0 python-httpx/{httpx.__version__}',
            'Accept-Encoding': 'identity',
        }, extensions={'timeout': httpx.Timeout(5).as_dict()})

        def check_time():
            if monotonic() >= deadline:
                raise httpx.TimeoutException('CNINFO download deadline exceeded', request=request)

        check_time()
        with closing(client.send(request, stream=True, auth=None, follow_redirects=False)) as response:
            step['status'] = response.status_code
            check_time()
            if response.status_code != 200:
                raise httpx.HTTPStatusError(f'Expected 200, received {response.status_code}',
                                            request=request, response=response)
            if response.headers.get('content-encoding', 'identity').strip().lower() != 'identity':
                raise ValueError('Only identity content encoding is supported')
            buffer = bytearray()
            chunks = (response.content,) if response.is_stream_consumed else response.iter_raw()
            for chunk in chunks:
                check_time()
                if len(chunk) > limit - len(buffer):
                    raise ValueError(f'CNINFO response exceeds {limit} bytes')
                buffer.extend(chunk)
            check_time()
            body = bytes(buffer)
        digest = sha256(body).hexdigest()
        step.update(sha256=digest, bytes=len(body))
        suffix = '.json' if not pdf else '.pdf' if body.startswith(b'%PDF-') else '.bin'
        name = digest + suffix
        _store(Path(root), name, body)
        step['path'] = name
        if suffix == '.bin':
            raise ValueError('Expected PDF signature; retained raw evidence instead')
        return body
    finally:
        step['fetched_at'] = datetime.now(timezone.utc).isoformat()
