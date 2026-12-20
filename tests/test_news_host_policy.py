import json
import sys
from datetime import datetime, timezone
from email.utils import format_datetime

import httpx
import pytest

import news
from newsroom.host_policy import HostPolicy, Deferred


def test_server_wait_survives_client_restart_and_redirect(tmp_path):
    sent = []
    now = [1800000000.0]
    def transport(req):
        sent.append((req.url.host, now[0]))
        if req.url.host == 'link.test':
            return httpx.Response(302, headers={'Location':'https://a.test/detail'})
        if req.url.host == 'b.test':
            return httpx.Response(200)
        return httpx.Response(429, headers={'Retry-After':format_datetime(datetime.fromtimestamp(now[0]+3600,timezone.utc), usegmt=True)})
    def client():
        gate = HostPolicy(tmp_path/'policy.db', clock=lambda:now[0], sleep=lambda d: now.__setitem__(0,now[0]+d))
        return httpx.Client(transport=httpx.MockTransport(transport), event_hooks=gate.hooks(), follow_redirects=True)
    with client() as c:
        assert c.get('https://a.test/list').status_code == 429
    now[0] += 3599
    with client() as c:
        with pytest.raises(Deferred): c.get('https://link.test/to-a')
        assert c.get('https://b.test/list').status_code == 200
    assert [h for h,_ in sent] == ['a.test','link.test','b.test']
    now[0] += 1
    with client() as c:
        assert c.get('https://a.test/check').status_code == 429
        with pytest.raises(Deferred): c.get('https://a.test/other')


def test_no_header_backoff_and_403_review_survive_restart(tmp_path):
    path = tmp_path/'policy.db'; now = [1_800_000_000.0]; codes = iter([429,429,403,200]); times=[]
    def send(req):
        times.append(now[0]); return httpx.Response(next(codes))
    def run():
        gate = HostPolicy(path,clock=lambda:now[0],sleep=lambda d:now.__setitem__(0,now[0]+d))
        with httpx.Client(transport=httpx.MockTransport(send),event_hooks=gate.hooks()) as c:
            return c.get('https://one.test/feed').status_code
    assert run()==429
    with pytest.raises(Deferred) as first: run()
    now[0]=first.value.retry_at
    assert run()==429
    with pytest.raises(Deferred) as second: run()
    assert second.value.retry_at - now[0] > times[1] - times[0]
    now[0]=second.value.retry_at; assert run()==403
    now[0]+=365*86400
    with pytest.raises(Deferred) as held: run()
    assert held.value.retry_at is None and len(times)==3
    HostPolicy(path).release_reviewed('one.test'); assert run()==200


def test_news_targeted_deferral_is_not_a_fetch_or_parse_failure(tmp_path,monkeypatch):
    sources=[{'id':k,'kind':'rss','config':{'feedUrl':'https://one.test/'+k}} for k in ('one','two')]
    (tmp_path/'sources.json').write_text(json.dumps({'sources':sources}), encoding='utf-8')
    monkeypatch.setattr(news,'ROOT',tmp_path); monkeypatch.setattr(news,'HEALTH',tmp_path/'data/health.json'); monkeypatch.setattr(news,'EXTRA',[])
    calls=[]; client=httpx.Client
    def send(req):
        calls.append(req.url.path); return httpx.Response(429)
    monkeypatch.setattr(news.httpx,'Client',lambda **kw:client(transport=httpx.MockTransport(send),**kw))
    for sid in ('one','two','two'):
        monkeypatch.setattr(sys,'argv',['news.py','--source',sid]); news.main()
    assert calls==['/one']
    h=json.loads(news.HEALTH.read_bytes()); assert h['one']['fail']==1 and not h.get('two',{}).get('last')
    from nmd_runtime.acquisition_cache import recent
    assert recent(tmp_path/'data/acquisition-cache.sqlite3','news:two')==[]


def test_rss_does_not_store_error_page_as_article():
    with httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(403,text='<p>Access denied</p>'))) as c:
        assert news.fetch_text(c,'https://example.test/story')==''
