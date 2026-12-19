from datetime import date
import httpx
import pytest
import history.eastmoney_wire as wire

DAY=date(2019,2,28)
A=dict(code='201902281056055414',realSort='1551336255055414',showTime='2019-02-28 14:44:15',title='科创板',summary='快讯内容。（证券时报）')
B=dict(A,code='20190227123',realSort='1551236498088759',showTime='2019-02-27 11:01:38')


def collect(pages):
    def handle(r):
        items=next(pages);return httpx.Response(200,json={'code':'1','data':dict(index=1,size=wire.SIZE,fastNewsList=items,sortEnd=items[-1]['realSort'] if items else '')})
    with httpx.Client(transport=httpx.MockTransport(handle)) as c: return wire.fetch(c,DAY)


def test_cross_page_midnight():
    r,=collect(iter([[A],[B]]))
    assert (r['key'],r['published_at'],r['reported_credit_suffix'],r['text'])==(A['code'],'2019-02-28T14:44:15+08:00','证券时报',A['summary'])
    assert r['use_status']=='reference_only' and not r['body_complete']


@pytest.mark.parametrize('pages',[[[A],[A]],[[A],[]],[[dict(A,showTime=B['showTime'])]],[[dict(A,realSort='1551369600000001')]]])
def test_no_partial_or_misdated_day(pages):
    with pytest.raises(ValueError): collect(iter(pages))
