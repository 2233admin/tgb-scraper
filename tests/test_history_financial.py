from datetime import date
from hashlib import sha256
from pathlib import Path

import httpx
import pymupdf

import history.financial as financial


def test_disclosure_retains_only_supplied_exact_day_attachment(tmp_path, monkeypatch):
    monkeypatch.setattr(financial, 'OPS', tmp_path)
    day = date(2019, 2, 28)
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), '300001 Original announcement')
        pdf = doc.tobytes()
    downloads = []
    def handle(request):
        if request.method == 'POST':
            return httpx.Response(200, json={'announcements': [
                {'announcementId': '123', 'secCode': '300001', 'announcementTitle': 'Original announcement',
                 'announcementTime': 1551283200000, 'adjunctUrl': 'finalpage/2019-02-28/123.PDF'},
                {'announcementId': '124', 'announcementTitle': 'Wrong day',
                 'announcementTime': 1551196800000, 'adjunctUrl': 'finalpage/2019-02-27/124.PDF'}]})
        downloads.append(str(request.url))
        return httpx.Response(200, content=pdf)
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        row, = financial.disclose(client, day)
        again, = financial.disclose(client, day)
    assert row['date'] == '2019-02-28' and row['title'] == 'Original announcement'
    assert row['material'] == 'original_pdf'
    assert Path(row['path']).read_bytes() == pdf
    assert row['sha256'] == again['sha256'] == sha256(pdf).hexdigest()
    assert downloads == [row['url']]
    assert row['sample_scope']


def test_research_only_counts_originals_and_preserves_native_class(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(financial, 'OPS', tmp_path)
    folder = tmp_path / 'research-originals-20191125'
    folder.mkdir()
    with pymupdf.open() as doc:
        doc.new_page()
        data = doc.tobytes()
    (folder / 'daily.pdf').write_bytes(data)
    record = dict(issue_date='2019-11-25', category='策略', native_section='市前速遞',
                  id='chief-10367', title='Market call', original_url='https://www.chiefgroup.com.hk/financial/GetRecordFile?fileNo=875',
                  sha256=sha256(data).hexdigest(), path='daily.pdf')
    receipt = dict(documents=[record], rights_skips=[dict(record, id='restricted')])
    (folder / 'receipt.json').write_text(json.dumps(receipt), encoding='utf8')
    row, = financial.research(None, '2019-11-25')
    assert row['category'] == row['document_type'] == 'daily_market_view'
    assert row['native_section'] == '市前速遞' and row['filename'] == 'daily.pdf'
    assert row['sha256'] == record['sha256'] and row['key'] == record['id']
    assert financial.research(None, '2019-11-26') == []


def test_research_directory_is_not_a_report(tmp_path, monkeypatch):
    monkeypatch.setattr(financial, 'OPS', tmp_path)
    def handle(request):
        assert request.url.host == 'reportapi.eastmoney.com'
        return httpx.Response(200, json={'hits': 8, 'data': [{'title': 'Research', 'infoCode': 'AP123', 'publishDate': '2019-02-28 00:00:00.000'}]})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        rows = financial.research(client, '2019-02-28')
    assert {r['category'] for r in rows} == {'stock', 'industry', 'strategy'}
    assert all(r['material'] == 'directory_only' and 'path' not in r for r in rows)
    assert all(r['reported_hits'] == 8 and r['key'].endswith('AP123') for r in rows)


def test_partial_category_failure_is_not_a_clean_sample(tmp_path, monkeypatch):
    import pytest
    monkeypatch.setattr(financial, 'OPS', tmp_path)
    def handle(request):
        day = '2019-02-28' if request.url.params['qType'] == '1' else '2019-02-27'
        return httpx.Response(200, json={'hits': 1, 'data': [{'title': 'Research', 'publishDate': day}]})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client, pytest.raises(ValueError, match='strategy'):
        financial.research(client, '2019-02-28')
