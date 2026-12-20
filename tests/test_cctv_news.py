from datetime import date
import json

import httpx
import pytest

from nmd_runtime.acquisition_cache import replay
from cnnews.cctv_news import backfill, SOURCE
from newsroom.organization import show

DAY = date(2018, 12, 11)
TOKEN = 'official-test-token'


def run(db, respond, since=DAY):
    requests = []
    def handle(req):
        assert req.method == 'POST' and str(req.url) == 'https://api.tushare.pro/'
        assert 'X-API-Key' not in req.headers and 'Authorization' not in req.headers
        body = json.loads(req.content)
        assert body['token'] == TOKEN and body['api_name'] == 'cctv_news'
        day = body['params']['date']; requests.append(day)
        return respond(day)
    with httpx.Client(transport=httpx.MockTransport(handle), follow_redirects=True) as client:
        return list(backfill(db, client, TOKEN, DAY, since)), requests


def payload(rows, **extra):
    return {'code':0, 'data':{'fields':['title','content','date'],'items':rows}, **extra}


def test_reuse_captured_retry_empty_and_stop_denied(tmp_path):
    db = tmp_path/'db'; since = date(2018,12,8)
    def respond(d):
        if d.endswith('10'): data = payload([])
        elif d.endswith('09'): data = {'code':2002,'data':None,'msg':TOKEN}
        else: data = payload([['甲','甲段正文',d],['乙','乙段正文',d]])
        return httpx.Response(200,json=data)
    reports, requests = run(db, respond, since)
    assert requests == ['20181211','20181210','20181209']
    assert [r['status'] for r in reports] == ['candidates','empty_unknown','error']
    assert reports[-1]['reason'] == 'Tushare code 2002' and TOKEN not in str(reports)
    batch = reports[0]['batch']; row = replay(db,batch)['rows'][1]
    assert row['text']=='乙段正文' and row['use_status']=='reference_only' and not row['body_complete']
    projected = show(db,batch)['records'][1]
    assert projected['source']==SOURCE and projected['published_at']=='2018-12-11' and projected['published_at_precision']=='day'
    again, requests = run(db, respond, since)
    assert again[0]['status']=='reused' and again[0]['batch']==batch and requests==['20181210','20181209']


@pytest.mark.parametrize('response', [
    httpx.Response(307,headers={'Location':'https://example.org'}),
    httpx.Response(200,json=payload([['题','文','20181212']])),
    httpx.Response(200,json=payload([['题','文','20181211'],['乙',' ','20181211']])),
    httpx.Response(200,json=payload([['题',TOKEN,'20181211']])),
    httpx.Response(200,json={'code':0,'data':{'fields':['title','title','date'],'items':[]}}),
    httpx.Response(200,json={'code':0,'data':{'fields':['date','title','content'],'items':[],'has_more':True}}),
])
def test_invalid_day_is_not_an_empty_or_partial_capture(tmp_path,response):
    db=tmp_path/'db'; reports, requests = run(db,lambda d:response)
    assert requests==['20181211'] and reports[0]['status']=='error'
    assert replay(db,reports[0]['batch'])['rows'] is None


def test_precontract_range_never_posts(tmp_path):
    with pytest.raises(ValueError,match='2017'):
        run(tmp_path/'db', lambda d:pytest.fail('unexpected request'), date(1978,1,1))
