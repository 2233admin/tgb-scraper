import hashlib
import logging
from datetime import date, timedelta

import httpx
import pytest

import history.bilipicks as picks


DAY = date(2019, 3, 22)
RELEASE = date(2026, 11, 20)
ISSUE = b'week_no\tissue_start_date\tissue_end_date\tissue_theme\tselected_video_count\n7\t2019-03-22\t2019-03-28\tOMIT-ME\t1\n'
VIDEO = (b'bvid\tweek_no\tofficial_reply_count\tofficial_danmaku_count\tcollected_comment_count\tcollected_danmaku_count\n'
         b'"BV14b411J7ML"\t7\t918\t221\t0\t17\n')
API = 'https://dataverse.harvard.edu/api/access/datafile/'
S3 = 'https://dvn-cloud-iqss.s3.amazonaws.com/10.7910/DVN/RCDO59/'
TARGETS = {API+'14379051': S3+'1a17d9f96ac-f2dca275c3aa', API+'14378959': S3+'1a17d9fac4b-7f5423ff74b7'}
SIGNATURE = ('?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Date=20261120T110000Z&X-Amz-Expires=900'
             '&X-Amz-Credential=TEST%2F20261120%2Fus-east-1%2Fs3%2Faws4_request&X-Amz-SignedHeaders=host&X-Amz-Signature=' + 'a'*64)


@pytest.fixture
def release(monkeypatch):
    monkeypatch.setattr(picks, '_by_day', None)
    for name, body in [('ISSUES', ISSUE), ('VIDEOS', VIDEO)]:
        f = getattr(picks, name)
        monkeypatch.setattr(picks, name, f._replace(size=len(body), sha256=hashlib.sha256(body).hexdigest()))
    return {url: body for url, body in zip(TARGETS.values(), [ISSUE, VIDEO])}


def test_issue_membership_and_release_counts_are_different_facts(release):
    calls = []
    def serve(request):
        assert picks.url_is_data_access(request)
        assert not ({'authorization', 'x-api-key', 'x-dataverse-key', 'cookie', 'x-custom-token'} & set(request.headers))
        url = str(request.url)
        assert 'client-param' not in url
        calls.append(request.url.path)
        if url in TARGETS:
            return httpx.Response(303, headers={'Location': TARGETS[url] + SIGNATURE, 'Set-Cookie': 'session=private'})
        assert url.endswith(SIGNATURE)
        return httpx.Response(200, stream=httpx.ByteStream(release[url.partition('?')[0]]))

    with httpx.Client(transport=httpx.MockTransport(serve), follow_redirects=True, params={'client-param': 'private'},
                      auth=('name', 'private'), headers={'X-API-Key': 'private', 'X-Custom-Token': 'private'},
                      cookies={'session': 'private'}) as client:
        for day in (DAY, RELEASE-timedelta(days=1), RELEASE+timedelta(days=1)):
            assert picks.discussion(client, day) == []
        assert not calls
        row, = picks.fetch(client, DAY)
        assert (row['issue_number'], row['issue_start_date'], row['date']) == (7, '2019-03-22', '2019-03-22')
        assert row['bvid'] == 'BV14b411J7ML' and row['url'] == 'https://www.bilibili.com/video/BV14b411J7ML/'
        assert not any('count' in k or 'rank' in k for k in row)
        row['bvid'] = 'caller edit'
        assert picks.fetch(client, DAY)[0]['bvid'] == 'BV14b411J7ML'
        assert picks.fetch(client, DAY+timedelta(days=6)) == picks.fetch(client, DAY+timedelta(days=7)) == []
        stats, = picks.discussion(client, RELEASE)
        assert stats['date'] == RELEASE.isoformat() and stats['date_basis'] == 'dataset_release_date'
        assert stats['issue_start_date'] == row['issue_start_date'] and stats['key'] != row['key']
        assert (stats['collected_comment_count'], stats['collected_danmaku_count']) == (0, 17)
        assert stats['material'] != row['material']
        for r in (row, stats):
            assert all(r[k] for k in ('date', 'key', 'material', 'title', 'url'))
            assert r['use_status'] == 'reference_only' and r['revision'] == '1.0'
            assert r['source_url'] == 'https://doi.org/10.7910/DVN/RCDO59'
            assert r['source_release_date'] == '2026-11-20'
            assert all(s not in str(r) for s in ('OMIT-ME', '918', '221', 'X-Amz', 'official_', 'rank'))
        assert len(calls) == 4


