"""Offline O1 timestamp gates. The historic fixture is metadata, not captured HTTP bytes."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

import httpx
import pyarrow.parquet as pq

import news


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    monkeypatch.setattr(news, 'ROOT', tmp_path)
    monkeypatch.setattr(news, 'HEALTH', tmp_path / 'data/health.json')
    monkeypatch.setattr(sys, 'argv', ['news.py', '--source', 'fixture-wire'])
    real_client = httpx.Client

    def run(src, **response):
        (tmp_path / 'sources.json').write_text(json.dumps({'sources': [src]}), encoding='utf-8')
        with real_client(transport=httpx.MockTransport(lambda req: httpx.Response(200, **response))) as client:
            monkeypatch.setattr(news.httpx, 'Client', lambda **_: client)
            news.main()
        return [r for p in (tmp_path / 'data/parquet').rglob('*.parquet') for r in pq.ParquetFile(p).read().to_pylist()]

    return run, tmp_path, tmp_path / 'data/state.db'


BENCH = Path(__file__).resolve().parents[1] / 'fixtures/news-temporal/benchmark.json'


@pytest.mark.parametrize('unit,raw,instant,precision', [
    ('epoch_s', 1796444605, '2026-12-05T04:23:25+00:00', 'second'),
    ('epoch_ms', 1796444605123, '2026-12-05T04:23:25.123+00:00', 'millisecond'),
])
def test_publication_roundtrip_is_not_the_receipt_clock(pipeline, unit, raw, instant, precision):
    run, _, db_path = pipeline
    src = {'id': 'fixture-wire', 'kind': 'json_list', 'config': {
        'url': 'https://publisher.invalid/feed', 'itemsPath': 'data', 'urlTemplate': '{raw:link}',
        'publishedAtPath': 'ctime', 'publishedAtUnit': unit, 'titlePaths': ['title']}}
    payload = {'link': 'https://publisher.invalid/1', 'title': 'wire', 'ctime': raw}
    row, = run(src, json={'data': [payload]})
    assert (json.loads(row['published_at_raw']), row['published_at'], row['published_at_precision'],
            row['published_timezone']) == (raw, instant, precision, 'UTC')
    assert row['source_created_at'] == instant
    assert row['timestamp_provenance'] == 'json:ctime:' + unit
    assert row['first_fetched_at'] is None  # a title isn't a body
    assert row['first_seen_at'] and row['first_seen_at'] != row['published_at']
    after, = run(src, json={'data': [{**payload, 'ctime': '2026-12-05 12:23'}]})
    assert after['published_at'] == instant
    with sqlite3.connect(db_path) as db:
        versions = db.execute('SELECT evidence,effective FROM news_time_versions ORDER BY version').fetchall()
    assert [json.loads(json.loads(v)['published_at_raw']) for v,_ in versions] == [raw, '2026-12-05 12:23']
    assert json.loads(versions[-1][1])['published_at'] == instant  # same URL was filtered by content dedup


def test_four_fact_publication_benchmark():
    from newsroom.temporal import replay
    result = replay(json.loads(BENCH.read_text(encoding='utf-8')))
    assert [(r['first'], r['second'], r['gap_seconds']) for r in result['events']] == [
        ('金十', '新浪7×24', 15), ('新浪7×24', '东方财富', 11), ('新浪7×24', '金十', 116),
        ('新浪7×24', '财联社电报', 147)]
    assert (result['reports'], result['evidence_refs'], result['latency_samples']) == (16, 16, 0)
    from newsroom.temporal import publication
    from datetime import datetime
    for ev in json.loads(BENCH.read_text(encoding='utf-8'))['events']:
        for r in ev['reports']:
            parsed = publication(r['published_at_raw'], field=r['timestamp_provenance'], kind='benchmark',
                                 unit=r['field_unit'], offset=r['published_timezone'])
            assert datetime.fromisoformat(parsed['published_at']) == datetime.fromisoformat(r['published_at'])
            assert parsed['published_at_precision'] == r['published_at_precision']


def test_only_disjoint_time_windows_are_ranked():
    from newsroom.temporal import replay
    sample = json.loads(BENCH.read_text(encoding='utf-8'))
    event = sample['events'][2]
    cls = next(r for r in event['reports'] if r['source'] == '财联社电报')
    cls.update(published_at='2026-12-05T12:00+08:00', published_at_precision='minute')
    event['reports'] = [r for r in event['reports'] if r['source'] in ('财联社电报','金十')]
    assert replay(sample)['events'][2]['first'] is None
    cls.update(published_at='2026-12-05T04:00:20Z', published_at_precision='second')
    assert replay(sample)['events'][2]['gap_seconds'] == 16


def test_journal_keeps_source_versions_and_separate_body_clocks():
    from newsroom.temporal import record_observations, publication
    with sqlite3.connect(':memory:') as db:
        def observe(ns, stamp, at, *, body=False, legacy=False):
            row = publication(stamp, field='time', kind='json', offset='+08:00')
            when = '2026-12-06T00:00:' + at + '.000000+00:00'
            row.update(_origin_key='id:1', _observed_at=when, _legacy_known=legacy)
            if body:
                row['_body_at'] = when
            record_observations(db, ns, [row])
            return row
        first = observe('news:a', '2026-12-05 12:23', '01')
        assert first['published_at'] == '2026-12-05T04:23+00:00' and first['first_fetched_at'] is None
        finer = observe('news:a', '2026-12-05 12:23:25', '02', body=True)
        assert finer['first_seen_at'] == first['first_seen_at'] != finer['first_fetched_at']
        latest = observe('news:a', '2026-12-05 12:23', '03', body=True)
        assert latest['published_at'] == finer['published_at'] and latest['first_fetched_at'] == finer['first_fetched_at']
        assert latest['last_fetched_at'] > latest['first_fetched_at']
        versions = db.execute('SELECT evidence,effective FROM news_time_versions ORDER BY version').fetchall()
        assert [json.loads(v)['published_at_precision'] for v,_ in versions] == ['minute','second','minute']
        assert json.loads(versions[-1][1])['published_at_precision'] == 'second'
        assert observe('news:b', '2026-12-05', '04', legacy=True)['first_seen_at'] is None


@pytest.mark.parametrize('raw,offset,expected,precision', [
    ('2026-12-05 12:23:25',None,None,'second'), ('12:23', '+08:00',None,'unknown'),
    ('2026-12-05',None,'2026-12-05','day'), ('2026-12-05T04:23:25Z',None,'2026-12-05T04:23:25+00:00','second'),
    ('2026-12-05 12:23:25','+08:00','2026-12-05T04:23:25+00:00','second'),
    ('Sat, 05 Dec 2026 12:23 +0800',None,'2026-12-05T04:23+00:00','minute'),
])
def test_no_host_zone_or_invented_date(raw, offset, expected, precision):
    from newsroom.temporal import publication
    row = publication(raw, field='published', kind='rss', offset=offset)
    assert json.loads(row['published_at_raw']) == raw
    assert (row['published_at'], row['published_at_precision']) == (expected, precision)


def test_only_evidenced_live_latency_is_counted():
    from newsroom.temporal import discovery_latency
    r = dict(acquisition_mode='live', first_seen_at='2026-12-05T04:23:24Z',
             published_at='2026-12-05T12:23:25+08:00', published_at_precision='second')
    assert discovery_latency(r) == -1  # don't clamp a suspicious source clock
    assert discovery_latency(dict(r, first_seen_at=None)) is None
    assert discovery_latency(dict(r, acquisition_mode='retrospective')) is None
    assert discovery_latency(dict(r, published_at_precision='minute')) is None


def test_inline_flash_body_arrives_after_list_sighting(pipeline):
    run, _, db_path = pipeline
    src = {'id': 'fixture-wire', 'kind': 'json_list', 'config': {
        'url': 'https://publisher.invalid/feed', 'itemsPath': 'data', 'urlTemplate': '{raw:link}',
        'externalIdPath':'id', 'titlePaths':['title'], 'summaryPaths':['content'], 'summaryIsBody':True,
        'ingestNoiseFilter': {'dropMarkers':['VIP only']}}}
    item = {'link':'https://publisher.invalid/news', 'id':'same', 'title':'headline'}
    row, = run(src, json={'data':[item]})
    assert row['first_seen_at'] and row['first_fetched_at'] is None
    def clocks():
        with sqlite3.connect(db_path) as db:
            return db.execute('SELECT first_seen_at, first_fetched_at, last_fetched_at FROM news_time_state').fetchone()
    run(src, json={'data':[{**item,'content':'VIP only'}]})
    assert clocks() == (row['first_seen_at'], None, None)
    run(src, json={'data':[{**item,'content':'the complete wire item'}]})
    seen, fetched, last = clocks()
    assert seen == row['first_seen_at'] and seen < fetched == last
    run(src, json={'data':[{**item,'content':'the complete wire item'}]})
    again = clocks()
    assert again[:2] == (seen,fetched) and again[2] > last
