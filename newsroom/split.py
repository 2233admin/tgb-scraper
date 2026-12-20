from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq


def summarize(t):
    """行数与 (board, source) 计数；列内 None 记 `-`，与旧统计口径一致。"""
    c = t.to_pydict()
    src = c.get("source") or ["-"] * t.num_rows
    boards = Counter()
    for b, s in zip(c["board"], src):
        boards[(b, "-" if s is None else s)] += 1
    return t.num_rows, boards


def main() -> None:
    import sys

    root = Path(__file__).parent.parent
    base = sys.argv[1] if len(sys.argv) > 1 else "parquet"
    files = sorted((root / "data" / base).rglob("*.parquet"))
    boards = Counter()
    rows = 0
    for f in files:
        n, b = summarize(pq.ParquetFile(f).read())
        rows += n
        boards += b

    print(f"总行 {rows}  文件 {len(files)}")
    for (b, s), n in boards.most_common():
        print(f"  {b:26s} {s:8s} {n}")


if __name__ == "__main__":
    main()
