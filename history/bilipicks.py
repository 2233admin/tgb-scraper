"""BiliPicks v1.0: retrospective issue membership and separately dated release counts.

Liu, Ruomeng, doi:10.7910/DVN/RCDO59 (released 2026-11-20). Only two
researcher-derived TSVs; no platform text, media, audience or uploader data.
The deposit grants CC BY 4.0 only to the extent of the depositor's rights in
original derived tables. These projections are for reference, not training.
"""
from collections import Counter, defaultdict
from contextlib import closing
import csv
from datetime import date
from hashlib import sha256
from io import StringIO
import logging
import re
from threading import Lock
from typing import NamedTuple

import httpx


class File(NamedTuple):
    api: str
    object_url: str
    size: int
    sha256: str


API = 'https://dataverse.harvard.edu/api/access/datafile/'
BUCKET = 'https://dvn-cloud-iqss.s3.amazonaws.com/10.7910/DVN/RCDO59/'
# Archival TAB bytes, not the original CSV representation named by the deposit's MD5.
ISSUES = File(API+'14379051', BUCKET+'1a17d9f96ac-f2dca275c3aa', 37674,
              '3027b500384a9cdd4ac96ebf50650680d140aa29d10ae1912c478a77854d1263')
VIDEOS = File(API+'14378959', BUCKET+'1a17d9fac4b-7f5423ff74b7', 799372,
              'ea88d32412e66759c93fb8fa645be1a31747510390866448129f71a0af67a3f0')
RELEASE = date(2026, 11, 20)
_CITATION = dict(source_url='https://doi.org/10.7910/DVN/RCDO59', revision='1.0',
                 attribution='Liu, Ruomeng, BiliPicks v1.0, Harvard Dataverse',
                 source_release_date=RELEASE.isoformat(), use_status='reference_only')
_by_day = None
_lock = Lock()


def fetch(client, day: date) -> list[dict]:
    """One factual reference per selected BVID, on the file's issue_start_date only."""
    return [_row(bvid, week, day) for bvid, week, _, _ in _load(client).get(day, ())]


def discussion(client, day: date) -> list[dict]:
    """Collected top-level comment and danmaku records published in v1, not daily activity."""
    if day != RELEASE:
        return []
    rows = []
    for start, members in _load(client).items():
        for bvid, week, comments, danmaku in members:
            row = _row(bvid, week, start)
            row.update(key=f'bilipicks:v1:counts:{bvid}', date=day.isoformat(), title=f'BiliPicks v1 counts: {bvid}',
                       material='derived_message_counts', date_basis='dataset_release_date',
                       collected_comment_count=comments, collected_danmaku_count=danmaku)
            rows.append(row)
    return rows


def _row(bvid, week, start):
    stamp = start.isoformat()
    return dict(key=f'bilipicks:issue:{week}:{bvid}', date=stamp, title=f'BiliPicks #{week}: {bvid}',
                url=f'https://www.bilibili.com/video/{bvid}/', material='weekly_issue_member',
                date_basis='issue_start_date', bvid=bvid, issue_number=week, issue_start_date=stamp, **_CITATION)


def _load(client):
    global _by_day
    with _lock:
        if _by_day is None:
            _by_day = _index(_download(client, ISSUES), _download(client, VIDEOS))
        return _by_day


def _number(value):
    if not re.fullmatch(r'[0-9]+', value or ''):
        raise ValueError('BiliPicks: expected a nonnegative integer')
    return int(value)


def _index(issues, videos):
    dates, sizes = {}, {}
    for row in csv.DictReader(StringIO(issues.decode('utf-8')), delimiter='\t'):
        week = _number(row['week_no'])
        if not week or week in dates:
            raise ValueError('BiliPicks: invalid or duplicate issue')
        dates[week] = date.fromisoformat(row['issue_start_date'])
        sizes[week] = _number(row['selected_video_count'])
    by_day, seen, counts = defaultdict(list), set(), Counter()
    for row in csv.DictReader(StringIO(videos.decode('utf-8')), delimiter='\t'):
        week, bvid = _number(row['week_no']), row['bvid']
        if week not in dates or not re.fullmatch(r'BV[0-9A-Za-z]{10}', bvid) or bvid in seen:
            raise ValueError('BiliPicks: invalid or duplicate member')
        by_day[dates[week]].append((bvid, week, _number(row['collected_comment_count']),
                                    _number(row['collected_danmaku_count'])))
        seen.add(bvid)
        counts[week] += 1
    if not dates or counts != sizes:
        raise ValueError('BiliPicks: membership does not match issue summary')
    return by_day


