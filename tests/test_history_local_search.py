from contextlib import closing
from datetime import date
import sqlite3

import pytest

from nmd_runtime.acquisition_cache import capture
from history.job import setup, STAGE
from history.local_news_search import read_version, search
from history.local_search_archives import iter_archives


DAY = '2019-02-28'
MAIN = 'ops/mainland-history/job.sqlite3'
SUPPLEMENT = 'ops/history-supplement/job.sqlite3'
CHARTS = 'ops/history-charts/job.sqlite3'


def job(data, relative, *lanes):
    path = data / relative
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as db:
        setup(db, (date.fromisoformat(DAY),) * 3, lanes)
    return path


def entry(key, material='index_reference', **fields):
    return dict(key=key, title=key, url='https://example.org/' + key, date=DAY, material=material) | fields


def checkpoint(path, lane, rows):
    batch = capture(path, 'job:' + lane, rows, stage=STAGE, scope=DAY)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE units SET state='captured', n=?, batch=? WHERE source=?", (len(rows), batch, lane))
    return batch


def test_checked_gazette_reopens_but_wire_only_matches_its_retained_excerpt(tmp_path):
    main = job(tmp_path, MAIN, 'state-documents')
    supplement = job(tmp_path, SUPPLEMENT, 'wire')
    text = '公报正文中独有的条款。'
    url = 'https://www.gov.cn/gongbao/content/2019/content_5368517.htm'
    basis = '国务院公报 administrative instrument; verified manuscript ID and publication date'
    batch = checkpoint(main, 'state-documents', [entry('index-only', 'title'), entry('5368517', 'full_text',
        item_key='5368517', title='通知', text=text, url=url, rights_url=url, body_complete=True,
        use_status='reference_only', evidence_basis=basis)])
    stamp = '2019-02-28T08:09:17+08:00'
    wire_batch = checkpoint(supplement, 'wire', [entry('wire-7', 'bulletin', title='早间快讯',
        text='快讯提到期货走势。', body_complete=False, published_at=stamp, published_at_precision='second',
        timestamp_provenance='wire:display_time', attribution='快讯署名', use_status='reference_only')])
    before = [p.read_bytes() for p in (main, supplement)]

    hit, = search(tmp_path, '独有的条款', body='full_text')['hits']
    obs, = hit['observations']
    assert obs['locator'] == f'{MAIN}#batch={batch}&ordinal=1'
    assert (hit['source'], hit['material'], hit['use_status'], hit['evidence_basis'], hit['rights_url']) == (
        'job:state-documents', 'full_text', 'reference_only', basis, url)
    assert (hit['published_at'], hit['edition_date'], hit['attribution']) == (None, DAY, None)
    assert read_version(tmp_path, obs['locator'], obs['material_version'])['text'] == text
    wire, = search(tmp_path, '期货走势')['hits']
    obs, = wire['observations']
    assert obs['locator'] == f'{SUPPLEMENT}#batch={wire_batch}&ordinal=0'
    assert obs['observed_at'] and obs['first_seen_at'] is None
    assert (wire['source'], wire['published_at'], wire['published_at_precision'], wire['timestamp_provenance']) == (
        'job:wire', stamp, 'second', 'wire:display_time')
    assert (wire['matched_field'], wire['material'], wire['snippet'], wire['attribution'], wire['rights_url']) == (
        'text', 'excerpt', '快讯提到期货走势。', '快讯署名', None)
    assert search(tmp_path, '期货走势', body='full_text')['count'] == 0
    with pytest.raises(ValueError, match='no_retained_body'):
        read_version(tmp_path, obs['locator'], obs['material_version'])
    assert [p.read_bytes() for p in (main, supplement)] == before


def test_local_pdf_pointer_is_searchable_without_promoting_the_file(tmp_path):
    path = job(tmp_path, MAIN, 'broker-research')
    checkpoint(path, 'broker-research', [entry('目录中的研报', 'original_pdf',
        path='originals/retained.pdf', publisher='研究机构', item_key='report-7')])
    hit, = search(tmp_path, '目录中的研报')['hits']
    assert hit['observations'][0]['item'] == 'report-7'
    assert (hit['material'], hit['attribution'], hit['read_status']) == ('reference', '研究机构', 'no_retained_body')
    assert hit['use_status'] is hit['rights_url'] is None


def test_ranking_day_is_not_a_publication_or_reuse_claim(tmp_path):
    path = job(tmp_path, CHARTS, 'chart')
    observed = DAY + 'T23:40+08:00'
    checkpoint(path, 'chart', [entry('榜单条目', 'archived_hot_search_observation', rank=1,
        platform='bilibili-hot-search', observed_at=observed, attribution='sansan0/TrendRadar')])
    hit, = search(tmp_path, '榜单条目', order='published')['hits']
    assert hit['material'] == 'reference' and hit['edition_date'] == DAY
    assert hit['published_at'] is hit['published_at_precision'] is None
    assert hit['observations'][0]['observed_at'] == observed and hit['attribution'] == 'sansan0/TrendRadar'
    assert hit['use_status'] is hit['rights_url'] is hit['evidence_basis'] is None


