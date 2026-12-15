import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from cn_news_history import as_of, finish_source, read_run, record_candidates, start_source


ZERO = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)


def save_observation(path, minute, source, title, *, run_id=None):
    when = ZERO + timedelta(minutes=minute)
    batch = run_id or f'batch-{minute}'
    url = 'https://example.test/' + source
    row = (source, url, '2026-12-01', 'day', '通讯社', title, 'https://example.test/rights')
    start_source(path, batch, source, when, 'test-rules')
    with sqlite3.connect(path) as db:
        record_candidates(db, batch, source, [url], when)
        finish_source(db, batch, source, when, dict(discovered=1, verified=1, writes=0, errors=[]),
                      {url: ('verified', None)}, [row])


def test_replay_keeps_both_sources_and_does_not_leak_a_later_correction(tmp_path):
    db = tmp_path / 'history.sqlite'
    save_observation(db, 0, 'xinhua', '旧标题')
    save_observation(db, 5, 'qiushi', '旧标题')
    cutoff = ZERO + timedelta(minutes=6)
    before = as_of(db, cutoff)
    assert [(r['source'], r['title']) for r in before['articles']] == [('qiushi', '旧标题'), ('xinhua', '旧标题')]
    save_observation(db, 10, 'xinhua', '更正标题')
    save_observation(db, 11, 'xinhua', '更正标题')
    save_observation(db, 0, 'xinhua', '旧标题')
    assert as_of(db, cutoff) == before
    assert [r['title'] for r in as_of(db, ZERO + timedelta(minutes=11))['articles']] == ['旧标题', '更正标题']
    with sqlite3.connect(db) as con:
        assert con.execute('SELECT count(*) FROM article_versions').fetchone() == (3,)
    save_observation(db, 12, 'xinhua', '旧标题')
    assert as_of(db, ZERO + timedelta(minutes=12))['articles'][1]['run_id'] == 'batch-12'


def test_cutoff_distinguishes_discovery_from_an_unavailable_detail(tmp_path):
    db = tmp_path / 'history.sqlite'
    url = 'https://example.test/missing'
    start_source(db, 'fail', 'xinhua', ZERO, 'rules')
    with sqlite3.connect(db) as con:
        record_candidates(con, 'fail', 'xinhua', [url], ZERO + timedelta(minutes=2))
        finish_source(con, 'fail', 'xinhua', ZERO + timedelta(minutes=4),
                      dict(discovered=1, verified=0, writes=0, errors=['timeout']), {url: ('failed', 'timeout')}, [])
    assert read_run(db, 'fail', at=ZERO)['sources']['xinhua']['candidates'] is None
    pending = read_run(db, 'fail', at=ZERO + timedelta(minutes=3))['sources']['xinhua']
    assert pending['candidates'] == [url] and pending['outcomes'] is None
    assert read_run(db, 'fail')['sources']['xinhua']['outcomes'][url] == ['failed', 'timeout']
    assert as_of(db, ZERO + timedelta(days=2))['articles'] == []
    with pytest.raises(ValueError, match='timezone'):
        as_of(db, ZERO.replace(tzinfo=None))
