from contextlib import closing
from datetime import date
import json
import sqlite3

import pytest

from history.job import run, report, ordered_days
from nmd_runtime.acquisition_cache import replay

D = date.fromisoformat
RANGE = (D('2019-02-27'), D('2019-02-28'), D('2019-03-01'))


def row(day):
    return dict(key='print-1', date=str(day), title='刊期记录', url='https://example.org/1', material='edition_reference')


def test_priority_no_overlap_leap_and_cutoff():
    days = list(ordered_days(D('2018-01-01'), D('2019-02-28'), D('2026-12-08')))
    assert days[:2] == [D('2019-02-28'), D('2019-02-27')]
    boundary = days.index(D('2018-01-01'))
    assert days[boundary+1] == D('2019-03-01') and days[-1] == D('2026-12-08')
    assert len(set(days)) == len(days) == (days[-1]-min(days)).days+1
    assert D('2024-02-29') in days


def test_resume_empty_and_failure_dont_close_other_lanes(tmp_path):
    path = tmp_path/'job.sqlite3'
    def broken(c,d): raise ValueError('bad schema')
    def good(c,d): return [row(d)] if str(d) != '2019-02-27' else []
    lanes = {'paper':good, 'blocked':broken}
    run(path, RANGE, lanes, None, max_units=3)
    run(path, RANGE, lanes, None)
    counts = report(path)
    assert counts['lanes']['paper']['states'] == {'captured':2,'empty':1}
    assert counts['lanes']['blocked']['states'].get('captured',0) == 0
    assert counts['lanes']['blocked']['last_problem']['reason'].endswith('bad schema')
    with closing(sqlite3.connect(path)) as db:
        batches = db.execute("SELECT batch FROM units WHERE source='paper' ORDER BY rank").fetchall()
    assert [replay(path,b[0])['rows'] for b in batches] == [[row(RANGE[1])], [], [row(RANGE[2])]]
    run(path, RANGE, lanes, None)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT count(*) FROM batches WHERE source='job:paper'").fetchone()[0] == 3


@pytest.mark.parametrize('bad', ['foreign_date','duplicate'])
def test_reject_entire_malformed_source_day(tmp_path,bad):
    path = tmp_path/'job.sqlite3'
    def wrong(c,d): return [row(d), row(d if bad=='duplicate' else RANGE[0])]
    run(path, RANGE, {'paper':wrong}, None, max_units=1)
    assert report(path)['lanes']['paper']['states'] == {'error':1,'pending':2}


def test_interrupted_before_checkpoint_reuses_verified_receipt(tmp_path, monkeypatch):
    import history.job
    path = tmp_path/'job.sqlite3'
    def good(c,d): return [row(d)]
    real = history.job.replay
    monkeypatch.setattr(history.job, 'replay', lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt): run(path,RANGE,{'paper':good},None,max_units=1)
    monkeypatch.setattr(history.job, 'replay', real)
    def never(c,d): pytest.fail('duplicate request after crash')
    run(path,RANGE,{'paper':never},None,max_units=1)
    assert report(path)['lanes']['paper']['states'] == {'captured':1,'pending':2}


def test_manifest_mismatch_does_not_shift_existing_job(tmp_path):
    path = tmp_path/'job.sqlite3'
    run(path,RANGE,{'paper':lambda c,d:[row(d)]},None,max_units=1)
    with pytest.raises(ValueError, match='plan'):
        run(path,(RANGE[0],RANGE[0],RANGE[2]),{'paper':lambda c,d:[]},None)


def test_transient_day_is_retried_after_cooldown(tmp_path,monkeypatch):
    import history.job
    path=tmp_path/'job.sqlite3';attempts=[]
    def once(c,d):
        attempts.append(d)
        if len(attempts)==1: raise RuntimeError('temporary')
        return [row(d)]
    run(path,RANGE,{'paper':once},None,max_units=1)
    monkeypatch.setattr(history.job.time,'time',lambda: 4102444800.)
    run(path,RANGE,{'paper':once},None,max_units=1)
    assert attempts==[RANGE[1],RANGE[1]]
    assert report(path)['lanes']['paper']['states']=={'captured':1,'pending':2}

def test_failure_history_keeps_every_reason(tmp_path,monkeypatch):
    import history.job
    path=tmp_path/'job.sqlite3'
    def bad(c,d): raise RuntimeError('bad schema')
    run(path,RANGE,{'paper':bad},None,max_units=1)
    monkeypatch.setattr(history.job.time,'time',lambda: 4102444800.)
    run(path,RANGE,{'paper':bad},None,max_units=1)
    with closing(sqlite3.connect(path)) as db:
        reasons=[r[0] for r in db.execute('SELECT reason FROM unit_events ORDER BY rowid')]
    assert reasons==['RuntimeError: bad schema','RuntimeError: bad schema']

def test_stale_active_unit_reclaimed_mid_run(tmp_path):
    path=tmp_path/'job.sqlite3'; seen=[]
    def lane(c,d):
        seen.append(d)
        if len(seen)==1:
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE units SET state='active',updated='2000-01-01 00:00:00' WHERE source='paper' AND day=?",(str(RANGE[0]),))
        return [row(d)]
    run(path,RANGE,{'paper':lane},None)
    assert seen[1]==RANGE[0]
    assert report(path)['lanes']['paper']['states']=={'captured':3}


def test_outside_archive_range_not_counted_as_empty(tmp_path):
    path=tmp_path/'job.sqlite3'; full=lambda c,d:[row(d)]
    lanes={'wire':full, 'chart':full}; windows={'chart':[str(RANGE[0]),str(RANGE[0])]}
    run(path,RANGE,lanes,None,windows=windows)
    assert report(path)['lanes']['chart']['states']=={'captured':1}
    assert report(path)['lanes']['wire']['states']=={'captured':3}
    with pytest.raises(ValueError,match='plan mismatch'):
        run(path,RANGE,lanes,None)


def test_review_calendar_can_grow_without_treating_skipped_dates_as_empty(tmp_path):
    path=tmp_path/'sparse.sqlite3'; seen=[]
    def fetch(c,d):
        seen.append(str(d));return [row(d)]
    fetch.reviewed_dates={'2019-02-27'}; run(path,RANGE,{'paper':fetch},None)
    fetch.reviewed_dates.add('2019-03-01');run(path,RANGE,{'paper':fetch},None)
    assert seen==['2019-02-27','2019-03-01']
    assert report(path)['lanes']['paper']['states']=={'captured':2}
