import asyncio
import json
import os
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

import nmd_runtime.acquisition_cache as acquisition_cache
from news import _auto_pipeline
from nmd_runtime import pipeline


def test_auto_pipeline_lands_capture_locally(tmp_path):
    source = "news:local-pipeline"
    rows = [dict(code="p1", title="测试标题", text="", url="http://example.com/p1",
                 created_at="2026-12-16T10:00:00+08:00")]
    acquisition_cache.capture(tmp_path / "data/acquisition-cache.sqlite3", source, rows,
                              stage="parsed_rows",
                              captured_at="2026-12-16T10:00:00+08:00")
    _auto_pipeline("local-pipeline", "batch-1", root=tmp_path)
    from nmd_runtime import pipeline
    with closing(pipeline.connect(tmp_path)) as db:
        states = db.execute("SELECT state FROM pipeline_batch").fetchall()
    assert states == [("local",)]


def test_sync_processes_newest_batch_first(tmp_path):
    from nmd_runtime import pipeline
    source = "news:local-pipeline"
    cache = tmp_path / "data/acquisition-cache.sqlite3"
    for i in (1, 2):
        acquisition_cache.capture(cache, source, [dict(code=f"p{i}", title=f"标题{i}", text="",
                                 url=f"http://example.com/p{i}", created_at="2026-12-16T10:00:00+08:00")],
                                 stage="parsed_rows", captured_at=f"2026-12-16T10:0{i}:00+08:00")
    newest = acquisition_cache._reader(cache).execute(
        "SELECT id FROM batches ORDER BY captured_at DESC, rowid DESC LIMIT 1").fetchone()[0]
    summary = asyncio.run(pipeline.sync(tmp_path, source, limit=1))
    assert summary['local'] == 1
    with closing(pipeline.reader(tmp_path)) as db:
        done = db.execute("SELECT batch FROM pipeline_batch WHERE state='local'").fetchall()
    assert done == [(newest,)]


def test_incremental_preserves_three_observations_and_no_extra_requests(tmp_path):
    if not os.getenv('TGB_SERIES_WRITER'):
        pytest.skip('requires Rust writer')
    source = 'hot:xiaohongshu-feed'
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    calls = []

    async def classify(model, prompt, group):
        calls.append(model)
        return json.dumps([dict(id=i, label='other', quote=text) for i, text in group.items()])

    def sync():
        return asyncio.run(pipeline.sync(tmp_path, source, external=True, complete=classify, rpm=10000))

    for i, likes in enumerate((100, 135, 135)):
        acquisition_cache.capture(tmp_path / 'data/acquisition-cache.sqlite3', source,
            [{'id': 'one', 'title': '库存增加5%', 'likes': likes}], stage='opencli_records',
            captured_at=(start + timedelta(hours=i)).isoformat())
    assert sync()['complete'] == 3
    assert sync()['complete'] == 0
    assert len(calls) == 1
    with closing(pipeline.connect(tmp_path)) as db:
        rows = list(pipeline.records(db))
        assert len({r['batch_id'] for r in rows}) == 3
        assert all(r['facts'][0]['raw'] == '5%' for r in rows)
    from hot.series import read_window
    history = read_window(tmp_path / 'data/series', 'xiaohongshu-feed', start, start + timedelta(days=1))
    assert history['likes'].to_pylist() == [100, 135, 135]


def test_pending_is_resumable_and_review_is_not_fact(tmp_path):
    source = 'news:public-test'
    cache = tmp_path / 'data/acquisition-cache.sqlite3'
    receipt = acquisition_cache.capture(cache, source, [{'title': '甲'}, {'title': '乙'}], stage='parsed_rows')
    calls = []

    async def classify(model, prompt, group):
        calls.append(tuple(group.values()))
        if len(calls) == 2:
            raise TimeoutError
        label = 'other' if len(calls) == 1 else 'uncertain'
        return json.dumps([dict(id=i, label=label, quote=text) for i, text in group.items()])

    def sync(**kwargs):
        return asyncio.run(pipeline.sync(tmp_path, source, **kwargs))

    assert sync()['local'] == 1
    args = dict(external=True, complete=classify, batch_size=1, concurrency=1, rpm=10000)
    assert sync(**args)['pending'] == 1
    assert sync(**args)['complete'] == 1
    assert calls == [('甲',), ('乙',), ('乙',)]
    with closing(pipeline.connect(tmp_path)) as db:
        results = list(pipeline.records(db, batch=receipt))
        assert [(r['ordinal'], r['status']) for r in results] == [(0, 'labeled'), (1, 'review')]
        assert db.execute('SELECT count(*) FROM assertion').fetchone()[0] == 0
    assert acquisition_cache.replay(cache, receipt)['rows'][1] == {'title': '乙'}


