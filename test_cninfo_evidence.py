from datetime import datetime, timedelta
from hashlib import sha256

import httpx
import pytest

import cninfo_evidence as evidence

INDEX = 'https://www.cninfo.com.cn/new/hisAnnouncement/query'
PDF = 'https://static.cninfo.com.cn/finalpage/2024-02-29/001.PdF'


@pytest.mark.parametrize('method,url,body,suffix', [
    ('POST', INDEX, b'{ }\n', '.json'), ('GET', PDF, b'%PDF-1.5\n', '.pdf'),
])
def test_capture(tmp_path, method, url, body, suffix):
    steps = []
    form = {'word': 'a b'} if method == 'POST' else None

    def serve(req):
        assert steps[-1]['status'] is None
        assert steps[-1]['form'] == form
        assert str(req.url) == url and req.method == method
        assert req.content == (b'word=a+b' if form else b'')
        assert 'cookie' not in req.headers and 'authorization' not in req.headers
        assert req.headers['user-agent'] != 'unwanted'
        assert req.headers['accept-encoding'] == 'identity'
        assert all(0 < t <= 30 for t in req.extensions['timeout'].values())
        return httpx.Response(200, content=body)

    with httpx.Client(transport=httpx.MockTransport(serve), auth=('u', 'p'),
                      cookies={'sid': 'secret'}, headers={'user-agent': 'unwanted'}) as client:
        for _ in range(2):
            assert evidence.fetch(client, method, url, form=form, root=tmp_path, steps=steps) == body
    digest = sha256(body).hexdigest()
    for step in steps:
        assert step['status'] == 200 and step['sha256'] == digest
        assert step['bytes'] == len(body)
        assert datetime.fromisoformat(step['fetched_at']).utcoffset() == timedelta(0)
        path = tmp_path / step['path']
        assert path.name == digest + suffix and path.read_bytes() == body
    assert len(list(tmp_path.iterdir())) == 1


@pytest.mark.parametrize('method,url', [('GET', INDEX), ('POST', PDF), ('GET', PDF+'?x'),
    ('GET', PDF.replace('static.', 'static.evil.')), ('GET', PDF.replace('https:', 'http:'))])
def test_refused_before_transport(tmp_path, method, url):
    steps = []
    with httpx.Client(transport=httpx.MockTransport(lambda req: pytest.fail('unexpected send'))) as client:
        with pytest.raises(ValueError):
            evidence.fetch(client, method, url, root=tmp_path, steps=steps)
    assert steps[0]['status'] is None and steps[0]['fetched_at']


@pytest.mark.parametrize('status', [201, 302, 403])
def test_non_200_never_retried_or_followed(tmp_path, status):
    calls = []
    def serve(req):
        calls.append(str(req.url))
        return httpx.Response(status, headers={'location': 'https://example.org/'})
    steps = []
    with httpx.Client(transport=httpx.MockTransport(serve), follow_redirects=True) as client:
        with pytest.raises(httpx.HTTPStatusError):
            evidence.fetch(client, 'POST', INDEX, root=tmp_path, steps=steps)
    assert calls == [INDEX] and steps[0]['status'] == status


@pytest.mark.parametrize('method,url,limit', [('POST', INDEX, 2**20), ('GET', PDF, 4*2**20)])
@pytest.mark.parametrize('extra', [0, 1])
def test_stream_limit(tmp_path, method, url, limit, extra):
    first = b'%PDF-' + b' ' * (limit-5)
    def serve(req):
        return httpx.Response(200, stream=iter_stream([first, b'x' * extra]))
    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        if extra:
            with pytest.raises(ValueError):
                evidence.fetch(client, method, url, root=tmp_path, steps=[])
            assert not list(tmp_path.iterdir())
        else:
            assert evidence.fetch(client, method, url, root=tmp_path, steps=[]) == first


class iter_stream(httpx.SyncByteStream):
    def __init__(self, chunks):
        self.chunks = chunks

    def __iter__(self):
        return iter(self.chunks)


def test_encoding_refused_without_reading(tmp_path):
    def chunks():
        pytest.fail('encoded body was read')
        yield b''
    def serve(req):
        return httpx.Response(200, headers={'content-encoding': 'gzip'}, stream=iter_stream(chunks()))
    with httpx.Client(transport=httpx.MockTransport(serve)) as client, pytest.raises(ValueError):
        evidence.fetch(client, 'POST', INDEX, root=tmp_path, steps=[])


def test_fake_pdf_retains_digest_not_pdf(tmp_path):
    steps = []
    body = b'<html>blocked</html>'
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=body))) as client:
        with pytest.raises(ValueError):
            evidence.fetch(client, 'GET', PDF, root=tmp_path, steps=steps)
    assert steps[0]['sha256'] == sha256(body).hexdigest() and not list(tmp_path.glob('*.pdf'))


def test_deadline_includes_header_wait(tmp_path, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(evidence, 'monotonic', lambda: clock[0])
    def serve(req):
        clock[0] += 1000
        return httpx.Response(200, content=b'{}')
    steps = []
    with httpx.Client(transport=httpx.MockTransport(serve)) as client, pytest.raises(httpx.TimeoutException):
        evidence.fetch(client, 'POST', INDEX, root=tmp_path, steps=steps)
    assert steps[0]['status'] == 200 and steps[0]['fetched_at'] and not list(tmp_path.iterdir())
