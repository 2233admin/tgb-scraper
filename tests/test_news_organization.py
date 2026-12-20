"""Offline contract tests; all cache writes are to pytest's temporary directory."""
import json
import sqlite3
from contextlib import closing

import pytest

import nmd_runtime.acquisition_cache as cache
import newsroom.organization as org


@pytest.fixture
def archive(tmp_path, monkeypatch):
    path = tmp_path / 'cache.sqlite3'

    def capture(rows, source='news:wire', stage='parsed_rows', **kwargs):
        # Simulate receipts acquired before the projection was installed.
        with monkeypatch.context() as patch:
            patch.setattr(org, 'project', lambda *args: None)
            return cache.capture(path, source, rows, stage=stage, **kwargs)

    return path, capture


def test_article_revision_is_not_a_sighting(archive):
    path, capture = archive
    row = dict(_origin_key='id:0007', url='https://wire.example/article/17',
               title=' 风暴预警 ', text='港口将暂停作业。', _observed_at='2026-11-02T08:03:01Z',
               published_at='2026-11-02', published_at_precision='day')
    a = capture([row, row, dict(row, text='港口已恢复作业。')])
    b = capture([dict(row, _observed_at='2026-11-02T08:04:11Z', likes=42)])
    c = capture([row], source='news:other')
    assert org.catch_up(path)['projected_batches'] == 3
    one, duplicate, edit = org.show(path, a)['records']
    again = org.show(path, b)['records'][0]
    other = org.show(path, c)['records'][0]
    assert [r['ordinal'] for r in (one, duplicate, edit)] == [0, 1, 2]
    assert one['native_id'] == '0007' and one['title'] == '风暴预警'
    assert one['version_id'] == duplicate['version_id'] == again['version_id']
    assert one['version_id'] not in (edit['version_id'], other['version_id'])
    assert one['article_key'] == edit['article_key'] == again['article_key']
    assert one['observed_at'] == row['_observed_at'] != again['observed_at']
    assert one['captured_at'] == cache.replay(path, a)['captured_at']
    assert (one['published_at'], one['published_at_precision']) == ('2026-11-02', 'day')
    assert (one['material'], one['site'], one['credit'], one['issuer']) == ('excerpt', 'wire.example', None, None)
    assert org.replay_batch(path, a)['status'] == 'already_projected'
    assert org.catch_up(path)['projected_batches'] == 0
    assert org.show(path, a)['records'] == [one, duplicate, edit]


def test_no_shared_or_local_article_keys(archive):
    path, capture = archive
    shared = dict(code='local digest', uid='keyword', title='相同标题', text='相同标题',
                  url='https://wire.example/api/list?channel=1', created_at='09:30')
    item_url = 'https://wire.example/items/abc-5'
    item = dict(shared, _origin_key='url:' + item_url, url=item_url)
    a = capture([shared, shared, item, dict(item, body_complete=True)])
    b = capture([shared, item])
    org.catch_up(path)
    x, y, u, full = org.show(path, a)['records']
    z, u2 = org.show(path, b)['records']
    assert len({r['article_key'] for r in (x, y, z)}) == 3
    assert x['native_id'] is x['url'] is x['published_at'] is x['observed_at'] is None
    assert x['material'] == 'title'
    assert u['article_key'] == u2['article_key'] == 'url:' + item_url
    assert full['material'] == 'full_text' and u['version_id'] != full['version_id']


def test_verbatim_evidence_retains_negation_and_distinct_roles(archive):
    path, capture = archive
    text = '甲公司尚未发布《观测年报》。'
    raw = dict(title='季度观测', text=text, attribution='乙通讯社', issuer='甲公司',
               url='https://portal.example/articles/5', source='json')
    batch = capture([raw, dict(title='普通标题', text='天气晴。'), {}])
    org.replay_batch(path, batch)
    r, plain, blank = org.show(path, batch)['records']
    assert (r['site'], r['credit'], r['issuer']) == ('portal.example', '乙通讯社', '甲公司')
    assert any(d['value'] == '观测年报' for d in r['descriptors'])
    assert any(a['quote'] == text for a in r['actions'])
    for evidence in r['descriptors'] + r['actions']:
        assert evidence['quote'] in raw[evidence['field']]
    assert plain['descriptors'][0]['value'] == '普通标题'
    assert plain['actions'] is plain['issuer'] is plain['credit'] is None
    assert blank['text'] is blank['material'] is blank['descriptors'] is None


def test_supported_adapter_boundaries_and_partial_clocks(archive):
    path, capture = archive
    em = capture([dict(code='001', title='快讯', summary='摘要', time='10:00')],
                 'hot:eastmoney-kuaixun', 'opencli_records')
    sina = capture([dict(id=5, content='新发布的报告', time='2026-11-02 10:00')],
                   'hot:sinafinance-news', 'opencli_records')
    rolling = capture([dict(title='消息', url='https://wire.example/a/1', date='2026-11-02')],
                      'hot:sinafinance-rolling', 'opencli_records')
    tdx = capture([dict(rec_id=9, title='盘前提示')], 'tdx:jhzx', 'jhzx_list', scope='2026-10-01:4')
    skipped = [capture([{}], 'tdx:jhzx', 'jhzx_dates'), capture([{}], 'hot:ths-hot-rank', 'opencli_records'),
               capture([{}], 'news:wire', 'raw'), capture(None, error='TimeoutError')]
    empty = capture([])
    report = org.catch_up(path)
    assert (report['projected_batches'], report['projected_rows']) == (5, 4)
    assert org.show(path, empty)['status'] == 'projected' and not org.show(path, empty)['records']
    assert [org.show(path, b)['status'] for b in skipped] == ['unsupported'] * 3 + ['error']
    em, sina, rolling, tdx = [org.show(path, b)['records'][0] for b in (em, sina, rolling, tdx)]
    assert (em['native_id'], em['text'], em['published_at_raw']) == ('001', '摘要', '10:00')
    assert em['published_at'] is em['observed_at'] is None
    assert (sina['native_id'], sina['published_at'], sina['published_at_precision']) == (
        '5', '2026-11-02T02:00+00:00', 'minute')
    assert rolling['article_key'] == 'url:https://wire.example/a/1' and rolling['published_at_precision'] == 'day'
    assert (tdx['native_id'], tdx['scope'], tdx['material']) == ('9', '2026-10-01:4', 'title')
    assert tdx['published_at'] is tdx['text'] is None


