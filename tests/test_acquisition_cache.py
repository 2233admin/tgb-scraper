import sqlite3
from contextlib import closing

import pytest

from nmd_runtime.acquisition_cache import capture, recent, replay


def test_batch_identity_is_not_content_identity(tmp_path):
    db = tmp_path/'cache.db'
    a,b = {'title':'甲','id':1},{'title':'乙','id':2}
    ids=[capture(db, source, rows, stage='parsed') for source,rows in [
        ('news:board',[b,a,b]),('news:board',[b,a,b]),('hot:board',[a,b])]]
    assert len(set(ids)) == 3
    assert replay(db,ids[0])['rows'] == [b,a,b]
    assert replay(db,ids[0])['sha256'] == replay(db,ids[1])['sha256']
    assert [x['id'] for x in recent(db,'news:board')] == ids[:2][::-1]
    assert replay(db,ids[2])['rows'] == [a,b]


def test_empty_response_error_and_corruption_are_distinct(tmp_path):
    db = tmp_path/'cache.db'
    empty=capture(db,'hot:search',[],stage='opencli_records',scope='词')
    error=capture(db,'hot:search',None,stage='opencli_records',scope='词',error='TimeoutError')
    assert replay(db,empty)['rows'] == []
    err=replay(db,error); assert err['rows'] is None and err['count'] is None and err['error']=='TimeoutError'
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("UPDATE objects SET payload=x'00'")
    with pytest.raises(ValueError, match='corrupt'):
        replay(db,empty)


def test_cache_does_not_persist_credentials_or_change_input(tmp_path):
    db = tmp_path/'cache.db'
    rows = [{'id':3,'headers':{'Authorization':'private'},'url':'https://user:pass@host/doc?id=1&xsec_token=private'}]
    stored = replay(db,capture(db,'hot:xhs',rows,stage='opencli_records'))['rows']
    assert stored == [{'id':3,'headers':{'Authorization':'[redacted]'},'url':'https://host/doc?id=1&xsec_token=[redacted]'}]
    assert rows[0]['headers']['Authorization'] == 'private'
