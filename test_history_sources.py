from datetime import date
import httpx
import pytest

from history_sources import checked_request, broadcast


def test_web_rules_deny_and_never_forward_credentials():
    calls=[]
    def respond(r):
        assert 'X-API-Key' not in r.headers
        calls.append(str(r.url));return httpx.Response(200,text='User-agent: *\nDisallow: /scroll-news/*/news.shtml')
    with httpx.Client(transport=httpx.MockTransport(respond)) as c:
        check=checked_request(c); url='https://www.chinanews.com/scroll-news/2019/0228/news.shtml'
        with pytest.raises(PermissionError):check(httpx.Request('GET',url,headers={'X-API-Key':'secret'}))
        with pytest.raises(PermissionError):check(httpx.Request('GET',url))
        with pytest.raises(PermissionError):check(httpx.Request('GET','https://example.com/'))
        assert calls==['https://www.chinanews.com/robots.txt']
        from history_sources import BASE
        for method, path in [('POST','/tushare/pro/news'),('GET','/tushare/pro/news_fake')]:
            with pytest.raises(PermissionError): check(httpx.Request(method,BASE+path,headers={'X-API-Key':'secret'}))


def test_replay_broadcast_window_and_product(monkeypatch,tmp_path):
    monkeypatch.setenv('TUSHARE_REPLAY_KEY','not-printed');day=date(2019,2,28)
    envelope=dict(api_name='news_cctv',code=0,count=1,data=dict(fields=['title','content','date'],items=[['国内联播快讯','正文','20190228']]))
    with httpx.Client(transport=httpx.MockTransport(lambda r:httpx.Response(200,json=envelope))) as c:
        rows=broadcast(c,day,prior=tmp_path/'missing');assert rows[0]['text']=='正文' and rows[0]['date']==str(day) and not rows[0]['body_complete']
        envelope['count']=0
        with pytest.raises(ValueError):broadcast(c,day,prior=tmp_path/'missing')
        envelope['count']=1;envelope['data']['items'][0][2]='20190227'
        with pytest.raises(ValueError):broadcast(c,day,prior=tmp_path/'missing')


@pytest.mark.parametrize('signals', ['Disallow: /zh/private', 'Content-Signal: ai-train=no', 'Content-Signal: ai-train=yes\nDisallow: /zh/private'])
def test_training_reads_require_ai_permission_and_respect_paths(signals):
    from history_sources import TRAIN_UA, TRAIN_HOST
    def reply(req):
        assert req.headers['User-Agent']==TRAIN_UA
        return httpx.Response(200,text='User-agent: *\n'+signals)
    with httpx.Client(transport=httpx.MockTransport(reply)) as c:
        with pytest.raises(PermissionError): checked_request(c)(httpx.Request('GET','https://'+TRAIN_HOST+'/zh/private/test'))
