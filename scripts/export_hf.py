"""导出 HF 可读的数据集：把 data/prepared 的普通分片和完整样本统一成一张表。

schema 不另起定义，直接从 prepare 的 SCHEMA / COMPLETE_SCHEMA 派生；
label 列目前只放占位空串，不做任何分类逻辑。
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

import nmd_runtime.prepare as prepare

ROOT = Path(__file__).parent.parent
SRC = prepare.DST
DST = ROOT / "data" / "hf"

# 占位标签：分类逻辑接入前全部为空串。
LABEL_PLACEHOLDER = ""
HF_SCHEMA = prepare.COMPLETE_SCHEMA.append(pa.field("label", pa.string()))


def to_hf_row(row: dict, complete: bool) -> dict:
    out = {name: row.get(name) for name in prepare.COMPLETE_SCHEMA.names}
    if not complete:
        out["sample_id"] = row.get("content_sha256") or ""
        out["source_observations"] = []
    out["label"] = LABEL_PLACEHOLDER
    return out


def export_files(files: list[Path], dst: Path) -> dict:
    rows = []
    for f in files:
        with pq.ParquetFile(f) as part:
            names = part.schema_arrow.names
            for row in part.read().to_pylist():
                rows.append(to_hf_row(row, complete="sample_id" in names))
    table = pa.Table.from_pylist(rows, schema=HF_SCHEMA) if rows else HF_SCHEMA.empty_table()
    dst.mkdir(parents=True, exist_ok=True)
    out = dst / "train.parquet"
    pq.write_table(table, out, compression="snappy")
    return {"rows": len(rows), "path": str(out)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=str(SRC))
    ap.add_argument("--dst", default=str(DST))
    a = ap.parse_args()
    src = Path(a.src)
    files = sorted(p for p in src.rglob("*.parquet") if p.is_file())
    if not files:
        ap.error(f"{src} 下没有 prepared 分片")
    result = export_files(files, Path(a.dst))
    print(f"导出 {result['rows']} 行 -> {result['path']}")


if __name__ == "__main__":
    main()
