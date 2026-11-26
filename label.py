"""用分钟线给 (帖子, 标的, 事件时间) 打标签。

输入 data/label_requests.json + data/bars/<asset>.parquet（列 t, close）
输出 data/labels.parquet：空/中性/多 + 强度 0-100
"""
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).parent
BARS = ROOT / "data" / "bars"
OUT = ROOT / "data" / "labels.parquet"

SCHEMA = pa.schema([
    ("code", pa.string()), ("floor", pa.int32()), ("asset", pa.string()),
    ("event_at", pa.string()), ("ret_15m", pa.float64()), ("ret_30m", pa.float64()),
    ("ret_60m", pa.float64()), ("label", pa.string()), ("strength", pa.float64()),
])

WINDOWS = (15, 30, 60)


def load_bars(asset: str):
    p = BARS / f"{asset}.parquet"
    if not p.exists():
        return None
    t = pq.ParquetFile(p).read().to_pydict()
    return list(zip(t["t"], t["close"]))


def ret_at(bars, event_at: str, minutes: int):
    """事件后 minutes 分钟的收益率；取 <= 目标时刻的最后一条。"""
    from datetime import datetime, timedelta
    base = datetime.strptime(event_at, "%Y-%m-%d %H:%M")
    target = base + timedelta(minutes=minutes)
    after = [(t, c) for t, c in bars if t >= base]
    if not after:
        return None
    t0, c0 = after[0]
    pick = None
    for t, c in after:
        if t <= target:
            pick = (t, c)
        else:
            break
    if pick is None or not c0:
        return None
    return (pick[1] / c0 - 1) * 100


def bucket(r: float) -> tuple:
    if r <= -2:
        return "空", min(100.0, abs(r) * 20)
    if r >= 2:
        return "多", min(100.0, r * 20)
    return "中性", min(100.0, abs(r) * 20)


def main() -> None:
    reqs = json.loads((ROOT / "data" / "label_requests.json").read_text(encoding="utf-8"))
    cache = {}
    rows = []
    for r in reqs:
        a = r["asset"]
        if a not in cache:
            cache[a] = load_bars(a)
        bars = cache[a]
        if not bars:
            continue
        rets = {m: ret_at(bars, r["ts"], m) for m in WINDOWS}
        if rets[30] is None:
            continue
        lab, strength = bucket(rets[30])
        rows.append({
            "code": r["code"], "floor": r["floor"], "asset": a, "event_at": r["ts"],
            "ret_15m": rets[15], "ret_30m": rets[30], "ret_60m": rets[60],
            "label": lab, "strength": strength,
        })
    if not rows:
        print("没有可打标签的行（缺分钟线？）")
        return
    pq.write_table(pa.Table.from_pylist(rows, schema=SCHEMA), OUT, compression="snappy")
    print(f"{len(rows)} 条标签 -> {OUT}")
    from collections import Counter
    print(Counter(r["label"] for r in rows))


if __name__ == "__main__":
    main()