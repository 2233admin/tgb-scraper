import hashlib
import json
import sqlite3
from datetime import date, datetime
from pathlib import Path
from uuid import UUID

import httpx
import pytest


def test_paper_uses_print_date_and_keeps_body_out_of_reference_index(tmp_path):
    import pull_cn_news as roll

    url = 'https://paper.people.com.cn/rmrb/pc/content/202611/27/content_30193323.html'
    doc = '''<meta name="publishdate" content="2013-07-17"><title>报道标题</title>
        <span class="newstime">2026年11月27日 Fri</span>
        <div class="article"><h1><p>报道标题</p></h1>
        <p class="sec"><span class="newstime">2026年11月27日</span></p>
        <div id="ozoom"><p>正文专用标记千里之行始于足下。</p></div></div>'''
    row = roll.parse_article('rmrb', url, doc, date(2026, 11, 27))
    db = tmp_path / 'reference.sqlite'
    with sqlite3.connect(db) as con:
        assert roll._write_articles(con, [row]) == 1
        assert roll._write_articles(con, [row]) == 0
        [(origin, published_at, precision, rights)] = con.execute(
            'select attribution, published_at, precision, use_status from articles'
        ).fetchall()
        assert (origin, published_at, precision, rights) == ('人民日报', '2026-11-27', 'day', 'reference_only')
        assert '正文专用标记' not in ''.join(con.iterdump())

    wire = roll.parse_article('rmrb', url, doc.replace('正文专用标记', '新华社北京11月26日电（记者张三）'), date(2026, 11, 27))
    with sqlite3.connect(db) as con:
        assert roll._write_articles(con, [wire]) == 1
        assert roll._write_articles(con, [wire]) == 0
        assert con.execute('select attribution from articles').fetchall() == [('新华社',)]


def test_xinhua_repost_retains_attribution_and_rejects_date_mismatch():
    import pytest
    import pull_cn_news as roll

    url = 'https://www.news.cn/politics/20261127/ce221c1fd7fa4262af534229765edb18/c.html'
    doc = '''<meta name="publishdate" content="2026-11-27">
        <meta name="source" content="新华网"><div class="source">来源：微言教育</div>
        <span class="time">10:24:34</span><h1>辟谣条目</h1>
        <span id="detailContent"><p>作者用公开事实逐条回应网络传言。</p></span>'''
    row = roll.parse_article('xinhua', url, doc, date(2026, 11, 27))
    assert row[2:5] == ('2026-11-27T10:24:34+08:00', 'second', '微言教育')
    with pytest.raises(ValueError, match='date'):
        roll.parse_article('xinhua', url, doc.replace('2026-11-27', '2026-11-26'), date(2026, 11, 27))
    with pytest.raises(ValueError, match='body'):
        roll.parse_article('xinhua', url, doc.replace('作者用公开事实逐条回应网络传言。', '辟谣条目'), date(2026, 11, 27))


