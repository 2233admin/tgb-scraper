from datetime import date
import sqlite3

import httpx
import pytest

from newsroom.relay_news import collect
from nmd_runtime.acquisition_cache import replay

DAY = date(2020, 1, 2)


def major(rows):
    return dict(api_name='major_news', code=0, count=len(rows), data=dict(fields=['pub_time','src','title','content'], items=rows))


def invoke(tmp_path, payload, product='major_news', status=200):
    def handle(req):
        assert req.headers['X-API-Key'] == 'test-secret' and 'test-secret' not in str(req.url)
        return httpx.Response(status, json=payload, headers={'Location':'https://example.org'})
    with httpx.Client(transport=httpx.MockTransport(handle), follow_redirects=True) as client:
        return collect(tmp_path/'db', client, 'test-secret', product, DAY, '新浪财经' if product!='tiingo' else None)


def test_candidate_only_idempotency(tmp_path):
    row=['2020-01-02 12:30:00','新浪财经','标题','正文候选']
    first=invoke(tmp_path, major([row])); second=invoke(tmp_path, major([row]))
    with sqlite3.connect(tmp_path/'db') as db:
        assert db.execute('SELECT count(*) FROM news_article_versions').fetchone()[0]==1
    assert first['batch'] != second['batch']
    r=replay(tmp_path/'db', first['batch'])['rows'][0]
    assert r['text']==row[-1] and not r['body_complete'] and r['use_status']=='reference_only' and not r.get('upstream_id')
    assert r['published_at']=='2020-01-02T04:30:00+00:00'


@pytest.mark.parametrize('payload', [major([['2020-01-02 12:30:00','别的源','标题','文字']]),major([['2024-01-02 12:30:00','新浪财经','标题','文字']]),dict(major([]),api_name='news'),dict(major([]),code=-1),dict(major([]),count=1)])
def test_wrong_contract_never_commits_rows(tmp_path,payload):
    report=invoke(tmp_path,payload)
    assert report['status']=='error' and replay(tmp_path/'db',report['batch'])['rows'] is None


def test_tiingo_utc_range_description_revision(tmp_path):
    row=dict(id=32,publishedDate='2020-01-02T23:30:00Z',title='Headline',description='Abstract',source='paper.example',url='https://paper.example/32')
    one=invoke(tmp_path,[row],'tiingo'); invoke(tmp_path,[dict(row,description='Correction')],'tiingo')
    stored=replay(tmp_path/'db',one['batch'])['rows'][0]
    assert stored['text']=='Abstract' and stored['upstream_id']=='32' and stored['material_role']=='description' and not stored['body_complete']
    with sqlite3.connect(tmp_path/'db') as db:
        assert db.execute('SELECT count(distinct article_key),count(*) FROM news_article_versions').fetchone()==(1,2)
    assert invoke(tmp_path,[row,dict(row,publishedDate='2020-01-03T00:00:00Z')],'tiingo')['status']=='error'


def test_no_follow_and_empty_not_complete(tmp_path):
    assert invoke(tmp_path,{},status=302)['status']=='error'
    assert invoke(tmp_path,major([]))['status']=='empty_unknown'
    p=major([['2020-01-02 12:00:00','新浪财经','A','B']]);p['data']['has_more']=True
    assert invoke(tmp_path,p)['status']=='possibly_truncated'
