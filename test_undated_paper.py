from html import escape
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from nmd_runtime import undated_paper as paper

NEWS = 'cn-chinanews-index'
PAPER = 'cnstock-paper'
TERM = '银行 & A/B+C#'
DAY = '2024-02-29'
NEWS_URL = 'http://www.chinanews.com.cn/cj/2024/02-29/123.shtml'
DOC = dict(url=NEWS_URL, createtime=DAY + ' 19:00:01', pubtime='2024-03-01 00:03:04',
           title='融资<em>动态</em>', content_without_tag=TERM)


def news(docs, total=None, term=TERM):
    return ('<html><title>中新搜索</title><script>\n'
            f'var q = {json.dumps(term)};\nvar pageNum = 1;\nvar pageSize = 10;\n'
            f'var totalNum = {len(docs) if total is None else total};\nvar docArr = {json.dumps(docs)};\n'
            '</script></html>')


def edition(item='', current='', term=TERM):
    return (f'<html><title>上证电子报搜索_{escape(term)}</title>'
            '<a href="content_777.htm">导航，不是搜索结果</a><table><tr>'
            f'<td width="100%" align="left" valign="top">{item}</td></tr><tr><td>'
            f'<span id="PageCurl1"><div>首页 上一页 第 {current} 页 下一页 末页</div></span>'
            '</td></tr></table></html>')


ITEM = ("<div style='width: 75%;'><div> <a id='rptSearchResults_ctl01_hitItem_lnkTitle' "
        "class='r_title' href='Go.aspx?date=2024-02-29T00:00:00Z&id=123'>发售<font color='red'>公告</font></a>"
        "</div><div><span id='rptSearchResults_ctl01_hitItem_lblContent'>只在摘要匹配</span></div><div>"
        "<span id='rptSearchResults_ctl01_hitItem_lblSourceUrl' class='r_green'>html/2024-02/29/content_123.htm</span>"
        "<span id='rptSearchResults_ctl01_hitItem_lblPublishDate' class='r_green'>2024-02-29</span></div></div><br>")


@pytest.mark.parametrize('source,body,host,path,expected', [
    (NEWS, news([DOC]), 'sou.chinanews.com.cn', '/search.do',
     dict(date=DAY, url=NEWS_URL.replace('http:', 'https:'), title='融资动态')),
    (PAPER, edition(ITEM, '<b>[1]</b>'), 'psearch.cnstock.com', '/News_Search.aspx',
     dict(date=DAY, url='https://paper.cnstock.com/html/2024-02/29/content_123.htm', title='发售公告')),
])
def test_native_search_sends_one_term_and_returns_only_metadata(source, body, host, path, expected):
    calls = []

    def get(url):
        calls.append(url)
        return body.encode()

    result = paper.query(source, TERM, get)
    assert result['rows'] == [expected]
    assert calls == [result['url']]
    parts = urlsplit(result['url'])
    assert (parts.scheme, parts.netloc, parts.path, parts.fragment) == ('https', host, path, '')
    assert parse_qs(parts.query) == {'q': [TERM]}
    assert result['scope'] == paper.MODES[source] and '首页' in result['scope']
    assert isinstance(paper.HOSTS, frozenset) and host in paper.HOSTS


@pytest.mark.parametrize('source,body', [(NEWS, news([])), (PAPER, edition())])
def test_verified_no_hits(source, body):
    assert paper.query(source, TERM, lambda _: body.encode())['rows'] == []


@pytest.mark.parametrize('source,body', [
    (NEWS, news([], 1)), (NEWS, news([DOC], 0)), (NEWS, news([], term='别的词')),
    (NEWS, news([dict(DOC, createtime='2024-02-30 12:34:56')])),
    (NEWS, news([dict(DOC, url=NEWS_URL.replace('.cn/', '.cn.evil.invalid/'))])),
    (NEWS, news([dict(DOC, url=NEWS_URL + '?next=https://evil.invalid')])),
    (PAPER, edition('', '<b>[1]</b>')), (PAPER, edition('搜索服务繁忙')),
    (PAPER, edition(ITEM.replace('content_123.htm', 'content_999.htm'), '<b>[1]</b>')),
    (PAPER, edition(ITEM.replace('html/2024-', '//evil.invalid/2024-'), '<b>[1]</b>')),
    (PAPER, edition(ITEM.replace('>2024-02-29<', '>2024-03-01<'), '<b>[1]</b>')),
    (PAPER, edition(ITEM.replace('lblSourceUrl', 'lblUnknown') + ITEM, '<b>[1]</b>')),
    (PAPER, edition(term='别的词')), (PAPER, edition().removesuffix('</html>')),
])
def test_malformed_or_unattributable_not_no_hits(source, body):
    with pytest.raises(ValueError):
        paper.query(source, TERM, lambda _: body.encode())


@pytest.mark.parametrize('source', [NEWS, PAPER])
def test_denial_does_not_trigger_another_route(source):
    calls = []

    def denied(url):
        calls.append(url)
        raise PermissionError('HTTP 403')

    with pytest.raises(PermissionError, match='403'):
        paper.query(source, TERM, denied)
    assert len(calls) == 1
    with pytest.raises(ValueError):
        paper.query(source, TERM, lambda _: b'<html>access denied</html>')
    with pytest.raises(ValueError):
        paper.query(source, '  ', lambda _: pytest.fail('blank term sent'))
