import datetime
import os
from collections import Counter

import httpx
import pytest

from history_gov import fetch, fetch_policy
from history_sources import client_for_job

DAY = datetime.date(2019, 2, 28)
URL = 'https://www.gov.cn/gongbao/content/2019/content_5368517.htm'
ITEM = dict(title='国务院关于印发国家职业教育改革实施方案的通知', pubtimeStr='2019.02.28', url=URL)


def bucket(items, total):
    return {'code': 200, 'searchVO': {'catMap': {'gongbao': dict(catName='gongbao', totalCount=total, listVO=items)}}}


@pytest.mark.parametrize('payload', [[], {}, bucket([None], 1), bucket([dict(ITEM, pubtimeStr=1)], 1), bucket([], 1), bucket([ITEM, ITEM], 2),
    bucket([dict(ITEM, pubtimeStr='2019.03.01')], 1), bucket([dict(ITEM, url='https://invalid.example')], 1)])
def test_invalid_search_is_not_empty(payload):
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))) as client:
        with pytest.raises(ValueError):
            fetch(client, DAY)


@pytest.mark.parametrize('name', ['otherfile', 'gongwen', 'bumenfile', 'unknown'])
def test_only_recognized_dated_siblings_prove_no_gazette(name):
    sibling = dict(catName=name, currentNum=50, totalCount=1, listVO=[ITEM])
    payload = {'code': 200, 'searchVO': {'catMap': {name: sibling}}}
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json=payload))) as client:
        if name == 'unknown':
            with pytest.raises(ValueError):
                fetch(client, DAY)
        else:
            assert fetch(client, DAY) == []
            with pytest.raises(ValueError):
                fetch(client, DAY.replace(day=27))


@pytest.mark.parametrize('page_title,body', [('通知其他事项', '行政文件具体内容。' * 15),
    ('通知', '通知'), ('通知', '<a href="annex.pdf">附件</a>' + '行政文件具体内容。' * 15)])
def test_unbound_or_incomplete_original_stays_title(page_title, body):
    page = f'''<html><head><meta charset="utf-8"><title>{page_title}</title>
        <meta name="manuscriptId" content="5368517"><meta name="firstpublishedtime" content="2019-02-28-09:00:00">
        </head><body><div class="pages_content">{body}</div></body></html>'''
    def respond(req):
        if req.url.host == 'sousuo.www.gov.cn':
            return httpx.Response(200, json=bucket([dict(ITEM, title='通知')], 1))
        return httpx.Response(200, content=page.encode())
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        row, = fetch(client, DAY)
    assert (row['material'], row['text']) == ('title', '')


def test_inner_redirect_never_followed():
    seen = []
    def respond(req):
        if req.url.host == 'sousuo.www.gov.cn':
            return httpx.Response(200, json=bucket([ITEM], 1))
        return httpx.Response(302, headers={'location': 'https://invalid.example'})
    with httpx.Client(transport=httpx.MockTransport(respond), follow_redirects=True,
                      event_hooks={'request': [lambda r: seen.append(r.url.host)]}) as client:
        with pytest.raises(httpx.HTTPStatusError):
            fetch(client, DAY)
    assert seen == ['sousuo.www.gov.cn', 'www.gov.cn']


@pytest.mark.parametrize('year', [2017, 2027])
def test_year_range(year):
    with pytest.raises(ValueError, match='years'):
        fetch(None, DAY.replace(year=year))


@pytest.mark.skipif(not os.environ.get('GOV_CANARY'), reason='opt-in live single issue')
def test_primary_source_canary():
    with client_for_job() as client:
        assert fetch(client, DAY.replace(day=25)) == []
        department, = fetch_policy(client, DAY.replace(day=25))
        assert department['key'] == '7087270' and department['material'] == 'title'
        assert department['title'] == '中国银保监会关于进一步加强金融服务民营企业有关工作的通知'
        assert fetch(client, DAY.replace(day=26)) == []
        policy, = fetch_policy(client, DAY.replace(day=26))
        assert policy['key'] == '5368672' and policy['date'] == '2019-02-26'
        assert policy['title'] == '中央人民政府关于香港特别行政区政府依法禁止“香港民族党”运作的意见'
        assert policy['material'] == 'full_text' and '国函〔2019〕19号' in policy['text']
        rows = fetch(client, DAY)
    print(len(rows), Counter(r['material'] for r in rows))
    assert len({r['key'] for r in rows}) == len(rows) == 23
    assert all(r['date'] == DAY.isoformat() for r in rows)
    original = next(r for r in rows if r['url'] == URL)
    assert original['material'] == 'full_text' and '国发〔2019〕4号' in original['text']
