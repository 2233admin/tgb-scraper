import json
import sys
from datetime import datetime, timedelta, timezone
import sqlite3

import httpx
import pyarrow.parquet as pq
import pytest
import news
from nmd_runtime.acquisition_cache import capture


@pytest.mark.parametrize('case', ['gap','shared','stall','rate_limit','no_anchor'])
def test_gelonghui_regular_poll_preserves_live_and_recovers_by_id(tmp_path, monkeypatch, case):
    src = next(s for s in json.loads((news.ROOT/'sources.json').read_bytes())['sources'] if s['id']=='cn-gelonghui-live')
    (tmp_path/'sources.json').write_text(json.dumps({'sources':[src]}),encoding='utf-8')
    data = tmp_path/'data'
    cache = data/'acquisition-cache.sqlite3'
    lo = datetime.now(timezone.utc)-timedelta(hours=1)
    prior = capture(cache,'news:'+src['id'],[{'_origin_key':'id:1'}],stage='parsed_rows')
    with sqlite3.connect(cache) as db:
        db.execute('UPDATE batches SET captured_at=? WHERE id=?',(lo.isoformat(),prior))
    def item(k,sec):
        return dict(id=k, createTimestamp=int(lo.timestamp())+sec, title='wire', content='record '+str(k))
    calls=[]
    def send(req):
        cursor=req.url.params.get('liveId'); calls.append(cursor)
        if cursor is None:
            rows=[item(1 if case=='shared' else 5,3500)]
        elif case=='rate_limit':
            return httpx.Response(429)
        elif case=='stall':
            rows=[item(5,3500)]
        elif case=='no_anchor':
            rows=[item(4,-120)]
        elif cursor=='5':
            rows=[item(4,3000),item(3,2200)]
        else:
            assert cursor=='3'
            rows=[item(2,10),item(1,-120)]
        return httpx.Response(200,json=dict(statusCode=200,result=rows))
    client=httpx.Client
    monkeypatch.setattr(news.httpx,'Client',lambda **kw:client(transport=httpx.MockTransport(send),**kw))
    monkeypatch.setattr(news,'ROOT',tmp_path); monkeypatch.setattr(news,'EXTRA',[])
    monkeypatch.setattr(news,'HEALTH',data/'health.json');monkeypatch.setattr(sys,'argv',['news.py','--x-limit','3'])
    news.main()
    reports=[json.loads(f.read_bytes()) for f in (data/'ops/glh-backfill').rglob('receipt.json')]
    health=json.loads(news.HEALTH.read_bytes())[src['id']]
    assert (health['parsed_rows'],health['written_rows'])==(1,1)
    if case=='shared':
        assert calls==[None] and reports==[]
    elif case=='gap':
        assert calls==[None,'5','3']
        assert reports[0]['previous_anchor']=='1'
        rows=pq.ParquetFile(data/reports[0]['part']).read().to_pylist()
        assert {r['upstream_id'] for r in rows}=={'2','3','4'}
        assert all(r['board']==src['id'] and r['source']=='gelonghui-history' and r['first_seen_at']>reports[0]['end'] for r in rows)
    else:
        assert len(calls)==2 and reports[0]['status']=='incomplete'
        assert not list(data.rglob('part-history-*.parquet'))
