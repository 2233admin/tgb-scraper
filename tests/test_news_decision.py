import hashlib
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

import newsroom.decision as decision
from cn_news_history import finish_source, record_candidates, start_source
from cn_news_status import SOURCES


NOW = datetime(2026, 12, 6, 12, tzinfo=timezone.utc)
OLD = NOW - timedelta(days=1)


def wiki(n, **changes):
    return dict(dict(title=f'自拟报道{n}', published_on='2026-11-01', date_source='Template:Date',
                     publisher='中文维基新闻', attribution='维基新闻及各条目贡献者', text='自拟正文',
                     revision_id=n, page_id=n, url=f'https://zh.wikinews.org/wiki/Special:PermanentLink/{n}',
                     text_license='CC BY 4.0', license_policy_url='https://zh.wikinews.org/wiki/Wikinews:版权信息'),
                **changes)


def archive(path, *rows):
    path.write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf-8')


def record(conn, batch, source, when, titles):
    rows = [(source, f'https://example.test/{source}/{i}', '2026-11-01', 'day', '测试来源', title,
             'https://example.test/rights') for i, title in enumerate(titles)]
    outcomes = {row[1]: ('verified', None) for row in rows}
    record_candidates(conn, batch, source, list(outcomes), when)
    finish_source(conn, batch, source, when, dict(discovered=len(rows), verified=len(rows), writes=0, errors=[]),
                  outcomes, rows)


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = tmp_path / 'history.sqlite'
    monkeypatch.setattr(decision, '_now', lambda: NOW)
    for source in SOURCES:
        start_source(path, 'baseline', source, OLD, 'test')
        with closing(sqlite3.connect(path)) as conn, conn:
            assert conn.execute('PRAGMA journal_mode=WAL').fetchone() == ('wal',)
            record(conn, 'baseline', source, OLD, [f'旧标题-{source}'])
    return path


def snapshot(store, sid):
    raw = (store / f'{sid}.json').read_bytes()
    assert hashlib.sha256(raw).hexdigest() == sid
    return json.loads(raw.decode('utf-8'))


def test_pinned_cut_and_offline_replay(db, tmp_path, monkeypatch):
    store, path, output = (tmp_path / name for name in ('store', 'wiki.jsonl', 'training.jsonl'))
    original, late = wiki(1), wiki(2, title='后到的授权标题')
    archive(path, original)
    when = OLD + timedelta(minutes=1)  # Claimed observation predates both freezes; commit visibility differs.
    start_source(db, 'late', 'xinhua', when, 'test')
    with closing(sqlite3.connect(db)) as writer:
        record(writer, 'late', 'xinhua', when, ['更正标题', '新增标题'])

        def commit_at_cut():
            assert writer.in_transaction
            writer.commit()
            archive(path, original, late)
            return NOW

        with monkeypatch.context() as patch:
            patch.setattr(decision, '_now', commit_at_cut)
            first = decision.freeze(db, store, wikinews=path)
        assert not writer.in_transaction
    s1 = snapshot(store, first)
    assert datetime.fromisoformat(s1['decision_at']) == NOW
    assert sorted(r['title'] for r in s1['references']) == sorted(f'旧标题-{s}' for s in SOURCES)
    for row in s1['references']:
        assert row['url'].startswith('https://example.test/') and datetime.fromisoformat(row['checked_at']) == OLD
    assert [r['title'] for r in s1['licensed']] == [original['title']]
    receipt = decision.export(store, first, output)
    raw = output.read_bytes()
    assert receipt['rows'] == 1 and receipt['sha256'] == hashlib.sha256(raw).hexdigest()
    row, = [json.loads(line) for line in raw.decode('utf-8').splitlines()]
    model = row.pop('input')
    assert model['title'] == original['title'] and model['published_on'] == original['published_on']
    assert 'day' in model.values() and set(model.values()) == {original['title'], original['published_on'], 'day'}
    metadata = json.dumps(row, ensure_ascii=False)
    for value in (original['url'], original['attribution'], original['text_license']):
        assert value in metadata
    assert 'example.test' not in metadata and '旧标题' not in metadata

    archive(path, late, original)
    second = decision.freeze(db, store, wikinews=path)
    s2 = snapshot(store, second)
    assert sorted(r['title'] for r in s2['references']) == sorted(
        ['更正标题', '新增标题', *(f'旧标题-{s}' for s in SOURCES if s != 'xinhua')])
    assert {r['title'] for r in s2['licensed']} == {original['title'], late['title']}
    path.unlink()
    db.unlink()
    replay = tmp_path / 'replay.jsonl'
    decision.export(store, first, replay)
    assert replay.read_bytes() == raw
    decision.export(store, first, replay)
    with pytest.raises((FileExistsError, ValueError)):
        decision.export(store, second, replay)
    assert replay.read_bytes() == raw


