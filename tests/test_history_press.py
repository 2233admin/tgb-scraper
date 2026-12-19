from datetime import date
import json

import httpx
import pytest

from history.press import entertainment, news

DAY = date(2019, 2, 28)


def row(section, href, title, stamp='2-28 19:42'):
    return (f'<li><div class="dd_lm">[<a>{section}</a>]</div>'
            f'<div class="dd_bt"><a href="{href}">{title}</a></div>'
            f'<div class="dd_time">{stamp}</div></li>')


def test_window_and_cache():
    calls = []
    domestic = row('国内', '/gn/2019/02-28/8767958.shtml', '中欧班列(成都)纳入中欧安全智能贸易航线试点计划')
    body = ('<html><ul>' + domestic * 2 + row('文化', '/cul/2019/02-28/2.shtml', '文化题')
            + row('娱乐', '/yl/2019/02-28/3.shtml', '娱乐题')
            + row('娱乐', '/cul/2019/02-28/4.shtml', '错栏')
            + row('国内', '/gn/2018/02-28/5.shtml', '错年')
            + row('国内', '/gn/2019/02-28/6.shtml', '错日', '3-1 09:30') + '</ul></html>')
    def serve(request):
        calls.append(request.url.path)
        return httpx.Response(200, text=body)
    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        records = news(client, DAY)
        assert [r['key'] for r in records] == ['chinanews:8767958']
        records[0]['date'] = 'changed'
        assert news(client, DAY)[0]['date'] == '2019-02-28'
        arts = json.loads(json.dumps(entertainment(client, DAY)))
        assert [(r['section'], r['title']) for r in arts] == [('文化', '文化题'), ('娱乐', '娱乐题')]
        with pytest.raises(ValueError, match='No verified dated'):
            news(client, date(2019, 3, 1))
    assert calls == ['/scroll-news/2019/0228/news.shtml', '/scroll-news/2019/0301/news.shtml']


def test_truncation_is_not_cached_as_empty():
    valid = '<html>' + row('国内', '/gn/2019/02-28/1.shtml', '国内题') + '</html>'
    bodies = iter(['<html><li>', '<html><title>Verify you are human</title></html>', valid])
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, text=next(bodies)))) as client:
        with pytest.raises(ValueError, match='Incomplete'):
            news(client, DAY)
        with pytest.raises(ValueError, match='No verified dated'):
            entertainment(client, DAY)
        assert entertainment(client, DAY) == []


@pytest.mark.parametrize('source,listing', [
    ('cn-chinanews-index', '<html>' + row('国内', '/gn/2019/02-28/1.shtml', '标题') + '</html>'),
    ('cnstock-paper', '<html><title>2019年02月28日|上海证券报</title>'
     '<meta name="description" content="第2019-02-28期"><base href="https://paper.cnstock.com/html/2019-02/28/">'
     '<h3><a href="content_1.htm">标题</a></h3></html>'),
    ('cctv-early', '<ul><li><a href="http://tv.cctv.com/2019/02/28/VIDE123.shtml">'
     '<div class="title">《新闻联播》 20190228 21:00</div></a></li></ul>'),
    ('readhub-digest', '<html><title>Readhub 每日早报 2019-02-28</title>'
     '<h2><a href="/topic/A12">标题</a></h2></html>'),
])
def test_runtime_directory(source, listing):
    from nmd_runtime.history_press import SOURCES

    handler = SOURCES[source][2]
    calls = []

    def get(url):
        calls.append(url)
        return listing.encode()

    result = handler(DAY, get)
    assert calls == [result['url']]
    assert result['scope'] and result['complete'] is False
    record, = result['records']
    assert record['date'] == '2019-02-28' and record['title']
    assert record['url'].startswith('https://') and record['url'] != result['url']
    with pytest.raises(ValueError):
        handler(date(2019, 3, 1), get)
    with pytest.raises(ValueError):
        handler(DAY, lambda _: listing.rsplit('</', 1)[0].encode())