def test_project_does_not_commit_and_bad_row_does_not_leave_partial_batch(archive):
    path, capture = archive
    batch = capture([dict(title='标题')])
    receipt = cache.replay(path, batch)
    args = (batch, receipt['source'], receipt['stage'], receipt['scope'], receipt['captured_at'])
    with closing(sqlite3.connect(path)) as db:
        db.execute('CREATE TABLE caller(value)')
        db.execute('INSERT INTO caller VALUES (1)')
        with pytest.raises(ValueError, match='ordinal=1'):
            org.project(db, *args, [receipt['rows'][0], 'not a record'])
        org.project(db, *args, receipt['rows'])
        with closing(sqlite3.connect(path)) as reader:
            assert reader.execute('SELECT count(*) FROM caller').fetchone() == (0,)
        db.rollback()
    assert org.show(path, batch)['status'] == 'pending'
    assert cache.replay(path, batch) == receipt
    assert org.replay_batch(path, batch)['status'] == 'projected'


def test_catch_up_uses_verified_objects_and_one_transaction_per_batch(archive):
    path, capture = archive
    a, bad, c = [capture([dict(title=t)]) for t in ('先', '损坏', '后')]
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE objects SET payload=x'00' WHERE sha256=(SELECT sha256 FROM batches WHERE id=?)", (bad,))
    with pytest.raises(ValueError, match=bad):
        org.replay_batch(path, bad)
    report = org.catch_up(path)
    assert (report['projected_batches'], report['failed_batches']) == (2, 1)
    assert bad in str(report['failures'])
    assert [org.show(path, b)['status'] for b in (a, bad, c)] == ['projected', 'pending', 'projected']


def test_cli_show_is_read_only_and_batch_replay_has_no_live_dependency(archive, capsys):
    path, capture = archive
    batch = capture([dict(title='离线记录')])
    before = path.read_bytes()
    org.main(['--db', str(path), '--show', batch])
    assert json.loads(capsys.readouterr().out)['status'] == 'pending' and path.read_bytes() == before
    org.main(['--db', str(path), '--batch', batch])
    assert json.loads(capsys.readouterr().out)['status'] == 'projected'
    org.main(['--db', str(path), '--pending'])
    assert json.loads(capsys.readouterr().out)['projected_batches'] == 0
    org.main(['--db', str(path), '--show', batch])
    record, = json.loads(capsys.readouterr().out)['records']
    assert (record['batch_id'], record['ordinal'], record['title']) == (batch, 0, '离线记录')


def test_reader_terminal_names_clocks_and_evidence(archive, capsys, monkeypatch):
    import sys
    path, capture = archive
    batch = capture([dict(title='通航安排', text='港口暂未恢复通航。')])
    org.replay_batch(path, batch)
    monkeypatch.setattr(sys.stdout, 'isatty', lambda: True)
    org.main(['--db', str(path), '--show', batch])
    output = capsys.readouterr().out
    assert batch in output and '[0] 通航安排' in output and '发布：未知' in output
    assert '动作原句 [text]：港口暂未恢复通航。' in output


def test_dateline_is_credit_not_issuer_or_website(archive):
    path, capture = archive
    text = '【例示科技：年度报告】金十数据11月2日讯，例示科技发布《年度报告》公告，营业收入详见附表。'
    batch = capture([dict(title='【例示科技：年度报告】', text=text),
                     dict(title='【例示科技：年度报告】', text='交易所尚未发布公告。')], 'news:jin10-flash')
    org.replay_batch(path, batch)
    report, denied = org.show(path, batch)['records']
    assert report['credit'] == '金十数据' and report['issuer'] == '例示科技' and report['site'] is None
    assert report['issuer_evidence']['quote'] in text and denied['issuer'] is None


def test_capture_commits_raw_before_automatic_projection(tmp_path, monkeypatch):
    path = tmp_path / 'cache.db'
    original = org.project
    seen = []

    def fail(db, batch_id, *args):
        seen.append(cache.replay(path, batch_id))  # independent connection can already see the object
        raise ValueError('synthetic downstream failure')

    with monkeypatch.context() as patch:
        patch.setattr(org, 'project', fail)
        try:
            cache.capture(path, 'news:wire', [dict(title='已缓存')], stage='parsed_rows')
        except ValueError as exc:
            assert str(exc) == 'synthetic downstream failure'
    receipt, = seen
    assert receipt['rows'] == [dict(title='已缓存')] and org.project is original
    assert org.show(path, receipt['id'])['status'] == 'pending'
    assert org.catch_up(path)['projected_rows'] == 1
    next_batch = cache.capture(path, 'news:wire', receipt['rows'], stage='parsed_rows')
    assert org.show(path, next_batch)['records'][0]['title'] == '已缓存'