def test_later_outcomes_and_reference_text_never_become_training_inputs(db, tmp_path):
    store, path = tmp_path / 'store', tmp_path / 'wiki.jsonl'
    original = wiki(1)
    archive(path, original)
    first = decision.freeze(db, store, wikinews=path)
    baseline = tmp_path / 'before.jsonl'
    decision.export(store, first, baseline)
    with closing(sqlite3.connect(db)) as writer, writer:
        writer.execute('ALTER TABLE article_versions ADD COLUMN reference_body TEXT')
        writer.execute('UPDATE article_versions SET reference_body=?', ('PRIVATE_REFERENCE_BODY',))
        writer.execute('CREATE TABLE later_outcomes (version_id INTEGER, event_id TEXT, label TEXT)')
        writer.execute('INSERT INTO later_outcomes SELECT id, ?, ? FROM article_versions',
                       ('AFTER_EVENT_MERGE', 'AFTER_SEARCH_SUCCEEDED'))
    archive(path, {**original, 'event_id': 'AFTER_EVENT_MERGE', 'label': 'AFTER_SEARCH_SUCCEEDED'})
    second = decision.freeze(db, store, wikinews=path)
    for name, sid in [('old', first), ('new', second)]:
        out = tmp_path / f'{name}.jsonl'
        decision.export(store, sid, out)
        raw = out.read_bytes()
        assert not any(marker in raw for marker in (b'PRIVATE_REFERENCE_BODY', b'AFTER_EVENT_MERGE', b'AFTER_SEARCH_SUCCEEDED'))
        assert json.loads(raw)['input'] == {'title': original['title'], 'published_on': original['published_on'], 'precision': 'day'}
        if name == 'old':
            assert raw == baseline.read_bytes()


@pytest.mark.parametrize('change', [dict(published_on=None), dict(published_on='2027-01-01'),
                                    dict(url='https://example.test/Special:PermanentLink/1'),
                                    dict(url='https://zh.wikinews.org/wiki/Special:PermanentLink/99'),
                                    dict(text_license=None), dict(text_license='CC BY 3.0'), dict(attribution=''),
                                    dict(license_policy_url='https://example.test/policy'), dict(publisher='other')])
def test_untrusted_first_record_cannot_train_or_extend_limit(db, tmp_path, change):
    path, store, output = (tmp_path / n for n in ('wiki.jsonl', 'store', 'out.jsonl'))
    archive(path, wiki(1, **change), wiki(2))
    try:
        sid = decision.freeze(db, store, wikinews=path, limit=1)
    except ValueError:  # Rejecting the whole malformed archive is also fail-closed.
        return
    assert decision.export(store, sid, output)['rows'] == 0
    assert output.read_bytes() == b''


def test_tampered_valid_json_rejected(db, tmp_path):
    store, output = tmp_path / 'store', tmp_path / 'out.jsonl'
    sid = decision.freeze(db, store)
    data = snapshot(store, sid)
    assert data['licensed'] == []
    data['references'][0]['title'] = '被篡改'
    (store / f'{sid}.json').write_text(json.dumps(data), encoding='utf-8')
    with pytest.raises(ValueError):
        decision.export(store, sid, output)
    assert not output.exists()


@pytest.mark.parametrize('args', [[], ['freeze'], ['export']])
def test_cli_has_no_historical_cutoff(args, tmp_path):
    result = subprocess.run([sys.executable, decision.__file__, *args, '--help'], cwd=tmp_path,
                            capture_output=True, check=True)
    assert b'--as-of' not in result.stdout
