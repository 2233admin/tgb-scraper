from hashlib import sha256

import httpx
import pytest

import history.openeuler_dates as dates


URL = 'https://www.openeuler.org/zh/news/20230728-Rust/20230728-Rust'
HEAD = b"---\ntitle: 'Workshop report'\ndate: '2023-07-24'\ncategory: news\ntags:\n  - openEuler\n---\n"


def partial(data, total=None, **headers):
    return httpx.Response(206, content=data, headers={
        'Content-Range': f'bytes 0-{len(data)-1}/{total or len(data)}',
        'Content-Type': 'text/plain; charset=utf-8', **headers,
    })


def run(response, url=URL, bound=dates.PREFIX_BYTES):
    calls = []

    def serve(req):
        calls.append(req)
        return response

    with httpx.Client(transport=httpx.MockTransport(serve), follow_redirects=True,
                      auth=('not', 'forwarded'), cookies={'session': 'not-forwarded'},
                      params={'private': 'not-forwarded'}, headers={'X-Api-Key': 'not-forwarded'}) as client:
        row = dates.date_candidate(client, url)
    req, = calls
    assert req.method == 'GET' and req.url.host == 'raw.githubusercontent.com'
    assert not req.url.query and not req.url.userinfo
    assert req.headers['Range'] == f'bytes=0-{bound-1}'
    assert req.headers['Accept-Encoding'] == 'identity'
    assert all(key not in req.headers for key in ('cookie','authorization','proxy-authorization','x-api-key'))
    return row, req


@pytest.mark.parametrize('day', ['2023-07-24','2023-06-30'])
def test_source_date_not_slug_or_body(day):
    header = HEAD.replace(b'2023-07-24', day.encode()).replace(b'\n', b'\r\n')
    prefix = (header + b'date: 2030-12-31\nPRIVATE-NARRATIVE').ljust(dates.PREFIX_BYTES, b'x')
    row, req = run(partial(prefix, len(prefix)+3000))
    assert str(req.url) == f'https://raw.githubusercontent.com/openeuler-mirror/openEuler-portal/{dates.COMMIT}/app/zh/news/20230728-Rust/20230728-Rust.md'
    assert row == {'day':day,'state':'dated','source_commit':dates.COMMIT,'prefix_sha256':sha256(prefix).hexdigest()}


@pytest.mark.parametrize(('literal','expected'), [('2024-3-2','2024-03-02'),('2024-2-29','2024-02-29'),
                                                 ('2024--3-22',None),('2023-2-29',None),('2024-003-2',None)])
def test_single_hyphen_calendar_date(literal, expected):
    row, _ = run(partial(HEAD.replace(b'2023-07-24', literal.encode())))
    assert row['day'] == expected
    assert row['state'] == ('dated' if expected else 'unknown')


@pytest.mark.parametrize('slug', ['20250723-sig-arm-meetup','20250718-oerv-2025-riscv-china-summit'])
def test_verified_index_route_is_one_request_at_this_pin_only(slug, monkeypatch):
    url = dates.NEWS + slug
    _, req = run(partial(HEAD), url, bound=512)
    assert req.url.path.endswith('/' + slug + '/index.md')
    assert dates._source_url(url + '-other').endswith('-other.md')
    monkeypatch.setattr(dates,'COMMIT','other-revision')
    assert not dates._source_url(url).endswith('/index.md')


def test_quote_spaces_and_chinese_in_pinned_path():
    row, req = run(partial(HEAD), 'https://www.openeuler.org/zh/news/社区 会议/社区%20会议')
    assert req.url.raw_path.endswith(b'/%E7%A4%BE%E5%8C%BA%20%E4%BC%9A%E8%AE%AE/%E7%A4%BE%E5%8C%BA%20%E4%BC%9A%E8%AE%AE.md')
    assert row['day'] == '2023-07-24'


@pytest.mark.parametrize('data', [
    HEAD.replace(b'category: news',b'category: blog'),
    HEAD.replace(b'date:',b'other:') + b'date: 2023-07-24\n',
    HEAD.replace(b'date:',b'outer:\n  date:'),
    HEAD.replace(b'2023-07-24',b'2023-02-30'),
    HEAD.replace(b'category: news',b'category: news\ndate: 2024-01-01'),
    HEAD.replace(b'category: news',b'category: news\ncategory: blog'),
    HEAD.replace(b'category: news',b'category: news\n<<: *defaults'),
    HEAD.replace(b'category: news',b"summary: 'unterminated\ncategory: news"),
    b'text first\n'+HEAD,
    HEAD[:-4] + b'summary: ' + b'x'*2000,
])
def test_unknown_on_unsupported_incomplete_or_ambiguous_header(data):
    prefix = data[:dates.PREFIX_BYTES]
    row, _ = run(partial(prefix, len(data)))
    assert row == {'state':'unknown','day':None,'source_commit':dates.COMMIT,'prefix_sha256':sha256(prefix).hexdigest()}


