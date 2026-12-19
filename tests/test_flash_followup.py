import json
import sqlite3
import sys
from contextlib import closing
from types import SimpleNamespace

import httpx

import pytest
import pyarrow.parquet as pq

import flash.followup as flash_followup
import news
from jin10.mcp_poll import flash_row


SOURCE = 'jin10-flash'


@pytest.fixture
def feed(tmp_path, monkeypatch):
    source = {'id': SOURCE, 'kind': 'jin10_mcp', 'config': {'tool':'list_flash'}}
    (tmp_path/'sources.json').write_text(json.dumps({'sources':[source]}), encoding='utf-8')
    monkeypatch.setattr(news, 'ROOT', tmp_path)
    monkeypatch.setattr(news, 'HEALTH', tmp_path/'data/health.json')
    monkeypatch.setattr(sys, 'argv', ['news.py','--source',SOURCE,'--followup-once'])
    monkeypatch.setattr(httpx.Client, 'send', lambda *a, **kw: pytest.fail('unexpected HTTP request'))
    items = [dict(title=t, content=t, url=f'https://flash.jin10.com/detail/{i}', time='2026-12-06T10:00+08:00')
             for i, t in enumerate(('无关消息', '样本科技公告，收到补偿款。', '另一科技公告，收到订单。'))]
    page = dict(origin='cache', receipt=1, observed_at='2026-12-06T02:01:00+00:00',
                structuredContent=dict(status=200, data=dict(items=items, has_more=False, next_cursor=''), message=''))
    monkeypatch.setitem(sys.modules, 'jin10.mcp', SimpleNamespace(query=lambda *a, **kw: page))
    return tmp_path, page, items


def test_only_this_commits_new_rows_trigger_once(feed, monkeypatch):
    import flash.filing as flash_filing
    root, page, items = feed
    rows = [flash_row(item, page['observed_at'], page['receipt']) for item in items]
    dbpath = root/'data/state.db'
    with closing(news.open_state(dbpath)) as con, con:
        con.execute('INSERT INTO seen VALUES(?,1,?)',(rows[1]['code'],SOURCE))
    calls = []
    def inspect(client, seed, *, root):
        with closing(sqlite3.connect(dbpath)) as con:
            part, state = con.execute('SELECT part,state FROM flash_followups WHERE code=?',(seed['code'],)).fetchone()
            assert state == 'claimed'
            assert con.execute('SELECT board FROM seen WHERE code=?',(seed['code'],)).fetchone() == (SOURCE,)
        assert seed['code'] in pq.ParquetFile(dbpath.parent.parent/part).read(columns=['code']).column(0).to_pylist()
        calls.append(seed['code'])
        return dict(outcome='unknown',steps=[],reason='test stop')
    monkeypatch.setattr(flash_filing, 'inspect_filing', inspect)
    news.main()
    assert calls == [rows[2]['code']]
    news.main()
    assert calls == [rows[2]['code']]
    with closing(sqlite3.connect(dbpath)) as con:
        assert con.execute("SELECT count(*) FROM flash_followups WHERE state='finished'").fetchone()==(1,)


def test_concurrent_consumers_do_not_publish_or_enqueue_twice(feed, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import flash.filing as flash_filing

    root, _, _ = feed
    news.open_state(root/'data/state.db').close()
    monkeypatch.setattr(flash_filing, 'inspect_filing', lambda *a, **kw: dict(outcome='unknown',steps=[]))
    with ThreadPoolExecutor(max_workers=2) as workers:
        list(workers.map(lambda _: news.main(), range(2)))
    assert len(list(root.glob('data/parquet/**/*.parquet'))) == 1
    with closing(sqlite3.connect(root/'data/state.db')) as con:
        assert con.execute('SELECT count(*) FROM flash_followups').fetchone() == (2,)


def test_failed_parquet_does_not_create_followups(feed, monkeypatch):
    root, _, _ = feed
    def fail(*args, **kwargs):
        raise OSError('failed publication')
    monkeypatch.setattr(news.pq,'write_table',fail)
    with pytest.raises(OSError):
        news.main()
    with closing(sqlite3.connect(root/'data/state.db')) as con:
        assert con.execute('SELECT count(*) FROM seen').fetchone()==(0,)
        assert not con.execute("SELECT 1 FROM sqlite_master WHERE name='flash_followups'").fetchone()


def test_budget_and_backoff_do_not_consume_more_requests(feed, monkeypatch):
    import flash.filing as flash_filing
    root, _, _ = feed
    ids=[]
    def limited(client,seed,*,root):
        ids.append(seed['code'])
        return dict(outcome='error',reason='HTTP 429',stop_batch=True,steps=[{'status':429}])
    monkeypatch.setattr(flash_filing,'inspect_filing',limited)
    news.main()
    assert len(ids)==1
    with closing(sqlite3.connect(root/'data/state.db')) as con:
        assert [p[0] for p in con.execute('SELECT state FROM flash_followups ORDER BY rowid')]==['finished','stopped']
        run_id, = con.execute('SELECT run_id FROM flash_followups LIMIT 1').fetchone()
        assert flash_followup.drain(con, run_id, None) == []
        assert con.execute('SELECT count(*) FROM seen').fetchone()==(3,)


def test_regular_poll_distinguishes_checked_zero_from_nothing_to_check(feed, monkeypatch):
    root, page, items = feed
    for item in items:
        item['content'] = '无公告'
    monkeypatch.setattr(news, 'EXTRA', [])
    monkeypatch.setattr(sys, 'argv', ['news.py','--x-limit','3'])
    news.main()
    page['receipt'] += 1
    news.main()
    items.clear()
    page['receipt'] += 1
    news.main()
    with closing(sqlite3.connect(root/'data/state.db')) as db:
        rounds = db.execute('SELECT outcome,parsed,checked,hits,queued,part,classifier FROM jin10_poll_receipts ORDER BY rowid').fetchall()
        assert [r[:5] for r in rounds] == [('no_match',3,3,0,0),('no_new',3,0,0,0),('empty',0,0,0,0)]
        assert (root/rounds[0][5]).is_file() and rounds[1][5] is None
        assert all(r[6] == 'issuer-attribution/2-ir' for r in rounds)
        assert db.execute('SELECT count(*) FROM flash_followups').fetchone() == (0,)


def test_parse_error_is_not_a_zero_hit_poll(feed, monkeypatch):
    root, _, _ = feed
    monkeypatch.setattr(news, 'EXTRA', [])
    monkeypatch.setattr(sys, 'argv', ['news.py'])
    def fail(*_, **kw):
        raise ValueError('no list')
    monkeypatch.setattr(sys.modules['jin10.mcp'], 'query', fail)
    news.main()
    with closing(sqlite3.connect(root/'data/state.db')) as db:
        assert db.execute('SELECT outcome,parsed,checked,hits FROM jin10_poll_receipts').fetchone() == ('parse_error',None,None,None)
