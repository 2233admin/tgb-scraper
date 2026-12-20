"""Export TGB hot boards (data/hot/*/rows.parquet) to worldmonitor JSON.

Usage: uv run --no-project --with pyarrow python export_worldmonitor_hot.py [out.json]
Default out: ../worldmonitor/public/data/tgb-hot.json (relative to this repo).
Board rows carry rank order only (numeric fields are 0.0 in the snapshots),
so the export keeps title/text/created_at and the row rank verbatim.
"""
import json
import sys
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parent.parent
HOT = ROOT / "data" / "hot"

BOARDS = {
    "thsHotRank": ("cn-ths-hot-rank", "同花顺热榜", 20),
    "moneyFlow": ("cn-eastmoney-money-flow", "东财资金流榜", 20),
    "longhu": ("cn-eastmoney-longhu", "龙虎榜异动", 12),
    "announcements": ("cn-eastmoney-announcement", "东财公告", 12),
    "kuaixun": ("cn-eastmoney-kuaixun", "东财快讯", 10),
    "sinaFinanceRoll": ("cn-sina-finance-roll", "新浪财经快讯", 12),
    "toutiaoHot": ("cn-toutiao-hot", "今日头条热榜", 12),
    "sinaRolling": ("cn-sina-rolling", "新浪滚动资讯", 12),
    "holders": ("cn-eastmoney-holders", "股东持股变动", 12),
}
TIMELINE_BOARDS = {"kuaixun", "sinaFinanceRoll"}


def clean(v):
    if v is None:
        return ""
    s = str(v).strip()
    return "" if s in ("", "None", "nan") else s

def us_kline_board():
    f = HOT / "cn-eastmoney-us-kline" / "rows.parquet"
    if not f.exists():
        return {"label": "美股收盘走势", "type": "series", "series": []}
    rows = pq.read_table(f).to_pylist()
    by_ticker = {}
    for r in rows:
        try:
            close = float(r.get("close") or 0)
        except (TypeError, ValueError):
            continue
        date = clean(r.get("created_at"))[:10]
        if close > 0 and date:
            by_ticker.setdefault(clean(r.get("uid")), []).append((date, close))
    series = []
    for ticker in sorted(by_ticker):
        pts = sorted(set(by_ticker[ticker]))[-60:]
        if len(pts) < 30:
            continue
        first, last = pts[0][1], pts[-1][1]
        series.append({
            "ticker": ticker,
            "last": last,
            "changePct": round((last / first - 1) * 100, 2) if first else 0,
            "points": [[d, c] for d, c in pts],
        })
    return {"label": "美股收盘走势（近60日）", "type": "series", "series": series[:4]}


def main() -> int:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent / "worldmonitor" / "public" / "data" / "tgb-hot.json"
    boards = {}
    snapshot_at = ""
    for key, (dirname, label, limit) in BOARDS.items():
        f = HOT / dirname / "rows.parquet"
        if not f.exists():
            boards[key] = {"label": label, "items": []}
            continue
        rows = pq.read_table(f).to_pylist()
        rows = [r for r in rows if clean(r.get("title")) or clean(r.get("text"))]
        if key in TIMELINE_BOARDS:
            rows.sort(key=lambda r: clean(r.get("created_at")), reverse=True)
        if key == "holders":
            rows.sort(key=lambda r: abs(float(r.get("ratio") or 0)), reverse=True)
        items = []
        for i, r in enumerate(rows[:limit], 1):
            created = clean(r.get("created_at"))
            snapshot_at = max(snapshot_at, created)
            item = {
                "rank": i,
                "title": clean(r.get("title")),
                "text": clean(r.get("text")),
                "createdAt": created,
                "source": clean(r.get("source")),
            }
            if key == "holders":
                item["meta"] = f"{clean(r.get('uid'))} · 持股 {clean(r.get('hold_num'))} · 变化 {clean(r.get('change'))} ({float(r.get('ratio') or 0):.2%})"
            items.append(item)
        boards[key] = {"label": label, "items": items}
    boards["usKline"] = us_kline_board()
    for s in boards["usKline"]["series"]:
        snapshot_at = max(snapshot_at, s["points"][-1][0] if s["points"] else "")
    payload = {"generatedFrom": "tgb-scraper data/hot", "snapshotAt": snapshot_at, "boards": boards}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    counts = {k: len(v.get("items", [])) or len(v.get("series", [])) for k, v in boards.items()}
    print(f"wrote {out} snapshotAt={snapshot_at} counts={counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
