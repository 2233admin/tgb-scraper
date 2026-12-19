from datetime import date
import gzip
from hashlib import sha256
import json

import httpx
import pytest

import history.voa_markets as markets
from history.voa_original import HOST, NS, URL as PREVIOUS

DAY = date(2018, 4, 25)
URL = HOST + '/a/us-stock-20180424/4363228.html'
INDEX = HOST + '/sitemap_412_5.xml.gz'
TITLE = '美国股市周二大幅走低'
AUTHOR = '韦恩·李'
PROFILE = '/author/韦恩·李/mr__y'
UTC = '2018-04-24 21:56:24Z'
LOCAL = '2018-04-25T05:56:24+08:00'
TEXT = '美国股市测试段落，检查第一段。\n\n第二段讨论债券。'


@pytest.fixture(autouse=True)
def synthetic_pin(monkeypatch):
    # Don't redistribute the reviewed reports in test fixtures.
    story = markets._BY_URL[URL]._replace(digest=sha256(TEXT.encode()).hexdigest())
    monkeypatch.setitem(markets._BY_URL, URL, story)


def page():
    ld = {'@type': 'NewsArticle', 'headline': TITLE, 'inLanguage': 'zh-CN', 'url': URL,
          'mainEntityOfPage': URL, 'isAccessibleForFree': True, 'datePublished': UTC,
          'dateModified': '2018-04-24 21:58:24Z', 'articleSection': '经济&#183;金融&#183;贸易',
          'publisher': {'@type': 'NewsMediaOrganization', 'name': '美国之音中文网', 'url': HOST},
          'author': {'@type': 'Person', 'name': AUTHOR, 'url': HOST + PROFILE}}
    analytics = dict(article_uid='4363228', page_title=TITLE, url=URL, page_type='article',
                     domain='www.voachinese.com', language_service='voa mandarin', entity='voa',
                     copied='no', copied_article='not set', copied_title='not set', byline=AUTHOR,
                     pub_datetime=UTC)
    fields = ','.join(f'{key}:{json.dumps(value, ensure_ascii=False)}' for key, value in analytics.items())
    paras = ''.join('<p>' + p + '</p>' for p in TEXT.split('\n\n'))
    return f'''<html lang="zh"><head><title>{TITLE}</title><link rel="canonical" href="{URL}">
    <meta property="og:site_name" content="美国之音"><meta property="og:url" content="{URL}">
    <script type="application/ld+json">{json.dumps(ld, ensure_ascii=False)}</script>
    <script>var analyticsData = Object.assign(embedProperties, {{{fields}}});</script></head><body>
    <main><h1>{TITLE}</h1><div class="publishing-details"><a href="{PROFILE}">{AUTHOR}</a>
    <time pubdate datetime="{LOCAL}">2018年4月25日 05:56</time></div>
    <div id="article-content"><div class="wsw">{paras}<p> </p>
    <div class="wsw__embed"><figure class="media-image"><img src="https://example.org/photo">
    <figcaption><p>通讯社图片说明</p></figcaption></figure></div></div></div></main>
    <nav><p>最新新闻</p></nav><div class="wsw"><p>作者简介</p></div></body></html>'''


def fetch(html, *, listed=URL, headers=None, status=200, calls=None):
    def serve(request):
        url = str(request.url)
        if calls is not None:
            calls.append(url)
        assert request.method == 'GET'
        if url == INDEX:
            xml = f'<urlset xmlns="{NS[1:-1]}"><url><loc>{listed}</loc></url></urlset>'
            return httpx.Response(200, content=gzip.compress(xml.encode()))
        assert url == URL and request.headers['Accept-Encoding'] == 'identity'
        return httpx.Response(status, headers=headers or {'Content-Type': 'text/html'},
                              stream=httpx.ByteStream(html.encode()))

    with httpx.Client(transport=httpx.MockTransport(serve), follow_redirects=True) as client:
        return markets.fetch(client, DAY)


def test_complete_row_is_readable_and_not_training():
    html = page()
    calls = []
    row, = fetch(html, calls=calls)
    assert calls == [INDEX, URL]
    assert row['url'] == URL and row['key'] == 'voa:4363228'
    assert row['title'] == TITLE and row['author'] == AUTHOR and row['publisher'] == '美国之音中文网'
    assert row['text'] == TEXT and row['body_complete'] is True and row['material'] == 'full_text'
    assert row['text_sha256'] == sha256(TEXT.encode()).hexdigest()
    assert row['response_sha256'] == sha256(html.encode()).hexdigest()
    assert row['date'] == DAY.isoformat() and row['published_at'] == LOCAL and row['published_at_raw'] == UTC
    assert row['use_status'] == 'reference_cache_only' and row['training_eligible'] is False
    assert row['taxonomy'] == 'markets-17-v2' and {'美股', '债券'} <= set(row['topic_evidence'])


def test_unreviewed_days_and_urls_never_fetched():
    assert set(markets.fetch.reviewed_dates) == set(markets.CATALOG)
    assert markets.fetch(None, date(2018, 4, 24)) == []  # slug/UTC date, not the publication day
    catalog = [u for urls in markets.CATALOG.values() for u in urls]
    assert len(catalog) == len(set(catalog)) >= 5
    assert all(markets.allowed_url(httpx.URL(u)) for u in [INDEX, *catalog])
    for u in (PREVIOUS, URL+'?page=1', URL+'#print', URL.replace('www.', 'amp.'), INDEX.replace('_5', '_6')):
        assert not markets.allowed_url(u)
    calls = []
    with pytest.raises(ValueError, match='sitemap'):
        fetch(page(), listed=PREVIOUS, calls=calls)
    assert calls == [INDEX]


@pytest.mark.parametrize(('old', 'new'), [
    ('rel="canonical" href="'+URL, 'rel="canonical" href="'+PREVIOUS),
    ('<h1>'+TITLE, '<h1>另一篇报道'), ('content="美国之音"', 'content="另一网站"'),
    ('"inLanguage": "zh-CN"', '"inLanguage": "en"'),
    ('"name": "美国之音中文网"', '"name": "其他媒体"'),
    (f'>{AUTHOR}</a>', '>路透社</a>'), ('byline:"'+AUTHOR, 'byline:"其他作者'),
    ('copied:"no"', 'copied:"yes"'), ('"isAccessibleForFree": true', '"isAccessibleForFree": false'),
    ('article_uid:"4363228"', 'article_uid:"123"'),
    (LOCAL, '2018-04-24T21:56:24Z'), (UTC, '2018-04-25 21:56:24Z'),
    (TEXT.split('\n\n')[-1], ''), ('<p> </p>', '<aside>未经核实的新段落</aside>'),
    ('</h1>', '</h1><p>本文并非由美国之音制作。</p>'),
    ('</main>', '<div class="paywall">订阅后阅读</div></main>'),
    ('</main>', '<form id="captcha"></form></main>'),
])
def test_changed_evidence_cannot_be_cached(old, new):
    html = page()
    assert old in html
    with pytest.raises(ValueError):
        fetch(html.replace(old, new))


@pytest.mark.parametrize(('status', 'headers', 'body'), [
    (302, {'Location': 'https://example.org/reprint'}, ''),
    (200, {'Content-Type': 'application/json'}, '{}'),
    (200, {'Content-Type': 'text/html'}, '<html>请完成验证码</html>'),
    (200, {'Content-Type': 'text/html'}, 'x' * (512 * 1024 + 1)),
])
def test_no_redirects_challenges_non_html_or_large_pages(status, headers, body):
    with pytest.raises((ValueError, httpx.HTTPStatusError)):
        fetch(body, status=status, headers=headers)
