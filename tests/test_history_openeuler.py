from datetime import date
from hashlib import sha256

import httpx
import pytest

import history.openeuler as oe


DAY = date(2022, 4, 2)
PATH = '/zh/news/20220402'
URL = 'https://www.openeuler.org' + PATH
TITLE = '社区正式发布测试版'
TEXT = '第一段。\n\n第二段。\n\n贡献单位：测试社区。'
POLICY = '测试条款：允许有权授权的内容进行模型训练，不包括第三方内容。'
ROBOTS = 'User-agent:*\nContent-Signal: ai-train=yes,search=yes,ai-input=yes\nAllow: /'


def digest(s):
    return sha256(s.encode()).hexdigest()


def html(body, head=''):
    return f'<html lang="zh"><head>{head}</head><body><main>{body}</main><footer><a href="{oe.POLICY}">法律声明</a></footer></body></html>'


@pytest.fixture
def pages(monkeypatch):
    article = html(f'<div class="markdown"><div class="news-markdown-detail"><div class="markdown-body-title"><h1 class="page-title">{TITLE}</h1><div class="info"><span class="author">openEuler</span><span class="date">{DAY}</span></div></div><div><div><p>第一段。</p><p>第二段。<img alt="must not retain" src="https://unrelated.invalid/p.jpg"></p><p>贡献单位：测试社区。</p></div></div></div></div>')
    monkeypatch.setattr(oe, 'ROBOTS_SHA', digest(ROBOTS))
    monkeypatch.setattr(oe, 'POLICY_SHA', digest(POLICY))
    story = oe.CATALOG[str(DAY)]._replace(title=TITLE, text_sha=digest(TEXT), frame_sha=digest(f'{TITLE} openEuler {DAY} 第一段。 第二段。 贡献单位：测试社区。'))
    monkeypatch.setitem(oe.CATALOG, str(DAY), story)
    return {oe.ROBOTS: httpx.Response(200, text=ROBOTS), oe.POLICY: html(f'<div class="markdown-statement">{POLICY}</div>'),
            oe.LLMS: httpx.Response(200, text=f'- [story]({URL}): report'), URL: article}


def run(pages, day=DAY):
    calls = []
    def serve(req):
        calls.append(str(req.url)); value = pages[str(req.url)]
        return value if isinstance(value, httpx.Response) else httpx.Response(200, html=value)
    with httpx.Client(transport=httpx.MockTransport(serve), follow_redirects=True) as client:
        return oe.fetch(client, day), calls


def test_complete_narrative_and_org_credits(pages):
    rows, calls = run(pages)
    assert calls == [oe.ROBOTS, oe.POLICY, oe.LLMS, URL]
    row, = rows
    assert (row['text'], row['title'], row['date']) == (TEXT, TITLE, str(DAY))
    assert row['material'] == 'full_text' and row['body_complete'] is True
    assert row['use_status'] == 'publisher_ai_training_authorized' and row['rights_url'] == oe.POLICY
    assert row['text_sha256'] == digest(TEXT) and row['policy_sha256'] == digest(POLICY)
    assert URL in row['attribution'] and row['author'] == 'openEuler' and row['changes']
    assert oe.reviewed_row(row)
    for key in ('url','text','title','license','date','policy_sha256','attribution','text_sha256','use_status'):
        assert not oe.reviewed_row(dict(row, **{key:'wrong'}))
    assert not oe.reviewed_row(dict(row, body_complete=1))


@pytest.mark.parametrize('where,old,new', [
    ('article','第二段。','第二段。新增未审核的段落。'), ('article','第一段。','转载自未授权媒体。'),
    ('article','>openEuler<','>伙伴公司<'), ('article','2022-04-02','2022-04-01'),
    ('article',TITLE,'测试教程'), ('article','</head>','<meta name="robots" content="noarchive"></head>'),
    ('article','</head>','<link rel="license" href="https://other.invalid"></head>'),
    ('article','法律声明','替代许可'), ('article','</main>','<div class="markdown">另一个正文</div></main>'),
    ('policy',POLICY,POLICY+'停止训练许可。'),
])
def test_never_accepts_unreviewed_page_or_policy(pages, where, old, new):
    key = URL if where == 'article' else oe.POLICY
    assert old in pages[key]
    pages[key] = pages[key].replace(old,new)
    with pytest.raises((ValueError, PermissionError)):
        run(pages)


@pytest.mark.parametrize('response', [httpx.Response(403), httpx.Response(302,headers={'location':'https://other.invalid'}),
                                      httpx.Response(200, html='incomplete'), httpx.Response(200, html='x'*(1024**2+1)),
                                      httpx.Response(200, html='denied', headers={'X-Robots-Tag':'noindex'}),
                                      httpx.Response(200, html='denied', headers={'Content-Signal':'ai-train=no'})])
def test_no_alternate_transport(pages,response):
    pages[URL] = response
    with pytest.raises((ValueError,PermissionError,httpx.HTTPStatusError)):
        run(pages)