_SIGNING = {'X-Amz-Algorithm', 'X-Amz-Credential', 'X-Amz-Date', 'X-Amz-Expires',
            'X-Amz-Signature', 'X-Amz-SignedHeaders'}
_RESPONSE_PARAMS = {'response-content-type', 'response-content-disposition'}


def _signed_object(url, file):
    # Validate the literal object before parsing: URL normalizers can erase dot segments.
    base, _, query = url.partition('?')
    if base != file.object_url or not query or '#' in url or len(query) > 4096:
        return False
    params = httpx.QueryParams(query)
    keys = set(params)
    return (_SIGNING <= keys <= _SIGNING | _RESPONSE_PARAMS and len(keys) == len(params.multi_items())
            and params['X-Amz-Algorithm'] == 'AWS4-HMAC-SHA256' and params['X-Amz-SignedHeaders'] == 'host'
            and bool(re.fullmatch(r'[a-zA-Z0-9]+/[0-9]{8}/us-east-1/s3/aws4_request', params['X-Amz-Credential']))
            and bool(re.fullmatch(r'[0-9]{8}T[0-9]{6}Z', params['X-Amz-Date']))
            and bool(re.fullmatch(r'[1-9][0-9]{0,5}', params['X-Amz-Expires']))
            and bool(re.fullmatch(r'[0-9a-f]{64}', params['X-Amz-Signature'])))


def url_is_data_access(request) -> bool:
    """Job request-hook exception for two public file IDs and their signed objects only."""
    if (request.method != 'GET' or request.headers.get('host') != request.url.host or
            not set(request.headers) <= {'host', 'user-agent', 'accept', 'accept-encoding', 'connection'}):
        return False
    url = str(request.url)
    return any(url == file.api or _signed_object(url, file) for file in (ISSUES, VIDEOS))


def _send(client, url):
    # Raw Request + auth=None retains the job's policy hooks, not its default params/headers/cookies.
    request = httpx.Request('GET', url, headers={'User-Agent': 'CNCorpusHistory/1.0', 'Accept-Encoding': 'identity'})
    return client.send(request, auth=None, follow_redirects=False, stream=True)


def _status(response):
    code = response.status_code
    if code >= 400:
        # Keep host, status and HostPolicy retry metadata, never the signed URL or response headers.
        req = httpx.Request('GET', response.request.url.copy_with(query=None, fragment=None))
        safe = httpx.Response(code, request=req, extensions=response.extensions.copy())
        raise httpx.HTTPStatusError(f'BiliPicks: HTTP {code}', request=req, response=safe)
    if code != 200 or 'html' in response.headers.get('content-type', '').lower():
        raise PermissionError('BiliPicks: unexpected response; review access')


def _bytes(response, file):
    _status(response)
    if response.headers.get('content-encoding', 'identity') != 'identity':
        raise ValueError('BiliPicks: unexpected content encoding')
    data = bytearray()
    for chunk in response.iter_raw(65536):
        if len(data) + len(chunk) > file.size:
            raise ValueError('BiliPicks: size exceeds pinned bytes')
        data.extend(chunk)
    if len(data) != file.size or sha256(data).hexdigest() != file.sha256:
        raise ValueError('BiliPicks: SHA-256 or size mismatch')
    return data


def _download(client, file):
    # HTTPX INFO logs URLs; HTTP core/HPACK debugging can log Location or :path.
    if (logging.getLogger('httpx').isEnabledFor(logging.INFO) or any(logging.getLogger(name).isEnabledFor(logging.DEBUG)
            for name in ('httpcore.http11', 'httpcore.http2', 'httpcore.proxy', 'hpack.hpack', 'hpack.table'))):
        raise PermissionError('BiliPicks: disable HTTP request/wire logging for signed downloads')
    try:
        with closing(_send(client, file.api)) as first:
            if not first.is_redirect:
                return _bytes(first, file)
            location = first.headers.get('location', '')
            if first.status_code != 303 or not _signed_object(location, file):
                raise PermissionError('BiliPicks: unapproved file redirect')
        with closing(_send(client, location)) as response:
            return _bytes(response, file)
    except (httpx.TransportError, httpx.InvalidURL):
        raise RuntimeError('BiliPicks: file transfer failed') from None