def test_cli_review_trace_publication_and_withdrawal(tmp_path, capsys):
    from newsroom.and_market_data import main

    def run(*args):
        assert main(['--workspace', str(tmp_path), 'pipeline', *args]) == 0
        return json.loads(capsys.readouterr().out)

    source = 'news:release'
    cache = tmp_path / 'data/acquisition-cache.sqlite3'
    batch = acquisition_cache.capture(cache, source, [{'title': '发布公告：下调50个基点。'}], stage='parsed_rows')
    run('sync', '--source', source)
    proof = run('trace', batch, '0')
    assert proof['body'] == '发布公告：下调50个基点。'
    decisions = tmp_path / 'review.json'
    inputs = [dict(type='node', id='policy:r', kind='event'),
              dict(type='occurrence', id='policy:r', category='policy'),
              dict(type='claim', id='c', subject='policy:r', predicate='cut_bp', scope='reported',
                   value='50', valid_from=1, method='reported', rule_version='manual-1'),
              dict(type='evidence', claim='c', observation=proof['observation_id'], locator='title', stance='supports'),
              dict(type='decision', claim='c', verdict='accept', reviewer='desk')]
    decisions.write_text(json.dumps(inputs), encoding='utf-8')
    run('review', str(decisions))
    accepted = datetime.now(timezone.utc).isoformat()
    args = ['facts', '--valid-at', '2025-01-01T00:00:00Z', '--as-of']
    assert run(*args, '2025-01-01T00:00:00Z') == []
    assert run(*args, accepted)[0]['evidence'][0]['observation'] == proof['observation_id']
    decisions.write_text(json.dumps([inputs[-1] | {'verdict': 'withdraw'}]), encoding='utf-8')
    run('review', str(decisions))
    assert run(*args, datetime.now(timezone.utc).isoformat()) == []
    assert run(*args, accepted)[0]['value'] == '50'


def test_today_uses_beijing_publication_not_arrival_or_model(tmp_path, monkeypatch):
    now = datetime(2026, 12, 16, 1, tzinfo=timezone.utc)
    source = 'news:municipal'
    cache = tmp_path / 'data/acquisition-cache.sqlite3'
    monkeypatch.setenv('TGB_CLEAN_ENDPOINT', 'invalid')
    rows = [dict(id=i, title=title, url='https://example.org/' + str(i), published_at=stamp) for i, (title, stamp) in enumerate([
        ('天气预警', '2026-12-15T15:59:59Z'), ('渡轮停航', '2026-12-15T16:00:00Z'),
        ('工具发布', '2026-12-16T08:00:00+08:00'), ('明日活动', '2026-12-16T01:00:01Z'),
        ('无时间', None)])]
    for _ in range(2):
        acquisition_cache.capture(cache, source, rows, stage='parsed_rows')
    assert asyncio.run(pipeline.sync(tmp_path, source))['local'] == 2
    with closing(pipeline.reader(tmp_path)) as db:
        results = pipeline.published_today(db, now=now)
        assert [r['title'] for r in results] == ['工具发布', '渡轮停航']
        assert results[-1]['published_at'] == '2026-12-16T00:00:00+08:00'
        assert all(r['reason'] == 'local_only' for r in results)
        assert not pipeline.published_today(db, source='news:another', now=now)
        assert len(list(pipeline.records(db))) == 10


def test_changing_agent_route_invalidates_classification_cache(tmp_path):
    calls = []
    async def complete(model, prompt, group):
        calls.append(model)
        return json.dumps([dict(id=i, label='other', quote=v) for i, v in group.items()])

    source = 'news:weather'
    acquisition_cache.capture(tmp_path / 'data/acquisition-cache.sqlite3', source,
                              [{'title': '暴雨预警解除'}], stage='parsed_rows')
    for model in ('first', 'first', 'second'):
        asyncio.run(pipeline.sync(tmp_path, source, complete=complete, model=model, external=True))
    assert calls == ['first', 'second']


def test_corrupt_receipt_cannot_be_skipped_by_cursor(tmp_path):
    import sqlite3
    cache = tmp_path / 'data/acquisition-cache.sqlite3'
    source = 'news:demo'
    batch = acquisition_cache.capture(cache, source, [{'title': '首条'}], stage='parsed_rows')
    with closing(sqlite3.connect(cache)) as db, db:
        payload = db.execute('SELECT payload FROM objects').fetchone()[0]
        db.execute('UPDATE objects SET payload=?', (b'bad',))
    with pytest.raises(ValueError, match='corrupt batch'):
        asyncio.run(pipeline.sync(tmp_path, source))
    with closing(sqlite3.connect(cache)) as db, db:
        db.execute('UPDATE objects SET payload=?', (payload,))
    assert asyncio.run(pipeline.sync(tmp_path, source))['rows'] == 1
    with closing(pipeline.connect(tmp_path)) as db:
        assert next(pipeline.records(db))['batch_id'] == batch
