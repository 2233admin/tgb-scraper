import hashlib
import json
from datetime import date

import httpx
import pytest

import history.bilibili as history


DAY = date(2019, 2, 1)
STAMP = '2019-01-31T16:30:00.000Z'  # February 1 in UTC+8
CYCLE = f'R/{STAMP}/P7D'


def item(title, *sites, chinese=None):
    return dict(title=title, titleTranslate={'zh-Hans': [chinese]} if chinese else {},
                begin=STAMP, broadcast=CYCLE, sites=list(sites))


def site(media_id, **fields):
    return {'site': 'bilibili', 'id': media_id, **fields}


@pytest.fixture
def snapshot(monkeypatch):
    items = [
        item('Original', site('10', begin='2018-10-01T00:00:00.000Z', broadcast=CYCLE), chinese='中文标题'),
        item('Original', site('10', begin='2018-10-01T00:00:00.000Z', broadcast=CYCLE), chinese='中文标题'),
        item('Site begin only', site('11', begin=STAMP, broadcast='')),
        item('Regional listing', site('12', site='bilibili_tw', begin=STAMP)),
        item('Wrong platform', site('13', site='qq', begin=STAMP), site('14', begin='')),
        item('Wrong date', site('15', begin='2019-02-02T09:00:00.000Z')),
        item('No platform date', site('16')),
        item('No offset', site('17', begin='2019-02-01T00:30:00')),
        item('Broken rule', site('18', broadcast=f'R/{STAMP}/nonsense')),
        item('Missing media id', site('', begin=STAMP)),
        item('Pre-platform anchor', site('2486', broadcast='R/1969-10-05T09:30:00.000Z/P7D')),
    ]
    payload = json.dumps({'items': items}).encode()
    monkeypatch.setattr(history, '_by_day', None)
    monkeypatch.setattr(history, 'SHA256', hashlib.sha256(payload).hexdigest())
    return payload


def test_returns_only_exact_platform_dates_and_labels_their_basis(snapshot):
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, content=snapshot))) as client:
        rows = history.fetch(client, DAY)
        assert json.loads(json.dumps(rows)) == rows
        assert len(rows) == len({row['key'] for row in rows}) == 3
        assert all(isinstance(row['key'], str) for row in rows)
        assert all(row['date'] == '2019-02-01' and row['material'] == 'platform_schedule_reference' for row in rows)
        assert all(row['attribution'] == 'bangumi-data' and row['license'] == 'CC BY 4.0' for row in rows)
        assert all(row['revision'] in row['source_url'] for row in rows)
        by_title = {row['title']: row for row in rows}
        anchor = by_title['中文标题']
        assert anchor['url'] == 'https://www.bilibili.com/bangumi/media/md10/'
        assert (anchor['date_basis'], anchor['date_evidence']) == ('site_broadcast_anchor', CYCLE)
        assert by_title['Site begin only']['date_basis'] == 'site_begin'
        assert by_title['Site begin only']['date_evidence'] == STAMP
        assert by_title['Regional listing']['site'] == 'bilibili_tw'
        assert history.fetch(client, date(2019, 1, 31)) == []
        assert history.fetch(client, date(1969, 10, 5)) == []
        assert history.fetch(client, date(2019, 2, 8)) == []  # no inferred weekly episode
        assert history.fetch(client, date(2018, 10, 1)) == []  # broadcast takes precedence
        assert [r['title'] for r in history.fetch(client, date(2019, 2, 2))] == ['Wrong date']


def test_caches_only_verified_success_across_clients_and_days(snapshot):
    replies = iter([httpx.Response(503), httpx.Response(200, content=b'{}'), httpx.Response(200, content=snapshot)])
    requests = []

    def serve(request):
        requests.append(str(request.url))
        return next(replies)

    transport = httpx.MockTransport(serve)
    with httpx.Client(transport=transport) as first:
        with pytest.raises(httpx.HTTPStatusError):
            history.fetch(first, DAY)
        with pytest.raises(ValueError, match='SHA-256'):
            history.fetch(first, DAY)
        rows = history.fetch(first, DAY)
        rows[0]['title'] = 'consumer edit'
    with httpx.Client(transport=transport) as second:
        assert history.fetch(second, DAY)[0]['title'] != 'consumer edit'
        assert history.fetch(second, date(2018, 2, 9)) == []
    assert requests == [history.SOURCE_URL] * 3
