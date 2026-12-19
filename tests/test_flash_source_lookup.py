from hashlib import sha256
from urllib.parse import quote

import httpx
import pytest

from flash.source_lookup import inspect_seed

URL = 'https://flash.jin10.com/detail/123'
ARTICLE = 'https://news.cctv.com/2026/12/05/ARTIabc123.shtml'
TITLE = '福建省政府已成立调查组'
SEED = dict(source='jin10-flash', url=URL, title='快讯', text='', code='123', published_at=None)
HEAD = f'<link rel="canonical" href="{URL}"><meta property="og:title" content="公开标题">'


def run(*pages, **seed):
    calls = []
    def respond(request):
        assert request.method == 'GET'
        assert not {'cookie', 'authorization', 'x-api-key'} & set(request.headers)
        if str(request.url) == URL and request.headers.get('user-agent') != f'python-httpx/{httpx.__version__}':
            return httpx.Response(500)
        calls.append(str(request.url))
        status, body = pages[len(calls)-1]
        return httpx.Response(status, stream=httpx.ByteStream(body.encode()))
    with httpx.Client(transport=httpx.MockTransport(respond), auth=('a','b'),
                      headers={'x-api-key':'secret'}, cookies={'sid':'secret'}) as client:
        result = inspect_seed(client, SEED | seed)
    assert [s['url'] for s in result['steps']] == calls
    return result


def test_detail_scoped_evidence():
    page = HEAD + '<div class="detail-content">摘要<span hidden>不可见</span>（央视新闻）</div><aside>来源：推荐</aside>'
    r = run((200, page))
    assert r['outcome'] == 'same_source' and r['summary'] == '摘要（央视新闻）'
    assert r['attribution'] == '央视新闻' and r['native_id'] == '123'
    assert r['steps'][0]['sha256'] == sha256(page.encode()).hexdigest()


def test_unrelated_subscription_navigation_is_not_an_article_paywall():
    r = run((200, HEAD + '<a href="/vip">VIP专区</a><div class="detail-content">公开快讯正文</div>'))
    assert r['outcome'] == 'same_source' and r['summary'] == '公开快讯正文'


def test_identity_required():
    assert run((200, HEAD.replace('/123','/124')))['outcome'] == 'unknown'


def test_vip_title_only():
    r = run((200, HEAD + '<div class="detail-content">VIP专享 隐私</div>'))
    assert r['outcome'] == 'restricted' and r['public_title'] == '公开标题'
    assert '隐私' not in str(r)


def test_invalid_url_never_fetched():
    assert run(url=URL+'?id=123')['outcome'] == 'error'


@pytest.mark.parametrize('status', [401,403,429,503])
def test_stops_batch(status):
    assert run((status,''))['stop_batch']


def test_exact_search_and_article():
    link = 'https://search.cctv.com/link_p.php?targetpage='+quote(ARTICLE,safe='')
    search = f'<a href="{link}">{TITLE}</a>'
    citation = 'http://ysxw.cctv.cn/article.html?item_id=123'
    page = f'<h1>{TITLE}</h1><p>来源：<a href="{citation}">央视新闻</a></p>'
    seed = dict(title=f'【{TITLE}】', text='报道。（央视新闻）')
    r = run((200, search),(200, page), **seed)
    assert r['outcome'] == 'matched_article' and r['citation'] == citation
    assert run((200,search.replace(TITLE,TITLE+'续')), **seed)['outcome'] == 'unknown'
    assert run((200,search),(200,page.replace(TITLE,'其它')), **seed)['outcome'] == 'unknown'
