"""用官方抖音 CLI 回填搜索快照的发布时间。先 `auth login` 扫码；无登录态退出 2 且不动文件。"""
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from dy_search import atomic_write

ROOT = Path(__file__).parent
SRC = ROOT / "data" / "index" / "douyin-search"
CLI = ROOT / "data" / "douyin-cli" / "douyin-open-cli.exe"
BATCH = 20
VIDEO_RE = re.compile(r"^https://www\.douyin\.com/video/(\d+)$")


def run_cli(payload):
    return subprocess.run(
        [str(CLI), "video", "get", "--data", json.dumps(payload)],
        capture_output=True, text=True, timeout=120)


def fetch_times(ids, run=run_cli):
    """id -> 'YYYY-MM-DD HH:MM:SS' (UTC)。登录/传输失败抛 RuntimeError。"""
    try:
        times = {}
        for i in range(0, len(ids), BATCH):
            r = run({"VideoIds": [int(x) for x in ids[i:i + BATCH]]})
            if r.returncode != 0:
                raise RuntimeError(f"CLI 退出 {r.returncode}：{(r.stderr or r.stdout)[-300:]}")
            try:
                body = json.loads(r.stdout)["data"]
            except (json.JSONDecodeError, KeyError) as exc:
                raise RuntimeError(f"CLI 返回非预期信封：{r.stdout[-300:]}") from exc
            if body.get("err_no", 0) != 0:
                raise RuntimeError(f"服务端错误 {body.get('err_no')}：{body.get('err_msg')}")
            info = (body.get("data") or {}).get("VideoInfo", {})
            for vid in ids[i:i + BATCH]:
                ts = (((info.get(str(vid)) or {}).get("ItemInfo") or {}).get("BaseInfo") or {}).get("CreateTime")
                if isinstance(ts, int):
                    times[vid] = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        return times
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"回填请求失败（可能未登录，先跑 auth login）：{exc}") from exc


def backfill_file(path, times):
    table = pq.read_table(path)
    rows = table.to_pylist()
    changed = 0
    for row in rows:
        if row.get("create_time"):
            continue
        m = VIDEO_RE.match(row.get("url") or "")
        if m and (ts := times.get(m.group(1))):
            row["create_time"] = ts
            changed += 1
    if not changed:
        return 0
    schema = table.schema
    if "create_time" not in schema.names:
        schema = schema.append(pa.field("create_time", pa.string()))
    atomic_write(path, lambda tmp: pq.write_table(pa.Table.from_pylist(rows, schema=schema), tmp))
    return changed


def main(argv=None, run=run_cli):
    files = sorted(SRC.rglob("*.parquet"))
    wanted = []
    for path in files:
        for row in pq.read_table(path, columns=[c for c in ("url", "create_time") if c in pq.read_schema(path).names]).to_pylist():
            if not row.get("create_time") and (m := VIDEO_RE.match(row.get("url") or "")):
                wanted.append(m.group(1))
    ids = list(dict.fromkeys(wanted))
    if not ids:
        print("没有待回填的发布时间")
        return 0
    try:
        times = fetch_times(ids, run)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 2
    done = sum(backfill_file(p, times) for p in files)
    print(f"回填 {done}/{len(ids)} 条发布时间")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
