import gzip

import httpx
import pytest

from history.voa_original import HOST, NS, candidates


def test_bounded_discovery():
    valid = HOST + '/a/sample-20190301/42.html'
    urls = [valid, valid + '?p=1', valid.replace('/a/', '/z/'), valid.replace(HOST, 'https://example.org')]
    body = ''.join(f'<url><loc>{u}</loc></url>' for u in urls)
    xml = f'<urlset xmlns="{NS[1:-1]}">{body}</urlset>'
    calls = []

    def serve(request):
        calls.append(str(request.url))
        return httpx.Response(200, content=gzip.compress(xml.encode()))

    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        assert candidates(client, 4) == candidates(client, 4) == (valid,)
        with pytest.raises(ValueError, match='unapproved'):
            candidates(client, 3)
    assert calls == [HOST + '/sitemap_412_4.xml.gz']


def test_unreviewed_day_never_fetches():
    from datetime import date
    from history.voa_original import fetch
    assert fetch(None, date(2019, 10, 3)) == []
