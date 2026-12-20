import sqlite3
from contextlib import closing

import nmd_runtime.acquisition_cache as cache
import newsroom.list_coverage as coverage


def snapshot(root, ids, *, source=coverage.SINA, scope='', old=None, error=None):
    rows = [dict(_origin_key='id:' + k, title=k, published_at=('2020-01-01' if k == old else '2099-01-01') + 'T12:00:00+00:00', published_at_precision='second') for k in ids]
    return cache.capture(root/'acquisition-cache.sqlite3', source, None if error else rows, stage='parsed_rows', scope=scope, error=error)


def test_review_survives_a_quiet_pair_and_only_explicit_ack_clears_it(tmp_path):
    a = snapshot(tmp_path, ['a', 'b', 'c'])
    b = snapshot(tmp_path, ['d', 'a', 'x'], old='x')
    snapshot(tmp_path, ['foreign'], scope='other')
    snapshot(tmp_path, ['foreign'], source='hot:sinafinance-news')
    c = snapshot(tmp_path, ['e', 'd', 'a'])
    view = coverage.view(tmp_path)
    baseline, inserted, normal = view['recent']
    assert baseline['status'] == 'baseline'
    assert (inserted['previous'], inserted['batch'], inserted['overlap'], inserted['added_ranks']) == (a, b, 1, [1, 3])
    assert set(inserted['reasons']) >= {'non_prefix_arrival', 'older_than_previous_capture'}
    assert inserted['items'][0]['rank'] == 3 and inserted['items'][0]['origin'] == 'id:x'
    assert normal['batch'] == c and normal['status'] == 'no_signal'
    assert not (tmp_path/coverage.LOG).exists()
    for _ in range(2):
        pending = coverage.patrol(tmp_path)
        assert [p['batch'] for p in pending] == [b]
    assert [p['batch'] for p in coverage.view(tmp_path)['open']] == [b]
    coverage.acknowledge(tmp_path, b, '核对了原始批次')
    assert not coverage.patrol(tmp_path)
    assert coverage.view(tmp_path)['recent'][1]['status'] == 'review'
    with closing(sqlite3.connect(tmp_path/coverage.LOG)) as log:
        assert log.execute('SELECT count(*),max(note) FROM reviews').fetchone() == (1, '核对了原始批次')


def test_error_does_not_bridge_two_successes(tmp_path):
    snapshot(tmp_path, ['a','b'])
    e = snapshot(tmp_path, [], error='TimeoutError')
    snapshot(tmp_path, ['c','d'])
    baseline, failed, after = coverage.view(tmp_path)['recent']
    assert failed['batch'] == e and failed['status'] == 'unassessable'
    assert after['status'] == 'baseline_after_gap' and after['overlap'] is None


def test_disjoint_full_pages_and_repeated_identity(tmp_path):
    snapshot(tmp_path, [str(i) for i in range(50)])
    snapshot(tmp_path, [str(i) for i in range(50,100)])
    snapshot(tmp_path, ['x','x'])
    _, gap, dup = coverage.view(tmp_path)['recent']
    assert gap['overlap'] == 0 and 'no_shared_anchor' in gap['reasons']
    assert dup['status'] == 'unassessable' and dup['overlap'] is None


def test_missing_and_broken_objects_do_not_report_success(tmp_path):
    assert coverage.view(tmp_path)['recent'] == []
    key = snapshot(tmp_path, ['x'])
    with closing(sqlite3.connect(tmp_path/'acquisition-cache.sqlite3')) as db, db:
        db.execute('UPDATE objects SET payload=?', (b'broken',))
    record, = coverage.patrol(tmp_path)
    assert record['status'] == 'unassessable' and record['batch'] == key


def test_changed_checkpoint_object_wakes_patrol_without_new_batch(tmp_path):
    key = snapshot(tmp_path, ['x'])
    assert not coverage.patrol(tmp_path)
    with closing(sqlite3.connect(tmp_path/coverage.CACHE)) as db, db:
        db.execute('UPDATE objects SET payload=?', (b'broken',))
    record, = coverage.patrol(tmp_path)
    assert record['status'] == 'unassessable' and record['batch'] == key


def test_status_exits_for_open_review_and_prints_both_replay_commands(tmp_path, monkeypatch, capsys):
    import nmd_runtime.status as status
    root = tmp_path/'data'
    root.mkdir()
    with closing(sqlite3.connect(root/'state.db')) as db:
        db.executescript('CREATE TABLE seen(code); CREATE TABLE dead(code); CREATE TABLE cursor(board,next_page);')
    monkeypatch.setattr(status, 'ROOT', tmp_path)
    monkeypatch.setattr(status, 'SNAP', root/'status.json')
    for source in coverage.SOURCES:
        if source != coverage.SINA:
            snapshot(root, ['a'], source=source)
    a = snapshot(root, ['a','b','c'])
    b = snapshot(root, ['a','x','b'], old='x')
    assert status.main() == 2
    msg = capsys.readouterr().err
    assert 'COVERAGE_REVIEW open=1' in msg and 'id:x' in msg
    assert all('python acquisition_cache.py replay '+batch in msg for batch in [a,b])
    assert status.main() == 2
    coverage.acknowledge(root, b, '已复核')
    assert status.main() == 0


def test_interleaved_sources_do_not_borrow_reviews_or_skip_batches(tmp_path):
    src = 'news:jin10-flash'
    snapshot(tmp_path, ['a', 'b'])
    first = snapshot(tmp_path, ['a', 'b'], source=src)
    sina_review = snapshot(tmp_path, ['a', 'old'], old='old')
    assert coverage.patrol(tmp_path)[0]['batch'] == sina_review
    assert not coverage.patrol(tmp_path, src)
    wire_review = snapshot(tmp_path, ['a', 'old'], old='old', source=src)
    alert, = coverage.patrol(tmp_path, src)
    assert (alert['source'], alert['previous'], alert['batch']) == (src, first, wire_review)
    assert coverage.view(tmp_path, src)['open'] == [alert]
    assert coverage.acknowledge(tmp_path, wire_review, '核过该源') == src
    assert not coverage.patrol(tmp_path, src)
    assert [r['batch'] for r in coverage.patrol(tmp_path)] == [sina_review]