@pytest.mark.parametrize('other_canonical', [
    'https://www.news.cn/politics/20200110/bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb/c.html',
    '../bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb/c.html?from=list#top',
], ids=['absolute', 'relative-query'])
def test_xinhua_canonical_mismatch_preserves_verified_reference(tmp_path, monkeypatch, other_canonical):
    import pull_cn_news as roll
    from cnnews.history import as_of, read_run

    path = tmp_path / 'reference.sqlite'
    monkeypatch.setattr(roll, 'NEWS_DB', path)
    url = 'https://www.news.cn/politics/20200110/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/c.html'

    def refresh(run, canonical, title):
        def serve(request):
            if str(request.url) == roll.LISTS['xinhua'][0]:
                return httpx.Response(200, text=f'<a href="{url}">Story A</a>')
            assert str(request.url) == url
            return httpx.Response(200, text=f'''<head><link rel="canonical" href="{canonical}">
                <meta name="publishdate" content="2020-01-10"></head><body><h1>{title}</h1>
                <div class="source">来源：新华网</div><span class="time">10:24:34</span>
                <div id="detailContent"><p>Article text.</p></div></body>''')

        with httpx.Client(transport=httpx.MockTransport(serve)) as client:
            roll._refresh_source(client, 'xinhua', date(2020, 1, 10), run, 'fixture')
        return read_run(path, run)['sources']['xinhua']

    same_id_alias = '/20200110/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/c.html?from=home#top'
    first = refresh('first', same_id_alias, 'Story A')
    assert first['outcomes'] == {url: ['verified', None]}
    first_cutoff = datetime.fromisoformat(first['checked_at'])
    original = as_of(path, first_cutoff)['articles']
    assert [(r['url'], r['title'], r['run_id']) for r in original] == [(url, 'Story A', 'first')]

    later = refresh('later', other_canonical, 'Story B')
    assert later['candidates'] == [url]
    with sqlite3.connect(path) as db:
        [(stored_url, title)] = db.execute('SELECT url, title FROM articles')
    assert stored_url == url
    outcome, reason = later['outcomes'][url]
    assert (title, outcome) == ('Story A', 'failed')
    assert reason and 'canonical' in reason.lower()
    assert later['counts'] == dict(discovered=1, verified=0, writes=0, errors=[f'{url}: {reason}'])
    assert as_of(path, first_cutoff)['articles'] == original
    assert as_of(path, datetime.fromisoformat(later['checked_at']))['articles'] == original


def test_xinhua_video_only_item_is_a_reference_but_an_empty_article_is_not(tmp_path):
    import pull_cn_news as roll

    url = 'https://www.news.cn/politics/20261127/ce221c1fd7fa4262af534229765edb18/c.html'
    doc = '''<meta name="publishdate" content="2026-11-27">
        <div class="source">来源：新华网</div><span class="time">10:24:34</span>
        <h1>公开资讯视频</h1><span id="detailContent"><p>
        <span class="pageVideo" video_src="https://example.test/video.mp4"></span></p></span>'''
    row = roll.parse_article('xinhua', url, doc, date(2026, 11, 27))
    with sqlite3.connect(tmp_path / 'reference.sqlite') as db:
        assert roll._write_articles(db, [row]) == 1
        assert db.execute('SELECT title, attribution, rights_url, use_status FROM articles').fetchone() == (
            '公开资讯视频', '新华网', roll.RIGHTS['xinhua'], 'reference_only')
        assert 'video.mp4' not in ''.join(db.iterdump())
    for invalid in (doc.replace('pageVideo', 'other'), doc.replace('video_src=', 'unused=')):
        with pytest.raises(ValueError, match='body'):
            roll.parse_article('xinhua', url, invalid, date(2026, 11, 27))


def test_newspaper_discovery_excludes_editor_credit_not_news():
    import pull_cn_news as roll

    base = 'https://paper.people.com.cn/rmrb/pc/content/202611/27/'
    doc = f'''<html><body>
        <a href="{base}content_30193323.html">正常报道</a>
        <a href="{base}content_30193324.html">本版责编：编辑甲</a>
        </body></html>'''
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, text=doc))) as client:
        assert roll.discover(client, 'rmrb', date(2026, 11, 27)) == [base + 'content_30193323.html']


def test_qiushi_page_without_a_clock_time_keeps_its_day_and_source():
    import pull_cn_news as roll

    url = 'https://www.qstheory.cn/20261128/07cb338100f4471c8fbebb540f9c955c/c.html'
    doc = '''<meta name="publishdate" content="2026-11-28"><meta name="source" content="新华网">
        <span class="pubtime">发表于 2026-11-28</span><h1>青年悦读汇</h1>
        <div id="detailContent"><p>导读嘉宾介绍与正文摘要。</p></div>'''
    row = roll.parse_article('qiushi', url, doc, date(2026, 11, 28))
    assert row[2:5] == ('2026-11-28', 'day', '新华网')


def test_qiushi_page_with_a_clock_time_keeps_second_precision():
    import pull_cn_news as roll

    url = 'https://www.qstheory.cn/20261128/07cb338100f4471c8fbebb540f9c955c/c.html'
    doc = '''<meta name="publishdate" content="2026-11-28">
        <span class="appellation">来源：新华网</span><span class="pubtime">2026-11-28 08:54:10</span>
        <h1>青年悦读汇</h1><div id="detailContent"><p>导读嘉宾介绍与正文摘要。</p></div>'''
    row = roll.parse_article('qiushi', url, doc, date(2026, 11, 28))
    assert row[2:5] == ('2026-11-28T08:54:10+08:00', 'second', '新华网')


