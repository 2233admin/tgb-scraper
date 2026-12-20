import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import scripts.export_hf as export_hf
import nmd_runtime.prepare as prepare


def good_row(**overrides):
    text = "Release details body text"
    row = {
        "code": "article", "floor": 1, "board": "feed-a", "source": "rss",
        "title": "News title", "created_at": "2026-11-25 10:01:02",
        "text": text, "n_chars": len(text), "assets": "",
        "n_img": 0, "url": "https://example.invalid/a",
        "content_sha256": "a" * 64,
        **overrides,
    }
    return row


def good_complete_row(**overrides):
    row = good_row()
    row.update(
        sample_id=row["content_sha256"],
        source_observations=[{
            "board": row["board"], "source": row["source"], "url": row["url"],
            "created_at": row["created_at"], "observation_key": "news:" + "b" * 64,
        }],
    )
    row.update(overrides)
    return row


def test_validate_rows_rejects_bad_exit_rows(tmp_path):
    ok = good_row()
    prepare.validate_rows([ok], prepare.SCHEMA, tmp_path / "part-x.parquet")
    bad_variants = [
        {**ok, "text": "   "},
        {**ok, "n_chars": ok["n_chars"] + 1},
        {**ok, "content_sha256": "not-hex"},
        {**ok, "code": ""},
    ]
    for bad in bad_variants:
        with pytest.raises(ValueError):
            prepare.validate_rows([bad], prepare.SCHEMA, tmp_path / "part-x.parquet")
    with pytest.raises(ValueError):
        prepare.validate_rows([good_complete_row(sample_id="")],
                              prepare.COMPLETE_SCHEMA, tmp_path / "part-complete-x.parquet")


def test_publish_validates_before_writing(tmp_path):
    bad = good_row(text="   ")
    with pytest.raises(ValueError):
        prepare.publish(tmp_path / "part-x.parquet", [bad])
    assert not (tmp_path / "part-x.parquet").exists()


def test_export_unifies_parts_with_placeholder_label(tmp_path):
    src, dst = tmp_path / "prepared", tmp_path / "hf"
    normal = src / "2026-11" / "part-1.parquet"
    normal.parent.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist([good_row()], schema=prepare.SCHEMA), normal)
    complete = src / "2026-11" / "part-complete-1.parquet"
    pq.write_table(
        pa.Table.from_pylist([good_complete_row()], schema=prepare.COMPLETE_SCHEMA), complete)
    result = export_hf.export_files(sorted(src.rglob("*.parquet")), dst)
    assert result["rows"] == 2
    table = pq.read_table(result["path"])
    assert table.schema.names == export_hf.HF_SCHEMA.names
    rows = table.to_pylist()
    assert [r["label"] for r in rows] == ["", ""]
    assert {r["sample_id"] for r in rows} == {"a" * 64}
    complete_row = next(r for r in rows if r["source_observations"])
    assert complete_row["source_observations"][0]["observation_key"] == "news:" + "b" * 64


def test_export_result_loads_via_load_dataset(tmp_path):
    datasets = pytest.importorskip("datasets")
    src, dst = tmp_path / "prepared", tmp_path / "hf"
    src.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist([good_row()], schema=prepare.SCHEMA),
                   src / "part-1.parquet")
    result = export_hf.export_files(sorted(src.rglob("*.parquet")), dst)
    ds = datasets.load_dataset("parquet", data_files=result["path"], split="train")
    assert ds.num_rows == 1
    assert ds[0]["label"] == ""
