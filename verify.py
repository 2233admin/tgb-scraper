import sys
from pathlib import Path

import pyarrow.parquet as pq

root = Path(__file__).parent
files = sorted((root / "data" / "parquet").rglob("*.parquet"))
if not files:
    raise SystemExit("没有 parquet 文件")

rows = size = empty = notime = imgs = 0
codes = set()
last = None
for f in files:
    t = pq.ParquetFile(f).read()
    c = t.to_pydict()
    rows += t.num_rows
    size += f.stat().st_size
    codes |= set(c["code"])
    empty += sum(1 for x in c["text"] if not x)
    notime += sum(1 for x in c["created_at"] if not x)
    imgs += sum(1 for x in c["n_img"] if x)
    last = (f, t, c)
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        assert all(c["code"]), f"{f}: 有空 code"
        assert all(isinstance(x, int) for x in c["floor"]), f"{f}: floor 类型错"
        src = c.get("source") or ["html"] * len(c["code"])
        html = [i for i, s in enumerate(src) if s == "html"]
        assert all(c["author"][i] for i in html), f"{f}: 有楼层缺作者"
        assert all(c["created_at"][i] for i in html), f"{f}: 有楼层缺时间"

print(f"文件 {len(files)} 个  行 {rows}  帖子 {len(codes)}  体积 {size / 1024 / 1024:.1f} MiB")
print(f"空正文楼层 {empty}  无时间楼层 {notime}  含图楼层 {imgs}")
print("--- 最后一个文件抽样 ---")
f, t, c = last
print("file:", f.name)
for i in range(min(2, t.num_rows)):
    r = {k: c[k][i] for k in c}
    r["text"] = (r["text"] or "")[:60]
    print(r)

if len(sys.argv) > 1 and sys.argv[1] == "--check":
    print("check ok")