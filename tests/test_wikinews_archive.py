import hashlib
import json

import pytest

import history.wikinews_archive as archive


RELATIVE = 'history-pilot-20261127/wikinews-dated-articles.jsonl'
RECORD = dict(publisher='中文维基新闻', page_id=35, revision_id=200594, title='自拟标题',
              text='第一段。\n第二段提到搜寻词。', published_on='2006-03-14',
              url='https://zh.wikinews.org/wiki/Special:PermanentLink/200594',
              attribution='维基新闻及各条目贡献者', text_license='CC BY 4.0',
              license_policy_url='https://zh.wikinews.org/wiki/Wikinews:版权信息')


def json_line(row):
    return (json.dumps(row, ensure_ascii=False) + '\n').encode('utf-8')


def pin_fixture(root, monkeypatch, payload):
    path = root / RELATIVE
    path.parent.mkdir()
    path.write_bytes(payload)
    monkeypatch.setattr(archive, 'ARCHIVE_SHA256', hashlib.sha256(payload).hexdigest())
    return path


def test_verified_archive_preserves_normalized_text_and_revision(tmp_path, monkeypatch):
    payload = json_line(RECORD) + json_line(dict(RECORD, revision_id=200595,
        url='https://zh.wikinews.org/wiki/Special:PermanentLink/200595', text='后来修订的内容。'))
    path = pin_fixture(tmp_path, monkeypatch, payload)
    first, second = archive.iter_wikinews(tmp_path)
    assert first == ('archive:zh-wikinews', f'{RELATIVE}:1', dict(
        title=RECORD['title'], text=RECORD['text'], code='35', url=RECORD['url'],
        published_at='2006-03-14', published_at_precision='day', material='archive_text',
        revision='200594', use_status='CC BY 4.0', rights_url=RECORD['license_policy_url'],
        attribution=RECORD['attribution'], evidence_basis='fixed_revision_archive'))
    assert second[1] == f'{RELATIVE}:2'
    assert second[2]['revision'] == '200595'
    assert second[2]['text'] == '后来修订的内容。'

    # A late edit to a still-valid JSON record must reject even the untouched first line.
    path.write_bytes(payload.replace('后来'.encode(), '此前'.encode()))
    with pytest.raises(ValueError, match='SHA-256 digest mismatch'):
        next(archive.iter_wikinews(tmp_path))


def test_only_fixed_archive_is_considered(tmp_path):
    (tmp_path / 'wikinews-dated-articles.jsonl').write_bytes(json_line(RECORD))
    assert list(archive.iter_wikinews(tmp_path)) == []
    path = tmp_path / RELATIVE
    path.parent.mkdir()
    path.write_bytes(json_line(RECORD))
    with pytest.raises(ValueError, match='SHA-256 digest mismatch'):
        next(archive.iter_wikinews(tmp_path))


@pytest.mark.parametrize('payload', [
    b'not json\n', json_line([]), json_line(dict(RECORD, text=' \t')),
    json_line(dict(RECORD, revision_id=200595)), json_line(dict(RECORD, attribution='')),
    json_line(dict(RECORD, attribution='other publisher')),
    json_line(dict(RECORD, text_license='CC BY 3.0')), json_line(dict(RECORD, page_id=True)),
    json_line(dict(RECORD, published_on='2006-02-30')),
])
def test_matching_digest_does_not_admit_malformed_records(tmp_path, monkeypatch, payload):
    pin_fixture(tmp_path, monkeypatch, payload)
    with pytest.raises(ValueError, match=r'wikinews-dated-articles\.jsonl:1:'):
        next(archive.iter_wikinews(tmp_path))


def test_reader_rejects_oversized_archive_even_with_matching_digest(tmp_path, monkeypatch):
    payload = json_line(RECORD)
    pin_fixture(tmp_path, monkeypatch, payload)
    monkeypatch.setattr(archive, 'MAX_ARCHIVE_BYTES', len(payload) - 1)
    with pytest.raises(ValueError, match='archive exceeds'):
        next(archive.iter_wikinews(tmp_path))
