import json
import sys
from pathlib import Path

import httpx

root = Path(__file__).parent
cks = json.loads((root / "cookies.json").read_text(encoding="utf-8"))
cookies = {c["name"]: c["value"] for c in cks}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

code = sys.argv[1] if len(sys.argv) > 1 else "2x0WTUMmqnk"
with httpx.Client(cookies=cookies, headers={"User-Agent": UA}, follow_redirects=True) as c:
    r = c.get(f"https://www.tgb.cn/a/{code}", timeout=25)
    print("status", r.status_code, "final", str(r.url), "len", len(r.text))
    print("has comment-data:", "comment-data" in r.text)
    print("has 楼主:", "楼主" in r.text)
    print("head:", r.text[:300].replace("\n", " "))