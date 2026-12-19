from datetime import date
import json

import httpx
import pytest

from history.openbody import fetch

DAY = date(2019, 2, 14)
ZH = 'https://zht.globalvoices.org'
EN = 'https://globalvoices.org'
INDEX = ZH + '/category/world/east-asia/china/?m=201902'
URL = ZH + '/2019/02/14/27654/'
ORIGINAL = EN + '/2018/10/06/example-report/'
CC = 'https://creativecommons.org/licenses/by/3.0/'
PROSE = '記者查核了兩地的公開紀錄，說明這項政策的生效日期，以及它對當地居民的影響。'


def archive():
    return f'''<html lang="zht"><body class="archive date category-china">
    <h2 class="archive-title">China 中國 · 二月, 2019</h2>
    <li class="archive-month-link"><a href="{INDEX}">二月 2019</a><span class="archive-month-count">1 篇作品</span></li>
    <div class="post-archive"><article class="gv-post-promo-card"><h3 class="post-title"><a rel="bookmark" href="{URL}">歷史報導</a></h3>
    <span class="datestamp">14 二月 2019</span></article></div></body></html>'''


def credit(label, url, name):
    return f'<div class="contributor-name"><span class="credit-label">{label}</span><a class="user-link" href="{url}">{name}</a></div>'


def article(zh=True, body=''):
    url, lang, stamp = (URL, 'zht', '2019-02-14T00:24:29+0800') if zh else (ORIGINAL, 'en', '2018-10-06T15:00:01+0000')
    label = '作者 (English)' if zh else 'Written by'
    credits = credit(label, EN + '/author/nevin-thompson/', 'Nevin Thompson')
    if zh:
        credits += credit('譯者 (繁體中文)', ZH + '/author/translation/', '翻譯組')
    return f'''<html lang="{lang}"><head><link rel="canonical" href="{url}">
    <meta property="article:published_time" content="{stamp}"></head><body>
    <div class="post-header"><h2 class="post-title">{'歷史報導' if zh else 'An original report'}</h2>
    <span class="post-translation-{'en' if zh else 'zht'}"><a href="{ORIGINAL if zh else URL}">Edition</a></span></div>
    <div class="full-article"><div class="post category-china"><div class="entry-container"><div class="entry">{body or ('<p>'+ (PROSE if zh else 'The reporter verified the dates in the official records.') +'</p>')}</div></div>
    <div class="postfooter-credits">{credits}<div class="license"><a rel="license" href="{CC + ('deed.zh_TW' if zh else '')}">CC</a></div></div></div></div>
    <footer><a rel="license" href="{CC}">Site default</a></footer></body></html>'''


def run(pages, day=DAY):
    calls = []
    def serve(request):
        url = str(request.url)
        calls.append(url)
        obj = pages[url]  # An unexpected destination is a test failure.
        return obj if isinstance(obj, httpx.Response) else httpx.Response(200, html=obj)
    with httpx.Client(transport=httpx.MockTransport(serve), follow_redirects=True) as client:
        return fetch(client, day), calls


def test_retained_prose_has_edition_rights_and_attribution_not_archive_snippet():
    excluded = '''<figure><img alt="PHOTO"/><figcaption>CAPTION</figcaption></figure>
    <blockquote><p>QUOTE</p></blockquote><p>她說：「QUOTE」。</p><p class="wp-caption-text">CAPTION。</p>
    <div><p>EMBED</p></div><p>譯者：乙</p>'''
    rows, calls = run({INDEX: archive(), URL: article(body=f'<p>{PROSE}</p>'+excluded), ORIGINAL: article(False)})
    row, = json.loads(json.dumps(rows))
    assert calls == [INDEX, URL, ORIGINAL]
    assert (row['key'], row['title'], row['text']) == ('gv:zht:27654', '歷史報導', PROSE)
    assert (row['material'], row['body_complete'], row['use_status']) == ('excerpt', False, 'CC-BY-3.0')
    assert row['rights_url'] == CC and row['original_url'] == ORIGINAL and row['url'] == URL
    assert all(x in row['attribution'] for x in ['Nevin Thompson', '翻譯組', '乙', URL, ORIGINAL])
    assert (row['date'], row['published_at_precision'], row['edition']) == ('2019-02-14', 'second', 'zh-Hant')
    assert row['published_at_raw'] == '2019-02-14T00:24:29+0800'
    assert row['original_published_at'].startswith('2018-10-06') and row['evidence_basis']