@pytest.mark.parametrize('complete', [False, None, 'true'])
def test_cc_terms_and_full_label_do_not_prove_a_complete_version(tmp_path, complete):
    path = job(tmp_path, SUPPLEMENT, 'news-body')
    terms = 'https://creativecommons.org/licenses/by/3.0/'
    checkpoint(path, 'news-body', [entry('部分新闻', 'full_text', text='保留段落而非整页', body_complete=complete,
        rights_url=terms, use_status='CC BY 3.0', attribution='作者和译者', evidence_basis='selected paragraphs')])
    hit, = search(tmp_path, '保留段落')['hits']
    assert (hit['material'], hit['snippet'], hit['use_status'], hit['rights_url'], hit['attribution']) == (
        'excerpt', '保留段落而非整页', 'CC BY 3.0', terms, '作者和译者')
    assert hit['read_status'] == 'no_retained_body'
    assert not search(tmp_path, '保留段落', body='archive_text')['hits']


@pytest.mark.parametrize('fault', ['source', 'scope', 'stage', 'n', 'outcome', 'row_day', 'payload'])
def test_mismatched_or_corrupt_unit_rejected_before_first_row(tmp_path, fault):
    path = job(tmp_path, MAIN, 'wire')
    rows = [entry('a'), entry('b', date='2019-02-27' if fault == 'row_day' else DAY)]
    checkpoint(path, 'wire', rows)
    with closing(sqlite3.connect(path)) as db, db:
        if fault in ('source', 'scope', 'stage', 'outcome'):
            db.execute(f'UPDATE batches SET {fault}=?', ('other',))
        elif fault == 'n':
            db.execute('UPDATE units SET n=1')
        elif fault == 'payload':
            db.execute("UPDATE objects SET payload=x'00'")
    with pytest.raises(ValueError):
        next(iter_archives(tmp_path))


def test_only_captured_checkpoints_are_searchable(tmp_path):
    states = ('pending', 'active', 'error', 'empty_unknown')
    path = job(tmp_path, MAIN, 'wire', *states)
    good = entry('visible')
    checkpoint(path, 'wire', [good])
    orphan = capture(path, 'job:wire', [entry('orphan')], stage=STAGE, scope=DAY)
    for state in states:
        checkpoint(path, state, [entry(state)])
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('UPDATE units SET state=? WHERE source=?', (state, state))
    assert [r['title'] for _, _, r in iter_archives(tmp_path)] == ['visible']
    with pytest.raises(ValueError, match='locator not found'):
        read_version(tmp_path, f'{MAIN}#batch={orphan}&ordinal=0', 'unknown')


@pytest.mark.parametrize('wal', [False, True], ids=['rollback', 'wal'])
def test_paused_reader_neither_pins_a_transaction_nor_misses_wal_commits(tmp_path, wal):
    path = job(tmp_path, MAIN, 'one', 'two')
    with closing(sqlite3.connect(path, timeout=0)) as writer:
        if wal:
            assert writer.execute('PRAGMA journal_mode=WAL').fetchone()[0] == 'wal'
        checkpoint(path, 'one', [entry('a')])
        checkpoint(path, 'two', [entry('b')])
        with closing(iter_archives(tmp_path)) as records:
            assert next(records)[2]['title'] == 'a'
            with writer:
                writer.execute("UPDATE units SET reason='still writable' WHERE source='two'")
            if wal:
                assert writer.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0] == 0
            assert [row['title'] for _, _, row in records] == ['b']


def test_licensed_monthly_body_reopens_without_inventing_a_day(tmp_path, monkeypatch):
    from hashlib import sha256
    import history.qiuwen as q
    from history.qiuwen_job import REL
    path = job(tmp_path, REL, 'qiuwen-domestic'); month = '2019-02'; text = '本刊讯　这一段只有刊期。'
    story = q.EDITIONS[month][0]._replace(digest=sha256(text.encode()).hexdigest())
    monkeypatch.setitem(q.EDITIONS,month,(story,))
    row = dict(q._edition_metadata(month,story), text=text)
    stage = 'reviewed_issue_month_v1'; source = 'periodical:qiuwen'
    batch = capture(path,source,[row],stage=stage,scope=month)
    hit, = search(tmp_path,'这一段只有刊期',body='full_text')['hits']
    assert (hit['edition_month'],hit['published_at'],hit['edition_date']) == (month,None,None)
    obs, = hit['observations']; assert obs['locator'] == f'{REL}#batch={batch}&ordinal=0'
    assert read_version(tmp_path,obs['locator'],obs['material_version'])['text'] == text
    capture(path,source,[dict(row,text='篡改')],stage=stage,scope=month)
    with pytest.raises(ValueError,match='unreviewed'):
        search(tmp_path,'篡改',body='full_text')