@pytest.mark.parametrize('suffix', ['/../a','x/./a','x/%2E%2E/a','x/%2fa','x%5Ca','x%252Fa','x%ZZ',
                                     'x?y=1','x#f','x.md','x.html','x/','x//y','x\ny'])
def test_rejects_noncanonical_path_without_network(suffix):
    def unexpected(_):
        pytest.fail('noncanonical URL reached transport')
    with httpx.Client(transport=httpx.MockTransport(unexpected)) as client, pytest.raises(ValueError):
        dates.date_candidate(client, 'https://www.openeuler.org/zh/news/'+suffix)


@pytest.mark.parametrize('url', ['http://www.openeuler.org/zh/news/a','https://user@www.openeuler.org/zh/news/a',
                                 'https://www.openeuler.org.evil.invalid/zh/news/a','https://www.openeuler.org/zh/blog/a'])
def test_rejects_origin_or_category(url):
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail('unexpected request'))) as client, pytest.raises(ValueError):
        dates.date_candidate(client,url)


class Unread(httpx.SyncByteStream):
    def __iter__(self):
        pytest.fail('body of unaccepted response must not be read')


@pytest.mark.parametrize(('status','headers'), [
    (200,{}), (302,{'Location':'https://elsewhere.invalid/'}), (404,{}), (416,{}),
    (206,{}), (206,{'Content-Range':'bytes 5-19/200'}), (206,{'Content-Range':'bytes 0-9/*'}),
    (206,{'Content-Range':'bytes 0-99/10'}), (206,{'Content-Range':'bytes 0-9/10','Content-Length':'9'}),
    (206,{'Content-Range':'bytes 0-9/10','Content-Encoding':'gzip'}),
])
def test_unknown_without_reading_bad_response_or_retrying(status,headers):
    row, _ = run(httpx.Response(status,headers=headers,stream=Unread()))
    assert row == {'state':'unknown','day':None,'source_commit':dates.COMMIT}


@pytest.mark.parametrize('actual', [HEAD[:-1], HEAD+b'x'])
def test_size_mismatch_produces_no_digest(actual):
    size = len(HEAD)
    res = httpx.Response(206, stream=httpx.ByteStream(actual), headers={
        'Content-Range': f'bytes 0-{size-1}/{size}', 'Content-Type':'text/plain',
    })
    row, _ = run(res)
    assert row == {'state':'unknown','day':None,'source_commit':dates.COMMIT}


def test_partial_closing_delimiter_is_not_the_end_of_frontmatter():
    start = HEAD[:-4] + b'#'
    cut = start.ljust(dates.PREFIX_BYTES-4,b'x') + b'\n---'
    assert run(partial(cut, len(cut)+100))[0]['state'] == 'unknown'
    assert run(partial(cut))[0]['day'] == '2023-07-24'  # Verified EOF completes the delimiter.


@pytest.mark.parametrize('code', [401,403,429,500,503])
def test_access_and_temporary_errors_propagate(code):
    with pytest.raises(httpx.HTTPStatusError) as err:
        run(httpx.Response(code,stream=Unread()))
    assert err.value.response.status_code == code