def test_newspaper_falls_back_to_the_latest_published_edition():
    from httpx import MockTransport, Response
    import pull_cn_news as roll

    requested = []

    def edition(request):
        requested.append(str(request.url))
        if '/30/' in request.url.path:
            return Response(404)
        return Response(200, text='<html><body>版面</body></html>')

    with httpx.Client(transport=MockTransport(edition)) as client:
        front, cover = roll.rmrb_edition(client, date(2026, 11, 30))
    assert front.endswith('/layout/202611/29/node_01.html')
    assert requested == [
        'https://paper.people.com.cn/rmrb/pc/layout/202611/30/node_01.html',
        'https://paper.people.com.cn/rmrb/pc/layout/202611/29/node_01.html',
    ]


@pytest.mark.parametrize('status', [403, 429, 503])
def test_edition_http_failure_is_not_an_absent_edition(status):
    import pull_cn_news as roll

    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(status))) as client:
        with pytest.raises(httpx.HTTPStatusError) as error:
            roll.rmrb_edition(client, date(2026, 11, 30))
    assert error.value.response.status_code == status


@pytest.fixture
def offline_refresh(monkeypatch, tmp_path):
    import pull_cn_news as roll

    monkeypatch.setattr(roll, 'NEWS_DB', tmp_path / 'roll.sqlite')
    client = httpx.Client
    transport = httpx.MockTransport(lambda req: httpx.Response(503 if req.url.path == '/bad' else 200))
    monkeypatch.setattr(roll.httpx, 'Client', lambda **kw: client(transport=transport, **kw))
    urls = {source: [f'https://example.test/{source}'] for source in roll.SOURCES}
    monkeypatch.setattr(roll, 'discover', lambda http, source, today: urls[source])
    monkeypatch.setattr(roll, 'parse_article', lambda source, url, text, today:
                        (source, url, '2020-01-01', 'day', source, 'title', roll.RIGHTS[source]))
    return roll, urls


def test_receipts_count_changes_and_do_not_hide_partial_or_empty_checks(offline_refresh, monkeypatch, capsys):
    roll, urls = offline_refresh
    receipts = {}
    record = roll.record_check

    def observe(db, source, *, checked_at, **counts):
        assert db.in_transaction and checked_at.utcoffset() is not None
        record(db, source, checked_at=checked_at, **counts)
        receipts[source] = counts

    monkeypatch.setattr(roll, 'record_check', observe)
    assert roll.main() == 0
    assert list(receipts) == list(roll.SOURCES)
    assert all(c == dict(discovered=1, verified=1, writes=1, errors=[]) for c in receipts.values())
    first_run = json.loads(capsys.readouterr().out)['run_id']
    assert UUID(hex=first_run).version == 4 and len(first_run) == 32
    digest = hashlib.sha256(Path(roll.__file__).read_bytes()).hexdigest()
    with sqlite3.connect(roll.NEWS_DB) as db:
        assert set(db.execute('SELECT run_id, source, rule_version FROM history_starts')) == {
            (first_run, source, digest) for source in roll.SOURCES}
    urls['rmrb'] += ['https://example.test/new', 'https://example.test/bad']
    assert roll.main() == 0  # gate is zero-verified-per-source, not any-error
    second = json.loads(capsys.readouterr().out)
    assert {s: {k: v for k, v in r.items() if k != 'health'}
            for s, r in second['sources'].items()} == receipts and second['run_id'] != first_run
    assert receipts['xinhua'] == dict(discovered=1, verified=1, writes=0, errors=[])
    partial = receipts['rmrb']
    assert (partial['discovered'], partial['verified'], partial['writes']) == (3, 2, 1)
    assert partial['errors'] and '503' in partial['errors'][0]
    with sqlite3.connect(roll.NEWS_DB) as db:
        assert db.execute('select count(*) from articles where source="rmrb"').fetchone() == (2,)
    urls['rmrb'] = []
    assert roll.main() != 0
    assert receipts['rmrb']['discovered'] == receipts['rmrb']['verified'] == receipts['rmrb']['writes'] == 0
    assert receipts['rmrb']['errors']