def test_robots_and_index_must_still_allow_article(pages):
    pages[oe.LLMS] = httpx.Response(200, text=f'- [foreign]({URL}.elsewhere): report')
    with pytest.raises(ValueError): run(pages)
    pages[oe.ROBOTS] = httpx.Response(200,text=ROBOTS.replace('ai-train=yes','ai-train=no'))
    with pytest.raises(PermissionError): run(pages)


def test_schedule_only_reviewed_dates_no_slug_guess():
    assert run({}, date(2023,3,3)) == ([],[])
    assert {'2021-07-15','2021-12-31','2022-04-02','2023-02-27','2025-04-16','2026-01-23'} <= oe.DATES
    assert min(oe.DATES) == '2019-10-01' and max(oe.DATES) == '2026-10-01'
    assert {'2020-09-30','2020-12-28','2022-06-22','2024-12-29'} <= oe.DATES
    assert not {'2019-09-18','2020-01-01'} & oe.DATES  # Promotion and report with personal credits.
    assert len(oe.DATES) == len({s.path for s in oe.CATALOG.values()}) == len({s.text_sha for s in oe.CATALOG.values()})


@pytest.mark.parametrize('stamp,kind,slug', [
    ('2023-01-11', 'event_report', '20230113-领先'),
    ('2023-08-30', 'community_change', '20230901-RISC-V'),
    ('2023-09-14', 'community_change', '20230915-txy'),
    ('2023-11-17', 'community_change', '20231120-os'),
    ('2023-11-19', 'community_change', '20231120-cv'),
    ('2023-11-23', 'community_change', '20231127-ka'),
    ('2023-12-18', 'event_report', '20231229-lx'),
    ('2023-12-22', 'event_report', '20231229-yxxm'),
    ('2024-06-06', 'release_report', '20240612-24'),
    ('2024-09-30', 'event_report', '20240930-rc'),
])
def test_completed_decisions_and_ceremonies_use_publication_day(stamp,kind,slug):
    story = oe.CATALOG[stamp]
    assert story.kind == kind and slug in story.path and stamp in oe.DATES
    assert story.author == 'openEuler'


def test_review_queue_hashes_new_urls_but_never_fetches_or_stores_their_text(pages):
    pending = oe.HOST + '/zh/news/unreviewed'
    text = f'- [approved]({URL}): reviewed\n- [private name]({pending}): private prose'
    pages[oe.LLMS] = httpx.Response(200,text=text)
    calls = []
    def serve(req):
        calls.append(str(req.url))
        obj = pages[str(req.url)]
        return obj if isinstance(obj,httpx.Response) else httpx.Response(200,html=obj)
    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        result = oe.catalog(client)
        assert (result['total'],result['reviewed'],result['unreviewed']) == (2,1,1)
        assert result['unreviewed_ids'] == [digest(pending)] and result['index_sha256'] == digest(text)
        assert pending not in str(result) and 'private' not in str(result)
        assert len(oe.fetch(client, DAY)) == 1
        assert calls == [oe.ROBOTS,oe.POLICY,oe.LLMS,URL]
    pages[oe.LLMS] = httpx.Response(200,text=text+'\n'+text)
    with httpx.Client(transport=httpx.MockTransport(serve)) as client, pytest.raises(ValueError,match='Duplicate'):
        oe.catalog(client)


@pytest.mark.parametrize('stamp', ['2019-10-01','2023-02-27'])
def test_blog_needs_own_notice_not_a_generic_site_license(pages,monkeypatch,stamp):
    day = date.fromisoformat(stamp)
    story = oe.CATALOG[stamp]
    byline = 'openEuler Community' if stamp == '2019-10-01' else 'openEuler'
    url = oe.HOST + story.path
    xml = f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>{url}</loc></url></urlset>'
    pages[oe.SITEMAP] = httpx.Response(200,text=xml,headers={'Content-Type':'application/xml'})
    notice = f'<div class="copyright"><a href="{oe.CC}">CC-BY-SA 4.0</a></div>'
    pages[url] = pages[URL].replace(str(DAY),stamp).replace('</div></main>',notice+'</div></main>').replace('>openEuler<',f'>{byline}<')
    monkeypatch.setitem(oe.CATALOG,stamp,story._replace(title=TITLE,text_sha=digest(TEXT),frame_sha=digest(f'{TITLE} {byline} {day} 第一段。 第二段。 贡献单位：测试社区。 CC-BY-SA 4.0')))
    row, = run(pages,day)[0]
    assert row['license_url'] == oe.CC and oe.reviewed_row(row)
    assert row['author'] == byline and f'— {byline},' in row['attribution']
    assert not oe.reviewed_row(dict(row,author='Community partner'))
    pages[url] = pages[url].replace(oe.CC, 'https://other.invalid')
    with pytest.raises(PermissionError): run(pages,day)
    pages[oe.SITEMAP] = httpx.Response(200,text=xml.replace(url,url+'-other'),headers={'Content-Type':'application/xml'})
    with pytest.raises(ValueError): run(pages,day)
