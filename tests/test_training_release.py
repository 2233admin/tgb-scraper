import json
from datetime import date
from hashlib import sha256

import pytest

import training.release as r


def test_revised_url_and_reprinted_body_do_not_cross_holdout():
    def item(day, title, text, url):
        return {'day': day, 'title': title, 'text': text, 'origins': [{'url': url}]}
    rows = [item('2019-05-01','A','text a','u'), item('2025-01-01','B','text b','u'),
            item('2019-06-01','C','text b','v'), item('2019-07-01','CLEAN','own','w')]
    kept, rejected = r.split_rows(rows, '2025-01-01')
    assert [i['title'] for i in kept] == ['CLEAN']
    assert sorted(i['title'] for i in rejected) == ['A','B','C']


def test_release_reader_rejects_changed_bytes(tmp_path):
    path = tmp_path/'train.jsonl'; original = b'{"text":"approved"}\n'; path.write_bytes(original)
    spec = {'file':path.name,'sha256':sha256(original).hexdigest(),'rows':1}
    assert list(r.read_shard(tmp_path,spec)) == [{'text':'approved'}]
    path.write_bytes(b'{"text":"substitute"}\n')
    with pytest.raises(ValueError,match='digest'):
        list(r.read_shard(tmp_path,spec))


def test_month_precision_cannot_leak_across_split():
    row = dict(edition_month='2020-02',title='Feature',text='Reported in the February issue',origins=[{'url':'u'}])
    assert r.bounds(row) == (date(2020,2,1), date(2020,2,29))
    assert r.split_rows([row], '2020-02-20') == ([], [row])
    assert r.split_rows([row], '2020-03-01') == ([row], [])


def test_mainland_coverage_does_not_fill_months_from_excerpts_or_holdout():
    from training.coverage import count_months
    def sample(key, day=None, edition=None, kind='full_text', group='qiuwen-by-sa'):
        return dict(id=key,group=group,material=kind,day=day,edition_month=edition,origins=[dict(
            publisher='《求闻》编译组',locator='ops/history-qiuwen/job.sqlite3#batch=test&ordinal=0')])
    train=[sample('a',edition='2019-02'),sample('b',day='2019-03-02',kind='excerpt'),
           sample('c',day='2019-01-01',group='licensed-text')]
    held=[sample('d',day='2019-04-03')]
    rpt=count_months('2019-01-01','2019-04-30',{'train':train,'holdout':held})
    assert rpt['train_full_months']==['2019-02']
    assert rpt['any_split_full_months']==['2019-02','2019-04']
    assert list(rpt['months'])==['2019-01','2019-02','2019-03','2019-04']
    assert rpt['months']['2019-01']=={}
    assert rpt['months']['2019-03']['train']['《求闻》编译组']=={'excerpt':1}
    assert rpt['months']['2019-02']['train']['《求闻》编译组']=={'full_text':1}
    with pytest.raises(ValueError,match='duplicate'):
        count_months('2019-01-01','2019-04-30',{'train':train,'holdout':held+train[:1]})


def test_missing_reviewed_key_cannot_publish_partial_package(tmp_path, monkeypatch):
    import history.domestic_job as oe
    import history.qiuwen_job as qw
    monkeypatch.setattr(oe,'_history',lambda *args: iter(()))
    monkeypatch.setattr(qw,'_history',lambda *args: iter(()))
    with pytest.raises(ValueError, match='missing reviewed'):
        oe.freeze(tmp_path,date(2018,1,1),date(2026,12,8),expected_keys={'missing'})
    with pytest.raises(ValueError, match='missing reviewed'):
        qw.package(tmp_path,expected_keys={'missing'})
    assert not list(tmp_path.rglob('*.jsonl'))