def test_article_batch_is_rolled_back_before_failure_receipt(offline_refresh, capsys):
    roll, urls = offline_refresh
    with sqlite3.connect(roll.NEWS_DB) as db:
        roll._ensure_articles(db)
        db.execute("""CREATE TRIGGER reject BEFORE INSERT ON articles WHEN NEW.url LIKE '%/reject'
                      BEGIN SELECT RAISE(ABORT, 'reject write'); END""")
    urls['xinhua'].append('https://example.test/reject')
    assert roll.main() == 0  # xinhua still has a verified row; write failure is contained in receipt
    receipt = json.loads(capsys.readouterr().out)['sources']['xinhua']
    assert receipt['verified'] == 2 and receipt['writes'] == 0 and 'reject write' in receipt['errors'][0]
    with sqlite3.connect(roll.NEWS_DB) as db:
        assert db.execute('select source from articles order by source').fetchall() == [('qiushi',), ('rmrb',)]
        [(encoded,)] = db.execute("SELECT outcomes_json FROM history_finishes WHERE source='xinhua'")
        outcomes = json.loads(encoded)
        assert set(outcomes) == set(urls['xinhua'])
        assert all(state == 'write_failed' and 'reject write' in reason for state, reason in outcomes.values())
        assert not db.execute("SELECT 1 FROM article_versions WHERE source='xinhua'").fetchall()


def test_receipt_write_failure_rolls_back_articles(offline_refresh, monkeypatch):
    roll, _ = offline_refresh

    def fail(db, source, **receipt):
        assert db.execute('select count(*) from articles').fetchone() == (1,)
        raise sqlite3.OperationalError('receipt write failed')

    monkeypatch.setattr(roll, 'record_check', fail)
    with pytest.raises(sqlite3.OperationalError, match='receipt write failed'):
        roll.main()
    with sqlite3.connect(roll.NEWS_DB) as db:
        assert db.execute('select count(*) from articles').fetchone() == (0,)
        assert not db.execute('SELECT 1 FROM history_finishes').fetchall()
        assert not db.execute('SELECT 1 FROM article_versions').fetchall()


def test_first_sighting_survives_failed_detail_and_correction(offline_refresh, monkeypatch, capsys):
    roll, urls = offline_refresh
    old_url = urls['xinhua'][0]
    legacy = ('xinhua', old_url, '2020-01-01', 'day', 'xinhua', 'title', roll.RIGHTS['xinhua'])
    with sqlite3.connect(roll.NEWS_DB) as db:
        roll._write_articles(db, [legacy])
    new_url = 'https://example.test/later'
    urls['xinhua'].append(new_url)
    parse = roll.parse_article

    def fail_once(source, url, text, today):
        if url == new_url:
            raise ValueError('detail unavailable')
        return parse(source, url, text, today)

    monkeypatch.setattr(roll, 'parse_article', fail_once)
    assert roll.main() == 0  # old_url verified; the failed detail stays in outcomes/receipt
    failed = json.loads(capsys.readouterr().out)
    assert failed['sources']['xinhua']['writes'] == 0
    with sqlite3.connect(roll.NEWS_DB) as db:
        [(first,)] = db.execute('SELECT first_seen_at FROM article_sightings WHERE url=?', (new_url,))
        assert first.endswith('+00:00')
        assert db.execute('SELECT first_seen_at FROM articles_with_timing WHERE url=?', (old_url,)).fetchone() == (None,)
        [(encoded,)] = db.execute("SELECT outcomes_json FROM history_finishes WHERE source='xinhua'")
        assert json.loads(encoded) == {old_url: ['verified', None], new_url: ['failed', 'detail unavailable']}
        assert db.execute("SELECT url, title FROM article_versions WHERE source='xinhua'").fetchall() == [(old_url, 'title')]

    monkeypatch.setattr(roll, 'parse_article', parse)
    assert roll.main() == 0
    recovered = json.loads(capsys.readouterr().out)['run_id']
    assert roll.main() == 0
    revised = (*legacy[:1], new_url, *legacy[2:5], 'correction', legacy[6])
    monkeypatch.setattr(roll, 'parse_article', lambda source, url, text, today:
                        revised if url == new_url else parse(source, url, text, today))
    urls['xinhua'] = [new_url]
    assert roll.main() == 0
    with sqlite3.connect(roll.NEWS_DB) as db:
        assert db.execute('SELECT published_at, first_seen_at, title FROM articles_with_timing WHERE url=?',
                          (new_url,)).fetchone() == ('2020-01-01', first, 'correction')
        [(selected,)] = db.execute("SELECT urls_json FROM history_candidates WHERE run_id=? AND source='xinhua'",
                                   (failed['run_id'],))
        assert json.loads(selected) == [old_url, new_url]
        versions = db.execute('''SELECT v.run_id, v.title, v.available_at, f.checked_at FROM article_versions v
            JOIN history_finishes f USING (run_id, source) WHERE v.url=? ORDER BY v.id''', (new_url,)).fetchall()
        assert [(run, title) for run, title, _, _ in versions] == [(recovered, 'title'),
            (json.loads(capsys.readouterr().out.splitlines()[-1])['run_id'], 'correction')]
        assert all(available == checked for _, _, available, checked in versions)


