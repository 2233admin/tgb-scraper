import json
import sys
from pathlib import Path

import httpx

root = Path(__file__).parent
srcs = {s["id"]: s for s in json.loads((root / "sources.json").read_text(encoding="utf-8"))["sources"]}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

for sid in sys.argv[1:]:
    cfg = srcs[sid]["config"]
    try:
        r = httpx.get(cfg["url"], headers=cfg.get("headers") or {"User-Agent": UA},
                      follow_redirects=True, timeout=25)
        print(f"{sid}: {r.status_code} ctype={r.headers.get('content-type','?')} len={len(r.text)}")
        print("   head:", r.text[:200].replace("\n", " "))
    except Exception as e:
        print(f"{sid}: 失败 {type(e).__name__}: {e}")