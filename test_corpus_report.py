import pyarrow as pa
import pyarrow.parquet as pq

import corpus_report
from scrape import SCHEMA


def write_row(path, created_at, text, board="cn-test"):
    row = {
        "code": path.stem, "url": f"http://x/{path.stem}", "board": board, "title": "t",
        "floor": 1, "uid": "", "author": "", "created_at": created_at, "text": text,
        "n_img": 0, "source": "html",
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist([row], schema=SCHEMA), path)


def test_scan_counts_dated_undated_and_body_rows(tmp_path):
    write_row(tmp_path / "a.parquet", "2026-01-05 10:00", "正文" * 40)
    write_row(tmp_path / "b.parquet", "", "没有日期的行")
    write_row(tmp_path / "c.parquet", "2025-06-01 10:00", "短")
    result = corpus_report.scan(tmp_path)
    assert result["rows"] == 3
    assert result["dated_rows"] == 2
    assert result["undated_rows"] == 1
    assert result["rows_with_body"] == 1
    assert result["years"] == {"2025": 1, "2026": 1}
    assert result["distinct_boards"] == 1


def test_scan_of_missing_folder_is_empty(tmp_path):
    result = corpus_report.scan(tmp_path / "nope")
    assert result["rows"] == 0
    assert result["years"] == {}


def test_build_report_sums_parts(tmp_path, monkeypatch):
    write_row(tmp_path / "live" / "a.parquet", "2026-02-02 09:00", "正文" * 40)
    write_row(tmp_path / "stage" / "b.parquet", "2024-03-03 09:00", "正文" * 40)
    monkeypatch.setattr(corpus_report, "LIVE", tmp_path / "live")
    monkeypatch.setattr(corpus_report, "STAGING", {"stage": tmp_path / "stage"})
    report = corpus_report.build_report()
    assert report["totals"]["rows"] == 2
    assert report["totals"]["dated_rows"] == 2
    assert report["totals"]["years"] == {"2024": 1, "2026": 1}
    assert report["totals"]["years_covered"] == 2
