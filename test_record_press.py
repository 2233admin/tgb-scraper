from contextlib import closing
from hashlib import sha256
import json
import sqlite3

import pytest

from nmd_runtime.record_press import DATASETS, JIN, rows
from test_finance_history_read import save, row, DAY


def test_market_section_and_receipt(tmp_path):
    save(tmp_path / 'data', 'mainland-press', [row(section='财经'), row('2', section='社会')])
    (key, day, label, data), = rows('markets17', tmp_path, 'mainland-press')
    assert (key, day, label) == ('chinanews:1', DAY, 'mainland-press')
    assert data['origin'].startswith('data/ops/mainland-history/job.sqlite3#batch=')
    assert data['material'] == 'reference'
    save(tmp_path / 'data', 'cnstock-paper', [row()], receipt_lane='other')
    with pytest.raises(ValueError, match='checkpoint mismatch'):
        list(rows('markets17', tmp_path, 'cnstock-paper'))


def test_jin_projection_and_review(tmp_path):
    path = tmp_path / JIN
    path.parent.mkdir(parents=True)
    item = dict(id='42', url='https://xnews.jin10.com/details/42', title='Title', time=DAY, content='restricted body')
    flash = dict(url='https://flash.jin10.com/detail/42', content='flash text', time=DAY)
    digests = []
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('CREATE TABLE receipts(id INTEGER PRIMARY KEY,tool,args,payload,sha256,observed_at)')
        for rid, tool, args, data in [(1,'list_news',{},dict(items=[dict(id='42')])),
                                      (2,'get_news',dict(id='42'),item), (3,'list_flash',{},dict(items=[flash]))]:
            payload = json.dumps(dict(data=data))
            digest = sha256(payload.encode()).hexdigest()
            digests.append(digest)
            db.execute('INSERT INTO receipts VALUES(?,?,?,?,?,?)',(rid,tool,json.dumps(args),payload,digest,DAY))
    review = json.dumps(dict(list_receipt=1,list_sha256=digests[0],items=[dict(id='42',detail_receipt=2,
        sha256=digests[1],form='distinct_detail_text',characters=15)])).encode()
    (path.parent / f'news-detail-review-{sha256(review).hexdigest()}.json').write_bytes(review)
    record, = rows('jin10-detail',tmp_path,'2')
    assert record[3]['title'] == 'Title' and 'restricted body' not in json.dumps(record)
    assert not list(rows('jin10-detail',tmp_path,'3'))
    flash_row, = rows('jin10-flash',tmp_path,'3')
    assert flash_row[3]['text'] == 'flash text'


def test_sec_text_is_manifest_bound(tmp_path):
    key = '0001108524-26-000258'
    base = tmp_path / 'data/ops/sec-filings' / key
    base.mkdir(parents=True)
    text = base / '01.txt'
    text.write_bytes(b'filing')
    doc = dict(text_file=text.name,status='captured',text_sha256=sha256(b'filing').hexdigest())
    manifest = base / 'manifest.json'
    def save_manifest():
        manifest.write_text(json.dumps(dict(accession=key,filing_date=DAY,documents=[doc])))
    save_manifest()
    record, = rows('sec-filings',tmp_path,key)
    assert record[:3] == (key, DAY, 'sec-filings')
    assert record[3]['documents'][0]['text'] == 'filing'
    text.write_bytes(b'changed')
    with pytest.raises(ValueError,match='digest mismatch'):
        list(rows('sec-filings',tmp_path))
    doc['text_file'] = '../outside.txt'
    save_manifest()
    with pytest.raises(ValueError,match='filename'):
        list(rows('sec-filings',tmp_path))


def test_absent_inputs_create_nothing(tmp_path):
    for dataset in DATASETS:
        with pytest.raises(FileNotFoundError):
            list(rows(dataset,tmp_path))
    assert not list(tmp_path.iterdir())
