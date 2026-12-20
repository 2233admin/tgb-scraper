import pytest
import pyarrow as pa
import pyarrow.parquet as pq

from scripts.weather_index import build, read_rows


def test_forecast_news_keeps_publication_clock_not_issue_or_valid_time(tmp_path):
    path = tmp_path / "parquet/board=news/sample.parquet"
    path.parent.mkdir(parents=True)
    pq.write_table(
        pa.Table.from_pylist(
            [
                dict(
                    board="例",
                    url="https://example.invalid/1",
                    title="北京将有暴雨",
                    published_at="2024-01-02T12:00:00+08:00",
                ),
                dict(
                    board="例",
                    title="气象预警",
                    first_seen_at="2024-01-01T00:00:00Z",
                    created_at="2024-01-01",
                ),
                dict(board="例", title="无关事项"),
            ]
        ),
        path,
    )
    index, result = build(tmp_path)
    assert result["day_basis"] == {"published_at": 1, "undated": 1}
    a, b = list(read_rows(index))
    assert a["day"] == "2024-01-02" and a["topics"] == ["降雨洪涝"]
    assert b["day"] is None and b["observed_at"] is None
    assert build(tmp_path)[0] == index
    (index.parent / result["file"]).write_bytes(b"")
    with pytest.raises(ValueError, match="data mismatch"):
        list(read_rows(index))
