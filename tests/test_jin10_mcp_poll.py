import json
import sqlite3
import sys
from contextlib import closing
from types import SimpleNamespace

import httpx
import pyarrow.parquet as pq
import pytest

import news
from nmd_runtime.acquisition_cache import capture, recent, replay
from history.local_news_search import search_many

SOURCE = 'jin10-flash'
NAMESPACE = 'news:' + SOURCE
OBSERVED = '2026-12-08T04:10:02.123456+00:00'
URL = 'https://flash.jin10.com/detail/123'
ITEM = dict(content='原文  两个空格\n换行', time='2026-12-08 12:10:00+08:00', url=URL)


def response(*items, receipt=31, origin='cache', observed_at=OBSERVED):
    return dict(origin=origin, receipt=receipt, observed_at=observed_at, structuredContent=dict(
        status=200, message='', data=dict(items=list(items), has_more=True, next_cursor='not requested')))


@pytest.fixture
def collector(tmp_path, monkeypatch):
    src, = [s for s in json.loads((news.ROOT/'sources.json').read_bytes())['sources'] if s['id'] == SOURCE]
    (tmp_path/'sources.json').write_text(json.dumps({'sources':[src]}), encoding='utf-8')
    data = tmp_path/'data'
    monkeypatch.setattr(news, 'ROOT', tmp_path)
    monkeypatch.setattr(news, 'HEALTH', data/'health.json')
    monkeypatch.setattr(news, 'EXTRA', [])
    monkeypatch.setattr(httpx.Client, 'send', lambda *a, **kw: pytest.fail('unexpected HTTP transport'))
    monkeypatch.setattr(news, 'run_opencli', lambda *a, **kw: pytest.fail('unexpected subprocess'))
    def run(page, *argv):
        def query(name, args, *, db_path):
            assert (name, args, db_path) == ('list_flash', {}, data/'ops/jin10-mcp/state.sqlite3')
            if isinstance(page, Exception):
                raise page
            return page
        monkeypatch.setitem(sys.modules, 'jin10.mcp', SimpleNamespace(query=query))
        monkeypatch.setattr(sys, 'argv', ['news.py', *argv])
        news.main()
    return data, run


def parts(data):
    return [r for p in data.glob('parquet/**/*.parquet') for r in pq.ParquetFile(p).read().to_pylist()]


def test_cli_first_snapshot_replays_once_then_collects_exact_versions(collector):
    data, run = collector
    cache = data/'acquisition-cache.sqlite3'
    legacy = capture(cache, NAMESPACE, [{'_origin_key':'id:legacy'}], stage='parsed_rows')
    first = response(ITEM)
    run(first, '--source', SOURCE, '--followup-once')
    run(first)
    a, = parts(data)
    assert (a['url'], a['title'], a['text'], a['created_at']) == (URL, None, ITEM['content'], ITEM['time'])
    assert a['first_seen_at'] == a['first_fetched_at'] == a['observed_at'] == OBSERVED
    assert a['published_at'] == '2026-12-08T04:10:00+00:00'
    assert json.loads(a['published_at_raw']) == ITEM['time']
    assert a['body_complete'] and a['source'] == 'jin10_mcp'
    corrected = ITEM | dict(content=ITEM['content']+'。')
    second_url = ITEM | dict(url=URL+'4', time='2026-12-08 12:10:00')
    empty = ITEM | dict(url=URL+'5', title='仅标题', content='')
    later = '2026-12-08T04:15:30.000000+00:00'
    page = response(ITEM, corrected, second_url, empty, receipt=32, origin='remote', observed_at=later)
    run(page)
    run(page | dict(origin='cache'), '--source', SOURCE)
    rows = parts(data)
    assert len({r['code'] for r in rows}) == len(rows) == 4
    corrected_row, = [r for r in rows if r['text'] == corrected['content']]
    assert corrected_row['observed_at'] == later and corrected_row['first_seen_at'] == OBSERVED
    new, = [r for r in rows if r['url'] == second_url['url']]
    assert new['published_at'] is None and new['created_at'] == second_url['time']
    shell, = [r for r in rows if r['url'] == empty['url']]
    assert shell['text'] == '' and not shell['body_complete']
    snaps = recent(cache, NAMESPACE)
    assert [s['id'] for s in snaps if not s['scope']] == [legacy]
    assert replay(cache, legacy)['rows'] == [{'_origin_key':'id:legacy'}]
    scoped = [s for s in snaps if s['scope']]
    assert {s['captured_at'] for s in scoped} == {OBSERVED, later} and len(scoped) == 2
    assert all(s['stage'] == 'parsed_rows' and 'list_flash' in s['scope'] for s in scoped)
    assert replay(cache, scoped[-1]['id'])['rows'][0]['_origin_key'] == 'url:'+URL
    assert not (data/'ops/jin10-backfill').exists()
    result, = search_many(data, ['两个空格'])
    assert {r['url'] for r in result['hits']} == {URL, second_url['url']}
    assert any(o['locator'].startswith('parquet/') for hit in result['hits'] for o in hit['observations'])


def test_archive_is_not_publication_checkpoint(collector, monkeypatch):
    data, run = collector
    page = response(ITEM)
    with monkeypatch.context() as m:
        def fail(*a, **kw):
            raise OSError('failed publish')
        m.setattr(pq, 'write_table', fail)
        with pytest.raises(OSError, match='failed publish'):
            run(page)
    assert not parts(data)
    run(page)
    run(page)
    assert len(parts(data)) == len(recent(data/'acquisition-cache.sqlite3', NAMESPACE)) == 1
    with closing(sqlite3.connect(data/'state.db')) as db:
        assert db.execute('SELECT COUNT(*) FROM seen').fetchone() == (1,)


def test_conflicting_snapshot_is_not_silently_accepted(collector):
    data, run = collector
    run(response(ITEM))
    # --source 绕开 interval_minutes 门控：轮询频率和冲突检测是两件事。
    run(response(ITEM | dict(content='changed under same receipt')), '--source', SOURCE)
    assert [r['text'] for r in parts(data)] == [ITEM['content']]
    assert json.loads(news.HEALTH.read_bytes())[SOURCE]['outcome'] == 'error'


def test_query_error_never_falls_back_to_legacy(collector):
    data, run = collector
    run(RuntimeError('quota unavailable'))
    assert json.loads(news.HEALTH.read_bytes())[SOURCE]['outcome'] == 'error'
    assert not parts(data)
    cache = data/'acquisition-cache.sqlite3'
    assert not cache.exists() or not any(not b['scope'] for b in recent(cache, NAMESPACE))


@pytest.mark.parametrize('marker', ['该内容仅为VIP用户提供', '升级至最新版本解锁', 'Read the full article'])
def test_placeholder_is_not_a_fetched_body(collector, marker):
    data, run = collector
    content = f'<p>{marker}</p>'
    run(response(ITEM | dict(content=content)))
    row, = parts(data)
    assert (row['text'], row['body_complete'], row['first_fetched_at']) == (content, False, None)
