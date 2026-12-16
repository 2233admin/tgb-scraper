'''Indexed incremental candidate lookup tests.'''

import sqlite3

from nmd_runtime import related


BASE = 1700000000000000
HOUR = 3600 * 1000000
DAY = 24 * HOUR


COPY_A = ('贵州茅台酒股份有限公司发布2026年半年度报告，'
 '报告期内实现营业收入四百亿元，同比增长一成，净利润两百亿元。'
 '公司称直销渠道占比提升，系列酒增长较快，下半年将继续推进渠道改革，'
 '维护市场价格稳定。证券代码600519。')


NEAR_A = ('贵州茅台酒股份有限公司发布2026年半年度报告，'
 '报告期内实现营业收入四百亿元，同比增长两成，净利润两百亿元。'
 '公司称直销渠道占比提升，系列酒增长较快，下半年将继续优化渠道结构，'
 '保障市场价格总体稳定。证券代码600519。')


OTHER_A = ('长江中下游迎来持续降雨过程，水利部门启动防汛应急响应，'
 '多座水库加大泄洪力度，沿江城市加强堤防巡查值守。')


FACTS = [{'kind': 'code', 'raw': '600519'}, {'kind': 'company', 'raw': '贵州茅台'}]


def fresh_db():
    db = sqlite3.connect(':memory:')
    related.init(db)
    return db


def ids(rows):
    return [r['observation_id'] for r in rows]


def test_exact_copy_recalled_with_reasons():
    db = fresh_db()
    related.index(db, 'a', COPY_A, FACTS, BASE)
    related.index(db, 'b', COPY_A, FACTS, BASE + HOUR)
    got = related.candidates(db, 'b')
    assert ids(got) == ['a']
    assert got[0]['score'] == 1.0
    assert 'exact-copy' in got[0]['reasons']
    assert 'shared-code:600519' in got[0]['reasons']
    assert 'shared-entity:贵州茅台' in got[0]['reasons']
    back = related.candidates(db, 'a')
    assert ids(back) == ['b']
    assert all(r['observation_id'] != 'a' for r in back)


def test_near_duplicate_recalled():
    db = fresh_db()
    related.index(db, 'a', COPY_A, FACTS, BASE)
    related.index(db, 'b', NEAR_A, FACTS, BASE + HOUR)
    got = related.candidates(db, 'b')
    assert ids(got) == ['a']
    assert 'near-duplicate' in got[0]['reasons']
    assert 'exact-copy' not in got[0]['reasons']
    assert 'shared-code:600519' in got[0]['reasons']


def test_same_entity_unrelated_text_not_linked():
    db = fresh_db()
    related.index(db, 'a', COPY_A, FACTS, BASE)
    related.index(db, 'b', OTHER_A, FACTS, BASE + HOUR)
    assert related.candidates(db, 'a') == []
    assert related.candidates(db, 'b') == []


def test_unknown_and_singleton_have_no_candidates():
    db = fresh_db()
    assert related.candidates(db, 'missing') == []
    related.index(db, 'solo', COPY_A, FACTS, BASE)
    assert related.candidates(db, 'solo') == []


def test_repeated_index_is_idempotent():
    db = fresh_db()
    related.index(db, 'a', COPY_A, FACTS, BASE)
    related.index(db, 'b', COPY_A, FACTS, BASE + HOUR)
    before = related.candidates(db, 'b')
    n = db.execute('SELECT COUNT(*) FROM rel_shingle WHERE observation_id=?', ('b',)).fetchone()[0]
    related.index(db, 'b', COPY_A, FACTS, BASE + HOUR)
    assert related.candidates(db, 'b') == before
    assert db.execute('SELECT COUNT(*) FROM rel_shingle WHERE observation_id=?', ('b',)).fetchone()[0] == n


def test_reindex_replaces_entries():
    db = fresh_db()
    related.index(db, 'a', COPY_A, FACTS, BASE)
    related.index(db, 'b', COPY_A, FACTS, BASE + HOUR)
    assert ids(related.candidates(db, 'a')) == ['b']
    related.index(db, 'b', OTHER_A, FACTS, BASE + HOUR)
    assert related.candidates(db, 'a') == []
    assert related.candidates(db, 'b') == []


def test_stale_copy_outside_window_ignored():
    db = fresh_db()
    related.index(db, 'a', COPY_A, FACTS, BASE)
    related.index(db, 'old', COPY_A, FACTS, BASE - 8 * DAY)
    assert related.candidates(db, 'a') == []


def test_window_edge_still_recalled():
    db = fresh_db()
    related.index(db, 'a', COPY_A, FACTS, BASE)
    related.index(db, 'edge', COPY_A, FACTS, BASE + 7 * DAY)
    assert ids(related.candidates(db, 'a')) == ['edge']


def test_limit_bounds_results():
    db = fresh_db()
    related.index(db, 'a', COPY_A, FACTS, BASE)
    for i, oid in enumerate(('b', 'c', 'd')):
        related.index(db, oid, COPY_A, FACTS, BASE + (i + 1) * HOUR)
    got = related.candidates(db, 'a', limit=2)
    assert len(got) == 2
    assert all(r['observation_id'] != 'a' for r in got)


def test_invalid_limit_raises():
    db = fresh_db()
    related.index(db, 'a', COPY_A, FACTS, BASE)
    for bad in (0, -1, 101, 'x'):
        try:
            related.candidates(db, 'a', limit=bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f'limit {bad!r} did not raise')


def test_init_commits_but_index_does_not():
    db = sqlite3.connect(':memory:')
    related.init(db)
    assert not db.in_transaction
    related.index(db, 'a', COPY_A, FACTS, BASE)
    assert db.in_transaction


def test_long_text_storage_bounded():
    db = fresh_db()
    text = ''.join(f'事项{i}决议通过并公告。' for i in range(3000))
    related.index(db, 'long', text, [], BASE)
    n = db.execute('SELECT COUNT(*) FROM rel_shingle WHERE observation_id=?', ('long',)).fetchone()[0]
    assert 0 < n <= related._SAMPLE
    assert related.candidates(db, 'long') == []


def test_many_unrelated_docs_stay_bounded():
    db = fresh_db()
    for i in range(300):
        related.index(db, f'doc-{i}', chr(0x4E00 + i) * 50, [], BASE + i)
    related.index(db, 'query', chr(0x5000) * 50, [], BASE)
    got = related.candidates(db, 'query')
    assert got == []
    related.index(db, 'copies', COPY_A, FACTS, BASE)
    for i in range(30):
        related.index(db, f'copy-{i}', COPY_A, FACTS, BASE + i + 1)
    assert len(related.candidates(db, 'copies')) <= 20
