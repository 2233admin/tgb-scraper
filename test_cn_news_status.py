import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from cn_news_status import news_status, record_check


START = datetime(2026, 12, 6, 2, tzinfo=timezone.utc)


def test_no_receipt_is_unknown_and_read_does_not_create_db(tmp_path):
    path = tmp_path / 'reference.sqlite'
    assert all(row['status'] == 'unknown' for row in news_status(path)['sources'].values())
    assert not path.exists()
    with closing(sqlite3.connect(path)) as db:
        db.execute('create table articles(source, published_at)')
        db.execute("insert into articles values ('xinhua', '2026-12-06')")
        db.commit()
    assert news_status(path)['sources']['xinhua']['last_success_at'] is None


def test_zero_writes_can_be_verified_and_expire_without_another_run(tmp_path):
    path = tmp_path / 'index.sqlite'
    with closing(sqlite3.connect(path)) as db, db:
        record_check(db, 'xinhua', checked_at=START, discovered=2, verified=2, writes=0, errors=[])
    result = news_status(path, now=START)['sources']['xinhua']
    assert (result['status'], result['writes']) == ('verified', 0)
    due = datetime.fromisoformat(result['next_check_at'])
    assert due > START
    assert news_status(path, now=due)['sources']['xinhua']['status'] == 'due'


@pytest.mark.parametrize('n,ok,errors', [(2, 1, ['timeout']), (0, 0, []), (1, 1, ['write failed'])])
def test_failed_check_does_not_hide_behind_recent_success(tmp_path, n, ok, errors):
    path = tmp_path / 'index.sqlite'
    later = START + timedelta(minutes=1)
    with closing(sqlite3.connect(path)) as db, db:
        record_check(db, 'qiushi', checked_at=START, discovered=1, verified=1, writes=0, errors=[])
        record_check(db, 'qiushi', checked_at=later, discovered=n, verified=ok, writes=0, errors=errors)
    row = news_status(path, now=later)['sources']['qiushi']
    assert row['status'] == 'unknown' and row['errors']
    assert datetime.fromisoformat(row['last_success_at']) == START
    assert datetime.fromisoformat(row['checked_at']) == later
