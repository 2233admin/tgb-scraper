from contextlib import closing
import sqlite3

import pytest

from nmd_runtime.acquisition_cache import capture
import history.qiuwen as q
from history.qiuwen_job import REL, edition_records


def test_add_story_to_already_captured_month(tmp_path, monkeypatch):
    month = '2019-02'
    old, new = ({'key':k,'edition_month':month} for k in ('old','new'))
    path = tmp_path/REL
    original = capture(path,'periodical:qiuwen',[old],stage='reviewed_issue_month_v1',scope=month)
    monkeypatch.setattr(q,'EDITION_MONTHS',{month})
    monkeypatch.setattr(q,'edition_keys',lambda m: {'old','new'},raising=False)
    monkeypatch.setattr(q,'reviewed_edition_row',lambda r:r in (old,new))
    requests = []
    def fetch(client, month, *, keys):
        requests.append(keys)
        return [new]
    monkeypatch.setattr(q,'edition',fetch)
    first = list(edition_records(tmp_path,None))
    assert [x[0] for x in first] == [old,new]
    assert first[0][1].endswith(f'#batch={original}&ordinal=0')
    assert list(edition_records(tmp_path,None)) == first
    assert requests == [{'new'}]
    with closing(sqlite3.connect(path)) as db:
        assert db.execute('SELECT count(*) FROM batches').fetchone()[0] == 2


def test_saved_overlap_is_not_silently_counted_twice(tmp_path,monkeypatch):
    month = '2019-02'; row = {'key':'same','edition_month':month}
    for _ in range(2):
        capture(tmp_path/REL,'periodical:qiuwen',[row],stage='reviewed_issue_month_v1',scope=month)
    monkeypatch.setattr(q,'EDITION_MONTHS',{month})
    monkeypatch.setattr(q,'edition_keys',lambda m:{'same'},raising=False)
    monkeypatch.setattr(q,'reviewed_edition_row',lambda r:r==row)
    with pytest.raises(ValueError,match='duplicate'):
        list(edition_records(tmp_path,None))
