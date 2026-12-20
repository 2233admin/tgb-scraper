import sys
from pathlib import Path

import pyarrow.parquet as pq


def check_shard(path, columns):
    if not all(columns["code"]):
        raise SystemExit(f"{path}: 有空 code")
    if not all(type(value) is int for value in columns["floor"]):
        raise SystemExit(f"{path}: floor 类型错")
    # 新闻分区也有 HTML，作者和时间不是新闻必填字段。
    if path.parts[0] == "board=news":
        return
    sources = columns.get("source")
    for i in range(len(columns["code"])):
        if sources is not None and sources[i] != "html":
            continue
        if not columns["author"][i]:
            raise SystemExit(f"{path}: 有楼层缺作者")
        if not columns["created_at"][i]:
            raise SystemExit(f"{path}: 有楼层缺时间")


root = Path(__file__).parent.parent
parquet = root / "data" / "parquet"
files = sorted(parquet.rglob("*.parquet"))
if not files:
    raise SystemExit("没有 parquet 文件")

check = sys.argv[1:2] == ["--check"]
rows = size = empty = notime = imgs = 0
codes = set()
last = None
for f in files:
    t = pq.ParquetFile(f).read()
    c = t.to_pydict()
    if check:
        check_shard(f.relative_to(parquet), c)
    rows += t.num_rows
    size += f.stat().st_size
    codes |= set(c["code"])
    empty += sum(1 for x in c["text"] if not x)
    notime += sum(1 for x in c["created_at"] if not x)
    imgs += sum(1 for x in c["n_img"] if x)
    last = (f, t, c)

print(f"文件 {len(files)} 个  行 {rows}  帖子 {len(codes)}  体积 {size / 1024 / 1024:.1f} MiB")
print(f"空正文楼层 {empty}  无时间楼层 {notime}  含图楼层 {imgs}")
print("--- 最后一个文件抽样 ---")
f, t, c = last
print("file:", f.name)
for i in range(min(2, t.num_rows)):
    r = {k: c[k][i] for k in c}
    r["text"] = (r["text"] or "")[:60]
    print(r)

if check:
    print("check ok")