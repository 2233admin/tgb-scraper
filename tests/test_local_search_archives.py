import json
import sqlite3
from contextlib import closing

import pytest

from nmd_runtime.acquisition_cache import capture
from history.local_search_archives import iter_archives


def test_replayed_batches_keep_occurrences_ids_clocks_and_material(tmp_path):
    path = tmp_path / 'acquisition-cache.sqlite3'
    raw = dict(title='headline', text='note', code='local digest', _origin_key='id:009',
               _observed_at='2026-11-01T02:00:00Z', created_at='legacy clock')
    batch = capture(path, 'news:cn-wallstreetcn-live', [raw, dict(raw, body_complete=True),
                    dict(raw, _origin_key=None, text='headline')], stage='parsed_rows')
    capture(path, 'hot:eastmoney-kuaixun', [dict(title='flash', summary='excerpt', code='012', time='12:01')],
            stage='opencli_records', scope='feed')
    capture(path, 'tdx:jhzx', [dict(newdate=20261201, t004=2)], stage='jhzx_dates')
    capture(path, 'tdx:jhzx', [dict(rec_id=99, title='index')], stage='jhzx_list', scope='2026-12-01:2')
    capture(path, 'news:x', [], stage='parsed_rows')
    capture(path, 'news:x', None, stage='parsed_rows', error='timeout')
    before = path.read_bytes()

    records = list(iter_archives(tmp_path))
    assert path.read_bytes() == before
    assert [s for s, _, _ in records] == ['news:cn-wallstreetcn-live'] * 3 + ['hot:eastmoney-kuaixun', 'tdx:jhzx']
    assert len({loc for _, loc, _ in records}) == 5
    first, second, third, hot, tdx = [r for _, _, r in records]
    assert [(r['batch_id'], r['ordinal']) for r in (first, second, third)] == [(batch, n) for n in range(3)]
    assert (first['code'], first['raw'], first['observed_at']) == ('009', raw, raw['_observed_at'])
    assert first['first_seen_at'] is first['published_at'] is None
    assert (first['material'], second['material'], third['material']) == ('excerpt', 'full_text', 'title')
    assert not third['code']
    assert (hot['code'], hot['text'], hot['source_date_raw'], hot['published_at']) == ('012', 'excerpt', '12:01', None)
    assert hot['observed_at'] == hot['captured_at']
    assert (tdx['code'], tdx['edition_date'], tdx['edition_key'], tdx['published_at']) == ('99', '2026-12-01', '2', None)


def test_corrupt_object_fails_replay(tmp_path):
    path = tmp_path / 'acquisition-cache.sqlite3'
    batch = capture(path, 'news:x', [dict(title='a')], stage='parsed_rows')
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE objects SET payload=x'00'")
    with pytest.raises(ValueError, match=batch):
        list(iter_archives(tmp_path))


def test_jsonl_locators_distinguish_recovered_and_index_copies(tmp_path):
    old = tmp_path / 'recovered-20261206'
    run = tmp_path / 'news-roll/tdx-jhzx/run'
    old.mkdir()
    run.mkdir(parents=True)
    verified = '2026-12-06T01:20:00Z'
    entry = dict(source_id='tdx-jhzx', upstream_id='42', title='headline', edition_date='2026-12-01',
                 edition_key='3', verified_at_utc=verified)
    for path in [old / 'tdx-jhzx.jsonl', run / 'index.jsonl']:
        path.write_text(json.dumps(entry) + '\n', encoding='utf-8')
    live = dict(source_id='cn-wallstreetcn-live', upstream_id='009', title='news', excerpt=None,
                display_time=1796454718, published_at='2026-12-05T07:11:58.000Z', observed_at_utc=verified)
    (old / 'cn-wallstreetcn-live.jsonl').write_text('\n' + json.dumps(live) + '\n' +
        json.dumps(dict(live, excerpt='quoted passage')), encoding='utf-8-sig')
    tdx1, tdx2, wsc1, wsc2 = iter_archives(tmp_path)
    assert tdx1[0] == tdx2[0] == 'tdx:jhzx' and tdx1[1] != tdx2[1]
    assert (tdx1[2]['code'], tdx1[2]['observed_at'], tdx1[2]['published_at']) == ('42', verified, None)
    source, loc, row = wsc1
    assert (source, loc, row['code']) == ('news:cn-wallstreetcn-live', 'recovered-20261206/cn-wallstreetcn-live.jsonl:2', '009')
    assert (row['published_at'], row['published_at_precision'], row['observed_at'], row['first_seen_at']) == (
        live['published_at'], 'second', verified, None)
    assert (row['material'], wsc2[2]['material']) == ('title', 'excerpt')


def test_reference_metadata_and_revision_identity(tmp_path):
    folder = tmp_path / 'news-roll'
    folder.mkdir()
    with closing(sqlite3.connect(folder / 'cn-news-reference.sqlite')) as db, db:
        db.executescript('''CREATE TABLE articles(source, url, published_at, precision, attribution, title,
            rights_url, verified_at, use_status);
            INSERT INTO articles VALUES('xinhua', 'url', '2026-11-01', 'day', 'agency', 'title',
                'rights', 'verified', 'reference_only');
            CREATE TABLE article_sightings(source, url, first_seen_at);
            INSERT INTO article_sightings VALUES('xinhua', 'url', 'seen');''')
    with closing(sqlite3.connect(folder / 'hk-isd-reference.sqlite')) as db, db:
        db.executescript('''CREATE TABLE articles(article_id, published_at, url, title, text, observed_at,
            revision_hash, attribution, rights_url);
            INSERT INTO articles VALUES('P1','published','url','title','release','observed','v1','HK','rights');
            INSERT INTO articles VALUES('P1','published','url','title','revised','later','v2','HK','rights');''')
    cn, hk1, hk2 = iter_archives(tmp_path)
    source, _, r = cn
    assert (source, r['text'], r['material'], r['attribution']) == ('ref:xinhua', '', 'reference', 'agency')
    assert (r['published_at'], r['published_at_precision'], r['first_seen_at'], r['observed_at']) == (
        '2026-11-01', 'day', 'seen', 'verified')
    assert hk1[0] == hk2[0] == 'ref:hk-isd' and hk1[1] != hk2[1]
    assert hk1[2]['code'] == hk2[2]['code'] == 'P1'
    assert (hk2[2]['text'], hk2[2]['material'], hk2[2]['use_status'], hk2[2]['rights_url']) == (
        'revised', 'full_text', 'reference_only', 'rights')


def test_missing_archives_are_not_created(tmp_path):
    data = tmp_path / 'absent'
    assert list(iter_archives(data)) == []
    assert not data.exists()
