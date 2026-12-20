"""进度面板：python status.py 看一次，python status.py --watch 持续刷新。"""
import json
import sqlite3
import sys
import time
from pathlib import Path

import pyarrow.parquet as pq

import newsroom.list_coverage as news_list_coverage

ROOT = Path(__file__).parent.parent
SNAP = ROOT / "data" / "status.json"


def snapshot() -> dict:
    db = sqlite3.connect(ROOT / "data" / "state.db", timeout=30)
    cur = dict(db.execute("SELECT board, next_page FROM cursor").fetchall())
    seen = db.execute("SELECT COUNT(*) FROM seen").fetchone()[0]
    dead = db.execute("SELECT COUNT(*) FROM dead").fetchone()[0]
    files = sorted((ROOT / "data" / "parquet").rglob("*.parquet"))
    rows = sum(pq.ParquetFile(f).metadata.num_rows for f in files)
    size = sum(f.stat().st_size for f in files) / 1024 / 1024
    try:
        h = json.loads((ROOT / "data" / "health.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        h = {}
    dead_src = [k for k, v in h.items() if v.get("state") == "dead"]
    return {"cur": cur, "seen": seen, "dead": dead, "rows": rows,
            "files": len(files), "mib": size, "ts": time.time(),
            "health": len(h), "dead_src": dead_src}


def render(s: dict, prev: dict | None) -> str:
    lines = [f"cursor  {s['cur'] or '（还没领页）'}",
             f"已抓    {s['seen']} 行   死信 {s['dead']}",
             f"落盘    {s['rows']} 行 / {s['files']} 文件 / {s['mib']:.1f} MiB",
             f"源      {s['health']} 个有健康记录，判死 {len(s['dead_src'])}"]
    if s["dead_src"]:
        lines.append("死源    " + " ".join(s["dead_src"][:6]))
    if prev:
        dm = (s["rows"] - prev["rows"]) / max((s["ts"] - prev["ts"]) / 60, 1e-9)
        lines.append(f"速率    {dm:.0f} 行/分钟")
    return time.strftime("%H:%M:%S") + "  " + "   ".join(lines)


def main():
    prev = None
    if '--watch' in sys.argv:
        while True:
            s = snapshot()
            print('\033[2J\033[H' + render(s, prev), end='', flush=True)
            prev = s
            time.sleep(5)
    try:
        prev = json.loads(SNAP.read_text())
    except (FileNotFoundError, ValueError):
        pass
    s = snapshot()
    print(render(s, prev))
    SNAP.write_text(json.dumps(s))
    needs_review = False
    for source in news_list_coverage.SOURCES:
        try:
            pending = news_list_coverage.patrol(ROOT / 'data', source)
        except (sqlite3.Error, ValueError, OSError) as exc:
            print(f'COVERAGE_UNAVAILABLE source={source} reason={exc}', file=sys.stderr)
            needs_review = True
            continue
        if not pending:
            continue
        needs_review = True
        alert = pending[0]
        print(f"COVERAGE_REVIEW open={len(pending)} source={alert['source']} previous={alert['previous']} "
              f"batch={alert['batch']} reasons={','.join(alert['reasons'])}", file=sys.stderr)
        for item in alert['items'][:3]:
            print('  ' + json.dumps({'rank': item['rank'], 'origin': item['origin'], 'published_at': item['published_at']}, ensure_ascii=False), file=sys.stderr)
        print(f"查看全部告警：python source_maintenance.py --source {alert['source']}", file=sys.stderr)
        for batch in (alert['previous'], alert['batch']):
            if batch:
                print(f"重放：python acquisition_cache.py replay {batch}", file=sys.stderr)
    return 2 if needs_review else 0


if __name__ == '__main__':
    raise SystemExit(main())