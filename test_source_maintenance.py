import json

import pytest

import gen_sources
import source_maintenance as view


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
    assert len(rows) == 5
    same = rows['news:same']
    assert all(same[k] == v for k, v in receipt.items())
    assert (same['name'], same['interval_minutes']) == ('覆盖', 5)
    assert rows['news:old']['last_success_at'] is None
    assert rows['hot:same']['last'] is None
    view.main(['--summary'])
    counts = json.loads(capsys.readouterr().out)
    assert counts['news'] == {'total': 4, 'categories': {outcome: 1, 'legacy': 1, 'skip': 1, 'no_receipt': 1}}
    assert counts['hot']['categories'] == {'unknown': 1}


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