@pytest.mark.parametrize('stage', ['list', 'detail'])
def test_interruption_leaves_only_committed_start_and_discovery(offline_refresh, monkeypatch, stage):
    roll, urls = offline_refresh

    def interrupt(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(roll, 'discover' if stage == 'list' else 'parse_article', interrupt)
    with pytest.raises(KeyboardInterrupt):
        roll.main()
    with sqlite3.connect(roll.NEWS_DB) as db:
        assert db.execute('SELECT source FROM history_starts').fetchall() == [('xinhua',)]
        candidates = [json.loads(row[0]) for row in db.execute('SELECT urls_json FROM history_candidates')]
        assert candidates == ([] if stage == 'list' else [urls['xinhua']])
        assert not db.execute('SELECT 1 FROM history_finishes').fetchall()
        assert not db.execute('SELECT 1 FROM article_versions').fetchall()


def test_budget_exhaustion_preserves_candidate_order_and_skipped_reasons(offline_refresh, monkeypatch):
    roll, urls = offline_refresh
    selected = [*urls['xinhua'], 'https://example.test/z', 'https://example.test/a']
    urls['xinhua'] = selected
    monkeypatch.setattr(roll, 'SOURCES', ['xinhua'])
    monkeypatch.setattr(roll, 'monotonic', iter([0, 0, 50]).__next__)
    assert roll.main() == 0  # first candidate verified before budget hit
    with sqlite3.connect(roll.NEWS_DB) as db:
        [(frozen,)] = db.execute('SELECT urls_json FROM history_candidates')
        [(result,)] = db.execute('SELECT outcomes_json FROM history_finishes')
        assert json.loads(frozen) == selected
        assert json.loads(result) == {selected[0]: ['verified', None],
            selected[1]: ['unattempted', 'source time budget exceeded'],
            selected[2]: ['unattempted', 'source time budget exceeded']}


def test_list_failure_is_not_an_observed_empty_list(offline_refresh, monkeypatch):
    roll, _ = offline_refresh

    def lists(http, source, today):
        if source == 'xinhua':
            raise httpx.ConnectError('list unavailable')
        return []

    monkeypatch.setattr(roll, 'discover', lists)
    assert roll.main() == 1
    with sqlite3.connect(roll.NEWS_DB) as db:
        assert {source: json.loads(urls) for source, urls in db.execute(
            'SELECT source, urls_json FROM history_candidates')} == {'rmrb': [], 'qiushi': []}
        [(counts,)] = db.execute("SELECT counts_json FROM history_finishes WHERE source='xinhua'")
        assert json.loads(counts) == dict(discovered=0, verified=0, writes=0, errors=['list unavailable'])
