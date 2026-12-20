import hashlib
import json

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import newsroom.gen_sources as gen_sources
import newsroom.source_maintenance as view


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.setattr(gen_sources, 'ROOT', tmp_path)
    monkeypatch.setattr(view, 'EXTRA', [dict(id='same', name='覆盖', kind='rss', interval_minutes=5)])
    news = [dict(id=id_, kind=kind) for id_, kind in [('same', 'rss'), ('old', 'rss'), ('off', 'x_search'), ('new', 'rss')]]
    (tmp_path / 'sources.json').write_text(json.dumps({'sources': news}), encoding='utf-8')
    jobs = [dict(id='same', board='榜单', argv=['SECRET'])]
    (tmp_path / 'crawlers.json').write_text(json.dumps({'jobs': jobs}), encoding='utf-8')
    (tmp_path / 'data').mkdir()
    return tmp_path / 'data' / 'health.json'


@pytest.mark.parametrize('outcome', ['updated', 'unchanged', 'empty', 'error'])
def test_inventory_and_summary(registry, capsys, outcome):
    receipt = dict(outcome=outcome, last=90, last_success_at=42, reason='timeout', parsed_rows=2, written_rows=0, retry_at=100)
    registry.write_text(json.dumps({'same': receipt, 'old': {'last': 10, 'state': 'active'}, 'orphan': {}}))
    view.main([])
    output = capsys.readouterr().out
    assert 'SECRET' not in output
    rows = {r['id']: r for r in json.loads(output)}
    assert len(rows) == 7
    same = rows['news:same']
    assert all(same[k] == v for k, v in receipt.items())
    assert (same['name'], same['interval_minutes']) == ('覆盖', 5)
    assert rows['news:old']['last_success_at'] is None
    assert rows['hot:same']['last'] is None
    view.main(['--summary'])
    counts = json.loads(capsys.readouterr().out)
    assert counts['news'] == {'total': 4, 'categories': {outcome: 1, 'legacy': 1, 'skip': 1, 'no_receipt': 1}}
    assert counts['hot']['categories'] == {'unknown': 1}
    assert counts['index']['categories'] == {'missing': 2}
    assert counts['index']['coverage'] == {'unavailable': 2}
    assert set(counts['index']['sources']) == {'index:douyin', 'index:xiaohongshu'}


def test_missing_health_and_single_selection(registry, capsys):
    view.main(['--source', 'hot:same'])
    row, = json.loads(capsys.readouterr().out)
    assert row['outcome'] == row['scope'] == row['checkpoint'] == 'unknown'
    assert not registry.exists()
    view.main(['--source', 'same'])
    assert len(json.loads(capsys.readouterr().out)) == 2


@pytest.mark.parametrize('bad', ['{SECRET', '[]', '{"same": null}', '{"same": {"outcome":"updated"}}'])
def test_corrupt_health_is_not_empty(registry, capsys, bad):
    registry.write_text(bad)
    with pytest.raises(SystemExit) as exc:
        view.main(['--summary'])
    captured = capsys.readouterr()
    assert exc.value.code != 0 and not captured.out
    assert 'health.json' in captured.err and 'SECRET' not in captured.err


def write_shard(root, file, stamp, values):
    path = root / file
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.table({'taken_at': [stamp] * len(values), 'value': values}), path)
    return dict(file=file, taken_at=stamp, sha256=hashlib.sha256(path.read_bytes()).hexdigest())


def write_report(root, latest):
    path = root / 'social-asset/feed-pit.json'
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({'generated_at': '2026-12-06T14:00:00+08:00', 'latest': latest}), encoding='utf-8')


def test_feed_coverage_compares_each_platform_with_its_actual_latest(registry, capsys):
    root = registry.parent / 'index'
    write_shard(root, 'douyin/2026-12-06/part-235959.parquet', '2026-12-05 08:00', [1])
    dy = write_shard(root, 'douyin/2026-12-05/part-000001.parquet', '2026-12-06 12:00', [1, 2])
    old = write_shard(root, 'xiaohongshu/2026-12-06/part-095901.parquet', '2026-12-06 09:59', [1, 2])
    xhs = write_shard(root, 'xiaohongshu/2026-12-06/part-110001.parquet', '2026-12-06 11:00', [3])
    write_report(root, {'douyin': dy, 'xiaohongshu': old})

    rows = {row['id']: row for row in view.inventory()}
    current, behind = rows['index:douyin'], rows['index:xiaohongshu']
    assert current['raw'] == dict(dy, rows=2)
    assert current['processed'] == dy and current['coverage'] == 'current'
    assert current['generated_at'] == '2026-12-06T14:00:00+08:00'
    assert behind['raw'] == dict(xhs, rows=1)
    assert behind['processed'] == old and behind['coverage'] == 'behind'
    view.main(['--summary', '--source', 'index:xiaohongshu'])
    index_summary = json.loads(capsys.readouterr().out)['index']
    assert index_summary['total'] == 1
    assert index_summary['sources'] == {'index:xiaohongshu': {'category': 'available', 'coverage': 'behind'}}

    rewritten = write_shard(root, dy['file'], dy['taken_at'], [3, 4])
    row, = view.inventory('douyin')
    assert row['raw']['sha256'] == rewritten['sha256'] != dy['sha256']
    assert row['coverage'] == 'mismatch'


@pytest.mark.parametrize(('receipt', 'status'), [
    (None, 'missing'), ('{', 'unreadable'),
    ('{"generated_at":"2026-12-06T14:00:00+08:00","latest":{}}', 'missing'),
    ('{"generated_at":"2026-12-06T14:00:00+08:00","latest":{"douyin":{}}}', 'unreadable'),
])
def test_feed_without_processed_evidence(registry, receipt, status):
    root = registry.parent / 'index'
    raw = write_shard(root, 'douyin/2026-12-06/part-100001.parquet', '2026-12-06 10:00', [1])
    if receipt is not None:
        (root / 'social-asset').mkdir()
        (root / 'social-asset/feed-pit.json').write_text(receipt, encoding='utf-8')
    row, = view.inventory('index:douyin')
    assert row['raw'] == dict(raw, rows=1) and row['category'] == 'available'
    assert row['processed'] is None and row['receipt_status'] == status
    assert row['coverage'] == 'unavailable'


@pytest.mark.parametrize('damage', ['invalid_parquet', 'missing_column', 'mixed_minutes'])
def test_unreadable_shard_is_not_missing_or_current(registry, damage):
    root = registry.parent / 'index'
    raw = write_shard(root, 'douyin/2026-12-06/part-100001.parquet', '2026-12-06 10:00', [1])
    write_report(root, {'douyin': raw})
    bad = root / 'douyin/2026-12-06/part-110001.parquet'
    if damage == 'invalid_parquet':
        bad.write_bytes(b'incomplete')
    elif damage == 'missing_column':
        pq.write_table(pa.table({'value': [1]}), bad)
    else:
        pq.write_table(pa.table({'taken_at': ['2026-12-06 10:00', '2026-12-06 11:00']}), bad)
    rows = {row['id']: row for row in view.inventory()}
    unreadable, missing = rows['index:douyin'], rows['index:xiaohongshu']
    assert unreadable['category'] == 'unreadable' and missing['category'] == 'missing'
    assert unreadable['raw'] is missing['raw'] is None
    assert unreadable['unreadable_file'] == bad.relative_to(root).as_posix()
    assert unreadable['processed'] == raw
    assert unreadable['coverage'] == missing['coverage'] == 'unavailable'
