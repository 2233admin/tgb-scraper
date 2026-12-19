"""Minute-precision acceptance for strict freeze; real SQLite S1/S2."""
import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

import newsroom.decision as decision
from cn_news_history import finish_source, record_candidates, start_source
from cn_news_status import SOURCES

NOW = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
OLD = NOW - timedelta(days=1)
SOURCE = 'xinhua'
URL = f'https://example.test/{SOURCE}/m'
MINUTE = '2026-12-06T19:59+08:00'  # 11:59Z; whole minute ends exactly at cutoff.
SECOND = '2026-12-06T12:00:00+00:00'


def _record(conn, batch, source, when, rows):
    outcomes = {row[1]: ('verified', None) for row in rows}
    record_candidates(conn, batch, source, list(outcomes), when)
    finish_source(conn, batch, source, when, dict(discovered=len(rows), verified=len(rows), writes=0, errors=[]),
                  outcomes, rows)


def _row(published_at, precision, title):
    return (SOURCE, URL, published_at, precision, '测试来源', title, 'https://example.test/rights')


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / 'history.sqlite'
    monkeypatch.setattr(decision, '_now', lambda: NOW)
    for source in SOURCES:
        start_source(path, 'baseline', source, OLD, 'test')
        with closing(sqlite3.connect(path)) as conn, conn:
            assert conn.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',)
            rows = [(source, f'https://example.test/{source}/{i}', '2026-11-01', 'day', '测试来源',
                     f'旧标题-{source}', 'https://example.test/rights') for i in (0,)]
            outcomes = {row[1]: ('verified', None) for row in rows}
            record_candidates(conn, 'baseline', source, list(outcomes), OLD)
            finish_source(conn, 'baseline', source, OLD,
                          dict(discovered=len(rows), verified=len(rows), writes=0, errors=[]), outcomes, rows)
    return path


def _snapshot(store, sid):
    raw = (store / f'{sid}.json').read_bytes()
    assert hashlib.sha256(raw).hexdigest() == sid
    return raw, json.loads(raw.decode('utf-8'))


@pytest.mark.parametrize('value', [None, '', 'not-a-time', '2026-12-06T12:34', '2026-12-06', '2026-12-06+08:00',
                                   '2026-12-06T19:59:30+08:00', '2026-12-06T19:59:00.000001+08:00',
                                   '2026-12-06T19:99Z', '20261206T1959+0800', 123])
def test_minute_rejects_malformed_naive_and_subminute(value):
    assert decision._known_publication(value, 'minute', NOW) is False


@pytest.mark.parametrize('value,ok', [
    (MINUTE, True),  # whole minute ends exactly at cutoff.
    ('2026-12-06T11:59+00:00', True),  # same instant, zero offset.
    ('2026-12-06T11:59Z', True),
    ('2026-12-06T06:59-05:00', True),  # same instant, negative offset.
    ('2026-12-06T19:59:00+08:00', True),  # explicit zero seconds still minute-aligned.
    ('2026-12-06 19:59+08:00', True),  # space separator is valid ISO; accepted like other precisions.
    ('2026-12-06T20:00+08:00', False),  # 12:00Z; ambiguous minute crosses cutoff.
    ('2026-12-06T12:00+00:00', False),
    ('2026-12-06T12:01+00:00', False),
])
def test_minute_boundary_and_mixed_offsets(value, ok):
    assert decision._known_publication(value, 'minute', NOW) is ok


def test_second_and_day_paths_unchanged():
    assert decision._known_publication('2026-12-06T12:00:00+00:00', 'second', NOW) is True
    assert decision._known_publication('2026-12-06T12:00:01+00:00', 'second', NOW) is False
    assert decision._known_publication('2026-12-06', 'day', NOW) is True
    assert decision._known_publication('2026-12-07', 'day', NOW) is False


def test_freeze_s1_minute_then_s2_second_correction(db, tmp_path):
    store = tmp_path / 'store'
    when = OLD + timedelta(hours=1)
    start_source(db, 's1', SOURCE, when, 'test')
    with closing(sqlite3.connect(db)) as conn, conn:
        _record(conn, 's1', SOURCE, when, [_row(MINUTE, 'minute', '分钟标题')])
    s1 = decision.freeze(db, store)
    raw1, snap1 = _snapshot(store, s1)
    assert datetime.fromisoformat(snap1['decision_at']) == NOW
    row1, = [r for r in snap1['references'] if r['url'] == URL]
    assert (row1['title'], row1['published_at'], row1['precision']) == ('分钟标题', MINUTE, 'minute')

    when2 = OLD + timedelta(hours=2)
    start_source(db, 's2', SOURCE, when2, 'test')
    with closing(sqlite3.connect(db)) as conn, conn:
        _record(conn, 's2', SOURCE, when2, [_row(SECOND, 'second', '分钟标题')])
    s2 = decision.freeze(db, store)
    assert s2 != s1
    assert (store / f'{s1}.json').read_bytes() == raw1  # prior frozen bytes/digest unchanged.
    raw2, snap2 = _snapshot(store, s2)
    assert hashlib.sha256(raw2).hexdigest() == s2
    row2, = [r for r in snap2['references'] if r['url'] == URL]
    assert (row2['title'], row2['published_at'], row2['precision']) == ('分钟标题', SECOND, 'second')
