import pyarrow as pa
import pyarrow.parquet as pq

import backfill.corpus_report as corpus_report
from nmd_runtime.scrape import SCHEMA


def write_row(path, created_at, text, board="cn-test", **fields):
    row = {
        "code": path.stem, "url": f"http://x/{path.stem}", "board": board, "title": "t",
        "floor": 1, "uid": "", "author": "", "created_at": created_at, "text": text,
        "n_img": 0, "source": "html", **fields,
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


def test_report_merges_only_full_source_observations_across_parts(tmp_path, monkeypatch, capsys):
    live, stage = tmp_path / "live", tmp_path / "stage"
    stamp, body = "2026-12-01 09:30:00", "Initial exchange announcement"
    write_row(live / "a.parquet", stamp, body)
    write_row(live / "copy" / "a.parquet", stamp, body)
    write_row(stage / "a.parquet", stamp, body)
    write_row(stage / "revision" / "a.parquet", stamp, "Corrected exchange announcement")
    write_row(stage / "other" / "a.parquet", stamp, body, board="other-provider")
    write_row(stage / "clock" / "a.parquet", "2026-12-01 09:30:01", body)
    for name in ("missing_one", "missing_two"):
        write_row(stage / name / "a.parquet", "", body)
    monkeypatch.setattr(corpus_report, "ROOT", tmp_path)
    monkeypatch.setattr(corpus_report, "LIVE", live)
    monkeypatch.setattr(corpus_report, "STAGING", {"stage": stage})
    report = corpus_report.build_report()
    assert [(p["rows"], p["source_observations"]) for p in report["parts"].values()] == [(2, 1), (6, 6)]
    assert (report["totals"]["rows"], report["totals"]["source_observations"]) == (8, 6)
    corpus_report.main()
    printed = capsys.readouterr().out
    assert '"source_observations": 6' in printed
    assert "live: rows=2 source_observations=1" in printed


def test_report_does_not_match_unknown_bodies_or_untrusted_clocks(tmp_path):
    stamp = "2026-12-01 09:30:00"
    for replica in ("one", "two"):
        write_row(tmp_path / replica / "a.parquet", stamp, "")
        write_row(tmp_path / replica / "b.parquet", stamp, None)
        write_row(tmp_path / replica / "c.parquet", "2026-77-01", "Invalid source date")
        write_row(tmp_path / replica / "d.parquet", stamp, "Possible synthetic date", source="opencli")
        write_row(tmp_path / replica / "e.parquet", stamp, "Unknown title", title="")
        write_row(tmp_path / replica / "f.parquet", stamp, "Unknown link", url=None)
    counted = corpus_report.scan(tmp_path)
    assert (counted["rows"], counted["source_observations"]) == (12, 11)