def test_full_text_only_when_every_entry_node_is_plain_editorial_prose():
    rows, _ = run({INDEX: archive(), URL: article(), ORIGINAL: article(False)})
    assert [(r['text'], r['material'], r['body_complete']) for r in rows] == [(PROSE, 'full_text', True)]


@pytest.mark.parametrize('which,old,new', [
    (INDEX,'14 二月','13 二月'), (INDEX,'1 篇作品','3 篇作品'), (INDEX,'二月, 2019','二月, 2020'),
    (INDEX,URL,URL+'?tracking=1'), (INDEX,URL,'https://zht.globalvoices.org.example.org/2019/02/14/27654/'),
    (INDEX,'gv-post-promo-card','other'), (URL,'category-china','other'), (URL,'00:24:29+0800','00:24:29'),
    (URL,'2019-02-14T','2019-02-13T'), (URL,'href="'+URL,'href="'+URL+'bad'), (URL,'歷史報導','別的新聞'),
    (URL,'class="entry"','class="unknown"'), (ORIGINAL,'post-translation-zht','post-translation-ja'),
    (ORIGINAL,'Nevin Thompson','Another writer'), (ORIGINAL,'</html>',''),
])
def test_damaged_or_mismatched_evidence_fails_closed(which,old,new):
    pages = {INDEX: archive(), URL: article(), ORIGINAL: article(False)}
    assert old in pages[which]
    pages[which] = pages[which].replace(old, new)
    with pytest.raises(ValueError):
        run(pages)


@pytest.mark.parametrize('which,old,new', [
    (URL, ORIGINAL, 'https://partner.example/2018/10/06/story/'),
    (URL, '/author/nevin-thompson/', '/author/hong-kong-free-press/'),
    (URL, 'class="license"', 'class="no-article-license"'),
    (ORIGINAL, CC, 'https://creativecommons.org/licenses/by-nc/3.0/'),
    (ORIGINAL, 'The reporter', 'Originally published by our partner. The reporter'),
    (URL, PROSE, '這篇文章由其他媒體授權轉載。'),
])
def test_excludes_unconfirmed_rights_and_never_follows_partners(which, old, new):
    pages = {INDEX: archive(), URL: article(), ORIGINAL: article(False)}
    pages[which] = pages[which].replace(old, new)
    rows, calls = run(pages)
    assert rows == [] and calls == [INDEX, URL] + ([ORIGINAL] if which == ORIGINAL else [])


def test_empty_day_is_valid_only_on_verified_month_and_redirect_never_followed():
    assert run({INDEX: archive()}, date(2019, 2, 13)) == ([], [INDEX])
    with pytest.raises(httpx.HTTPStatusError):
        run({INDEX: httpx.Response(302, headers={'Location':'https://elsewhere.example/'})})
    with pytest.raises(ValueError):
        run({INDEX: '<html>no verified archive</html>'})
    with pytest.raises(ValueError):
        run({INDEX: archive(), URL: article(body='<p></p>'), ORIGINAL: article(False)})


def test_oversized_month_or_too_many_stories_never_fetches_an_article():
    page = archive()
    first = page.index('<article ')
    end = page.index('</article>') + len('</article>')
    card = page[first:end]
    three = ''.join(card.replace('27654', str(i)) for i in (1, 2, 3))
    with pytest.raises(ValueError, match='budget'):
        run({INDEX: page.replace(card, three).replace('1 篇作品', '3 篇作品')})
    with pytest.raises(ValueError, match='Oversized'):
        run({INDEX: 'x' * (1024 * 1024 + 1)})


def test_approved_article_with_only_quoted_or_media_material_is_not_a_body():
    rows, _ = run({INDEX: archive(), URL: article(body='<blockquote><p>引文。</p></blockquote>'),
                   ORIGINAL: article(False)})
    assert rows == []


def test_plain_paragraph_after_quote_introduction_is_not_editorial_copy():
    body = f'<p>{PROSE}</p><p>讀者寫道：</p><p>這是一段沒有標上引號的信件原文。</p>'
    rows, _ = run({INDEX: archive(), URL: article(body=body), ORIGINAL: article(False)})
    assert [(r['text'], r['body_complete']) for r in rows] == [(PROSE, False)]
