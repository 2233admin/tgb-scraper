"""对照官方抖音 CLI 搜索与 Kaze 搜索：字段、条数、排序。需先登录。"""
import json
import subprocess
import sys
from pathlib import Path

CLI = Path(__file__).parent.parent / "data" / "douyin-cli" / "douyin-open-cli.exe"
KEYWORDS = ["A股", "涨停", "黄金"]


def official(keyword, count=20):
    r = subprocess.run(
        [str(CLI), "search", "video", "--keyword", keyword,
         "--count", str(count)],
        capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        return {"_error": (r.stderr or r.stdout)[-500:]}
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        return {"_error": "non-json stdout", "_stdout": r.stdout[-500:]}


def main():
    for kw in KEYWORDS:
        payload = official(kw)
        if "_error" in payload:
            print(f"[{kw}] ERROR: {payload['_error']}")
            continue
        outer = payload.get("data", payload) or {}
        inner = outer.get("data", outer) or {}
        videos = inner.get("video_list") or inner.get("result") or []
        print(f"[{kw}] items={len(videos)}")
        if videos:
            first = videos[0]
            print(f"  keys={sorted(first.keys())}")
            print(f"  stats={first.get('statistics')}")
            print(f"  ids={[v.get('item_id') for v in videos]}")


if __name__ == "__main__":
    sys.exit(main())
