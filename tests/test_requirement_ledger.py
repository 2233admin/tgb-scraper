import json
import sqlite3
from contextlib import closing

import pytest

import scripts.requirement_ledger as ledger


DAY = '2026-01-02'
CREATED = DAY + 'T01:00:00.000000+00:00'
CLAIMED = DAY + 'T01:00:00.000002+00:00'
FINISHED = DAY + 'T01:00:00.000004+00:00'
CUTOFF = DAY + 'T01:00:00.000005+00:00'
PDF = 'https://static.cninfo.com.cn/finalpage/2026-01-02/100001.PDF'
SHA = 'a' * 64


def task_row(receipt, **changes):
    return dict(source='jin10-flash', code='1', version='fixture', rule='jin10-public-source/1',
                run_id='run', part='part', seed='{}', created_at=CREATED, claimed_at=CLAIMED,
                finished_at=FINISHED, state='finished', receipt=json.dumps(receipt)) | changes


@pytest.mark.parametrize('cutoff, expected', [
    (DAY + 'T01:00:00.000001+00:00', 'queued'),
    (CLAIMED, 'queued'),
    (DAY + 'T01:00:00.000003+00:00', 'claimed'),
    (FINISHED, 'claimed'),
])
def test_finished_row_hides_later_claim_and_receipt(cutoff, expected):
    row = task_row(dict(outcome='same_source', steps=[dict(url='https://fixture.invalid/', status=200)]))
    view = ledger.followup(row, cutoff)
    assert view['execution'] == expected
    assert view['result'] is None
    assert view['receipt'] is None


@pytest.mark.parametrize('outcome, steps, state, execution', [
    ('not_attempted', [], 'stopped', 'not_attempted'),
    ('unknown', [], 'finished', 'unknown'),
    ('error', [dict(url='https://fixture.invalid/')], 'finished', 'attempt_recorded'),
    ('error', [dict(url='https://fixture.invalid/', status=503)], 'finished', 'response_recorded'),
    ('same_source', [dict(url='https://fixture.invalid/', status=200)], 'finished', 'response_recorded'),
])
def test_visible_execution_is_separate_from_lookup_result(outcome, steps, state, execution):
    receipt = dict(outcome=outcome, steps=steps)
    row = task_row(receipt, state=state)
    view = ledger.followup(row, CUTOFF)
    assert view['execution'] == execution
    assert view['result'] == outcome
    assert isinstance(view['receipt'], dict)
    assert ledger.followup(row, CUTOFF) == view


@pytest.mark.parametrize('evidence_change, step_change, expected', [
    ({}, {}, 'issuer_original_matched'),
    ({'page': None}, {}, 'insufficient_evidence'),
    ({'quote': ''}, {}, 'insufficient_evidence'),
    ({}, {'url': PDF.replace('100001', '100002')}, 'insufficient_evidence'),
    ({}, {'method': 'POST'}, 'insufficient_evidence'),
    ({}, {'status': 404}, 'insufficient_evidence'),
    ({}, {'path': None}, 'insufficient_evidence'),
    ({}, {'path': SHA + '.bin'}, 'insufficient_evidence'),
    ({}, {'sha256': None}, 'insufficient_evidence'),
])
def test_filing_match_needs_quote_and_retained_candidate_response(evidence_change, step_change, expected):
    index = dict(method='POST', status=200, url='https://fixture.invalid/index',
                 path='b' * 64 + '.json', sha256='b' * 64)
    pdf = dict(method='GET', status=200, url=PDF, path=SHA + '.pdf', sha256=SHA) | step_change
    receipt = dict(outcome='issuer_original_matched', candidate_url=PDF, steps=[index, pdf],
                   evidence=dict(page=2, quote='公司已收到补偿款。') | evidence_change)
    view = ledger.followup(task_row(receipt, rule='jin10-cninfo/1'), CUTOFF)
    assert view['execution'] == 'response_recorded'
    assert view['result'] == expected
    assert isinstance(view['receipt'], dict)


def batch(id_, scope, outcome, count, *, source='hot:search', stage='opencli_records'):
    return dict(id=id_, source=source, scope=scope, stage=stage, captured_at=CREATED,
                outcome=outcome, count=count, sha256=SHA if outcome != 'error' else None,
                error='TimeoutError' if outcome == 'error' else None)


def test_keyword_coverage_replays_only_matching_receipts():
    jobs = [dict(id='search', board='board', argv=['search', '{keyword}'], keywords=['alpha', 'beta', 'gamma'])]
    maintenance = {'hot:search': 'unknown'}
    batches = [batch('a', 'alpha', 'empty', 0), batch('b', 'beta', 'error', None),
               batch('news', 'gamma', 'captured', 3, source='news:search'),
               batch('projection', 'gamma', 'captured', 2, stage='projection'),
               batch('other-keyword', 'delta', 'captured', 1)]
    rows = ledger.hot_rows(jobs, maintenance, batches, DAY)
    row, = rows
    assert row['source'] == 'hot:search'
    assert row['status'] == 'receipt_visibility_gap'
    assert row['missing_scopes'] == ['gamma']
    assert sorted((b['id'], b['scope'], b['outcome'], b['count']) for b in row['batches']) == [
        ('a', 'alpha', 'empty', 0), ('b', 'beta', 'error', None)]
    assert ledger.hot_rows(jobs, maintenance, batches, DAY) == rows

    complete, = ledger.hot_rows(jobs, maintenance, batches + [batch('c', 'gamma', 'captured', 1)], DAY)
    assert complete['status'] == 'receipt_visibility_gap'  # All scopes seen, but maintenance still says unknown.
    assert complete['missing_scopes'] == []


def test_plain_jobs_distinguish_empty_receipt_from_no_window_evidence():
    jobs = [dict(id=name, board='board', argv=[name]) for name in ['plain', 'silent']]
    batches = [batch('empty', '', 'empty', 0, source='hot:plain'),
               batch('news', '', 'captured', 9, source='news:silent')]
    rows = ledger.hot_rows(jobs, {'hot:plain': 'empty', 'news:silent': 'updated'}, batches, DAY)
    assert sorted(r['source'] for r in rows) == ['hot:plain', 'hot:silent']
    by_source = {r['source']: r for r in rows}
    plain, silent = by_source['hot:plain'], by_source['hot:silent']
    assert plain['status'] == 'receipt_observed'
    assert plain['missing_scopes'] == []
    receipt, = plain['batches']
    assert (receipt['id'], receipt['scope'], receipt['outcome'], receipt['count']) == ('empty', '', 'empty', 0)
    assert silent['status'] == 'no_window_evidence'
    assert silent['batches'] == []


def test_reader_cannot_write_or_create_database(tmp_path):
    path = tmp_path / 'fixture.sqlite3'
    with pytest.raises((sqlite3.OperationalError, FileNotFoundError)):
        with ledger.reader(path):
            pass
    assert not path.exists()

    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE sample(value TEXT)')
        db.execute("INSERT INTO sample VALUES ('kept')")
    with ledger.reader(path) as db:
        assert db.execute('SELECT value FROM sample').fetchone()[0] == 'kept'
        with pytest.raises(sqlite3.OperationalError, match='readonly'):
            db.execute('DELETE FROM sample')
