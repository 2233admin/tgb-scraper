from contextlib import closing
from datetime import date
import json
import sqlite3

import pytest
from nmd_runtime.acquisition_cache import capture
from finance.history_read import LANES, report
from history.job import setup, STAGE

DAY = '2018-12-19'


def save(data, lane, rows, receipt_lane=None):
    path = data / 'ops' / LANES[lane] / 'job.sqlite3'
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as db:
        setup(db, (date.fromisoformat(DAY),) * 3, [lane])
    batch = capture(path, 'job:' + (receipt_lane or lane), rows, stage=STAGE, scope=DAY)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE units SET n=?, batch=?, state='captured'", (len(rows), batch))
        # Invalid pointers are harmless outside the reader's lane and year.
        db.executemany("INSERT INTO units(source,day,state,batch) VALUES(?,?,'captured','missing')",
                       [('foreign', DAY), (lane, '2019-01-01')])
    return path


def row(key='1', title='普通消息', **fields):
    return dict(key=key, date=DAY, title=title, url='https://example.org/1', material='reference', **fields)


def test_filtered_report_counts_independent_evidence(tmp_path):
    wire = 'eastmoney-wire-102'
    path = save(tmp_path, wire, [row(title='央行谈汇率', text='央行和国债。勿导出这句话', column='102', url_role='cursor_page'),
                                 row('2', publisher='高盛', section='科技', topic_evidence={'港股':'港股'})])
    before = path.read_bytes()
    save(tmp_path, 'mainland-press', [row(section='财经', index_time='12-19 12:15'), row('3','央行', section='社会')])
    r = report(tmp_path, topic='债券', day=DAY, limit=1)
    assert (r['records'], r['matched_records'], r['unique_source_keys'], r['source_days']) == (3,1,3,2)
    assert (r['overlap'], r['unclassified']) == (1,2)
    assert r['by_topic']['央行'] == r['by_topic']['债券'] == r['by_topic']['外汇'] == 1
    assert sum(r['by_topic'].values()) == 3
    assert len(r['month_topics']) == 12 and all(len(m) == 17 for m in r['month_topics'].values())
    assert r['month_topics']['2018-12'] == r['by_topic']
    assert r['unit_states']['2018-12'][wire] == {'not_scheduled':30, 'captured':1}
    sample, = r['sample']
    assert sample['url_role'] == 'cursor_page' and sample['column'] == '102'
    assert sample['topic_evidence'] == {'央行':{'title':'央行','text':True}, '外汇':{'title':'汇率'}, '债券':{'text':True}}
    assert '勿导出' not in json.dumps(r, ensure_ascii=False) and path.read_bytes() == before
    empty = report(tmp_path, topic='债券', day=DAY, limit=0)
    assert empty == dict(r, sample=[])


def test_foreign_receipt_rejected(tmp_path):
    save(tmp_path, 'cnstock-paper', [row()], receipt_lane='other')
    with pytest.raises(ValueError, match='checkpoint mismatch'):
        report(tmp_path)


def test_fed_event_brief_not_publisher(tmp_path):
    save(tmp_path, 'fomc-2018', [row(event_brief='美联储上调目标区间', decision='raise', target_low_pct=2.25,
                                   target_high_pct=2.5, decision_time=DAY+'T14:00:00-05:00'), row('2', publisher='央行')])
    r = report(tmp_path, topic='央行')
    sample, = r['sample']
    assert r['unclassified'] == 1 and sample['topic_evidence'] == {'央行':{'event_brief':'美联储'}}
    assert (sample['event_brief'],sample['target_low_pct'],sample['target_high_pct'],sample['decision']) == (
        '美联储上调目标区间',2.25,2.5,'raise')