@pytest.mark.parametrize('target', [
    'https://other.s3.amazonaws.com/approved?' + 'private',
    next(iter(TARGETS.values())).replace('https:', 'http:') + SIGNATURE,
    next(iter(TARGETS.values())).replace('https://', 'https://key@') + SIGNATURE,
    next(iter(TARGETS.values())).replace('.com/', '.com:8443/') + SIGNATURE,
    next(iter(TARGETS.values())) + '/other' + SIGNATURE,
    next(iter(TARGETS.values())) + '?private',
    next(iter(TARGETS.values())) + SIGNATURE + '&extra=private',
    next(iter(TARGETS.values())) + SIGNATURE + '#private',
    list(TARGETS.values())[1] + SIGNATURE,  # right bucket, wrong file for this API id
])
def test_never_follows_an_unapproved_location(release, target):
    calls = []
    def serve(request):
        calls.append(request.url.host)
        return httpx.Response(303, headers={'Location': target})
    with httpx.Client(transport=httpx.MockTransport(serve), follow_redirects=True) as client:
        with pytest.raises(PermissionError) as error:
            picks.fetch(client, DAY)
        assert calls == ['dataverse.harvard.edu']
        assert 'private' not in str(error.value) and 'X-Amz' not in str(error.value)


@pytest.mark.parametrize('method,url,headers', [
    ('POST', next(iter(TARGETS)), {}), ('GET', next(iter(TARGETS)) + '?format=original', {}),
    ('GET', next(iter(TARGETS)), {'Cookie': 'private'}), ('GET', next(iter(TARGETS)), {'X-Token': 'private'}),
    ('GET', next(iter(TARGETS)), {'Host': 'other.example'}), ('GET', next(iter(TARGETS.values())), {}),
])
def test_guard_refuses_other_requests(method, url, headers):
    assert not picks.url_is_data_access(httpx.Request(method, url, headers=headers))


def test_failures_never_publish_a_partial_cache(release):
    target = next(iter(TARGETS.values()))
    replies = iter([httpx.Response(403), httpx.Response(202, headers={'Content-Type':'text/html'}),
                    httpx.Response(302, headers={'Location': 'https://other.invalid/?private'}),
                    httpx.Response(200, stream=httpx.ByteStream(ISSUE+b'x')),
                    httpx.Response(200, stream=httpx.ByteStream(b'x'+ISSUE[1:]))])
    def serve(request):
        url = str(request.url).partition('?')[0]
        if url in TARGETS:
            return httpx.Response(303, headers={'Location': TARGETS[url] + SIGNATURE})
        if url == target:
            r = next(replies, None)
            if r is not None:
                return r
        return httpx.Response(200, stream=httpx.ByteStream(release[url]))
    with httpx.Client(transport=httpx.MockTransport(serve), follow_redirects=True) as client:
        for expected in (httpx.HTTPStatusError, PermissionError, PermissionError, ValueError, ValueError):
            with pytest.raises(expected) as error:
                picks.fetch(client, DAY)
            assert 'X-Amz' not in str(error.value) and 'private' not in str(error.value)
        assert len(picks.fetch(client, DAY)) == 1


def test_wire_logging_cannot_capture_signed_queries(release, caplog):
    caplog.set_level(logging.DEBUG, logger='httpcore.http11')
    with httpx.Client(transport=httpx.MockTransport(lambda r: pytest.fail('wire logging enabled'))) as client:
        with pytest.raises(PermissionError, match='log'):
            picks.fetch(client, DAY)
    assert 'X-Amz' not in caplog.text


@pytest.mark.parametrize('issue,video', [
    (ISSUE+ISSUE.splitlines(keepends=True)[1], VIDEO), (ISSUE, VIDEO.replace(b'\t7\t', b'\t8\t')),
    (ISSUE.replace(b'ME\t1', b'ME\t2'), VIDEO), (ISSUE, VIDEO+VIDEO.splitlines(keepends=True)[1]),
    (ISSUE, VIDEO.replace(b'BV14b411J7ML', b'bad/url')), (ISSUE, VIDEO.replace(b'\t0\t', b'\t\t')),
    (ISSUE, VIDEO.replace(b'\t0\t', b'\t-1\t')),
])
def test_conflicting_or_missing_evidence_is_not_an_empty_day(issue, video):
    with pytest.raises(ValueError):
        picks._index(issue, video)
