import hashlib
import json
import sqlite3
from contextlib import closing

import pytest

from nmd_runtime.acquisition_cache import capture
from history.local_news_search import read_version, search


def test_readable_release_requires_the_same_version_and_body_match(tmp_path):
    folder = tmp_path/'news-roll'; folder.mkdir()
    path = folder/'hk-isd-reference.sqlite'
    code = 'P2026112700170'
    url = f'https://www.info.gov.hk/gia/general/202611/27/{code}.htm'
    texts = ('一段。\n尾句保留。', '更正。\n尾句保留。')
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('create table articles(article_id, published_at,url,title,text,observed_at,revision_hash,attribution,rights_url)')
        for text in texts:
            payload = ['2026-11-27T09:30:00+08:00',url,'标题独有',text]
            revision = hashlib.sha256(json.dumps(payload,ensure_ascii=False).encode()).hexdigest()
            db.execute('insert into articles values(?,?,?,?,?,?,?,?,?)', (code,*payload,'2026-11-27T02:00:00Z',revision,
                '香港特別行政區政府新聞處','https://www.isd.gov.hk/chi/notices.htm'))
    assert search(tmp_path,'标题独有',body='full_text')['count'] == 0
    hits = search(tmp_path,'尾句保留',body='full_text')['hits']
    assert len(hits) == 2 and {h['matched_field'] for h in hits} == {'text'}
    def reopen(hit):
        obs, = hit['observations']
        return read_version(tmp_path,obs['locator'],obs['material_version'])['text']
    assert {reopen(h) for h in hits} == set(texts)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('update articles set text=?', ('替换的正文',))
    with pytest.raises(ValueError,match='version mismatch'):
        reopen(hits[0])
    assert search(tmp_path,'替换的正文',body='full_text')['count'] == 0
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('delete from articles')
    with pytest.raises(ValueError,match='not found'):
        reopen(hits[0])


def test_source_with_unestablished_use_cannot_supply_local_full_text(tmp_path):
    capture(tmp_path/'acquisition-cache.sqlite3','news:jin10-flash',[
        {'title':'短讯','text':'短讯','body_complete':True,'_origin_key':'id:7'}], stage='history_rows')
    hit, = search(tmp_path,'短讯')['hits']
    assert (hit['material'],hit['read_status']) == ('full_text','use_not_established')
    obs, = hit['observations']
    with pytest.raises(ValueError,match='use_not_established'):
        read_version(tmp_path, obs['locator'],obs['material_version'])
    assert search(tmp_path,'短讯',body='full_text')['count'] == 0