def test_recheck_only_verified_nulls_keep_original_receipts(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import closing
    import history.candidate_queue as queue

    pin, prefix = 'rev', 'a' * 64
    old = {'one': (None,prefix), 'two': (None,None), 'invalid': (None,prefix), 'known': ('2023-01-01',prefix)}
    urls = {k: k for k in old}
    db = tmp_path/'headers.sqlite3'
    def original(_, k):
        d, p = old[k]
        return dict(day=d, prefix_sha256=p, state='dated' if d else 'unknown', source_commit=pin)
    args = db,None,urls,{'2024-03','2025-07'},pin
    queue.resolve_batch(*args, fetch=original)
    calls = []
    specs = {'one':(prefix, prefix), 'two':(None,'b'*64)}
    monkeypatch.setitem(queue.DATE_RECHECKS, pin, specs)
    def revised(_, k):
        calls.append(k)
        return dict(day={'one':'2024-03-20','two':'2025-07-23'}[k], prefix_sha256=specs[k][1],state='dated',source_commit=pin)
    first = queue.resolve_batch(*args, fetch=revised, budget=1)
    assert calls == ['one'] and first['remaining'] == 1
    second = queue.resolve_batch(*args, fetch=revised, budget=1)
    third = queue.resolve_batch(*args, fetch=revised)
    assert calls == ['one','two'] and third['attempted'] == []
    assert second['by_missing_month'] == third['by_missing_month'] == {'2024-03':['one'],'2025-07':['two']}
    assert third['dated'] == 3 and third['unknown'] == 1 and third['remaining'] == 0
    with closing(sqlite3.connect(db)) as conn:
        assert {i:(d,p) for i,d,p in conn.execute('select id,day,prefix_sha from headers')} == old


def test_correction_checks_both_prefixes_and_does_not_retry_an_unknown(tmp_path, monkeypatch):
    import history.candidate_queue as queue

    old_digest = '1' * 64
    new_digest = '2' * 64
    args = tmp_path/'headers.sqlite3', None, {'id': 'url'}, {'2025-07'}, 'pin'
    def unknown(_, url):
        return dict(state='unknown', day=None, prefix_sha256=old_digest, source_commit='pin')

    queue.resolve_batch(*args, fetch=unknown)
    monkeypatch.setitem(queue.DATE_RECHECKS, 'pin', {'id': (None, new_digest)})
    with pytest.raises(ValueError, match='precondition'):
        queue.resolve_batch(*args, fetch=lambda *_: pytest.fail('must reject before fetching'))

    monkeypatch.setitem(queue.DATE_RECHECKS, 'pin', {'id': (old_digest, new_digest)})
    with pytest.raises(ValueError, match='reviewed prefix'):
        queue.resolve_batch(*args, fetch=unknown)
    run = queue.resolve_batch(*args, fetch=lambda *_: dict(state='unknown', day=None, source_commit='pin'))
    assert run['attempted'] == ['id'] and run['unknown'] == 1
    replay = queue.resolve_batch(*args, fetch=lambda *_: pytest.fail('must not retry'))
    assert replay['attempted'] == [] and replay['unknown'] == 1

BLOG_URL = 'https://www.openeuler.org/zh/blog/20230728-Rust/20230728-Rust'
BLOG_HEAD = b"---\ntitle: 'Report'\ndate: '2023-07-24'\ncategory: blog\nsummary: 's'\nauthors: ['a']\n---\nbody text\n"


def run_blog(response, url=BLOG_URL):
    calls = []

    def serve(req):
        calls.append(req)
        return response

    with httpx.Client(transport=httpx.MockTransport(serve), follow_redirects=True,
                      auth=('not', 'forwarded'), cookies={'session': 'not-forwarded'},
                      params={'private': 'not-forwarded'}, headers={'X-Api-Key': 'not-forwarded'}) as client:
        row = dates.date_blog_candidate(client, url)
    req, = calls
    assert req.method == 'GET' and req.url.host == 'raw.githubusercontent.com'
    assert not req.url.query and not req.url.userinfo
    assert req.headers['Range'] == f'bytes=0-{dates.PREFIX_BYTES-1}'
    assert req.headers['Accept-Encoding'] == 'identity'
    assert all(key not in req.headers for key in ('cookie','authorization','proxy-authorization','x-api-key'))
    return row, req


def test_blog_date_from_header_not_url():
    header = BLOG_HEAD.replace(b'2023-07-24', b'2023-06-30')
    row, req = run_blog(partial(header))
    assert req.url.path.endswith('/app/zh/blog/20230728-Rust/20230728-Rust.md')
    assert row['day'] == '2023-06-30' and row['state'] == 'dated'


def test_blog_rejects_news_url_without_network():
    with httpx.Client(transport=httpx.MockTransport(lambda _: pytest.fail('unexpected request'))) as client:
        with pytest.raises(ValueError):
            dates.date_blog_candidate(client, URL)


def test_blog_category_mismatch_is_unknown_with_receipt():
    prefix = HEAD[:dates.PREFIX_BYTES]
    row, _ = run_blog(partial(prefix, len(HEAD)))
    assert row == {'state':'unknown','day':None,'source_commit':dates.COMMIT,'prefix_sha256':sha256(prefix).hexdigest()}


def test_blog_redirect_unknown_without_read_or_write():
    row, _ = run_blog(httpx.Response(302, headers={'Location':'https://elsewhere.invalid/'}, stream=Unread()))
    assert row == {'state':'unknown','day':None,'source_commit':dates.COMMIT}

