import json
import sys
from pathlib import Path

import httpx

from news import load_payload

root = Path(__file__).parent
srcs = {s["id"]: s for s in json.loads((root / "sources.json").read_text(encoding="utf-8"))["sources"]}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

for sid in sys.argv[1:]:
    cfg = srcs[sid]["config"]
    r = httpx.get(cfg["url"], headers=cfg.get("headers") or {"User-Agent": UA},
                  follow_redirects=True, timeout=25)
    p = load_payload(r, cfg)
    items = p if isinstance(p, list) else next((v for v in p.values() if isinstance(v, list)), [])
    print(f"{sid}: payload={type(p).__name__} items={len(items)}")
    if items:
        print("   首条:", json.dumps(items[0], ensure_ascii=False)[:200])