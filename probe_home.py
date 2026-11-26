import json
import re
from pathlib import Path

import httpx

root = Path(__file__).parent
cks = json.loads((root / "cookies.json").read_text(encoding="utf-8"))
cookies = {c["name"]: c["value"] for c in cks}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

with httpx.Client(cookies=cookies, headers={"User-Agent": UA}, follow_redirects=True) as c:
    r = c.get("https://www.tgb.cn/", timeout=20)
    body = r.text
    print("len", len(body))
    for m in re.finditer(r"defaultContainer", body):
        s = max(0, m.start() - 200)
        print("---", body[s:m.start() + 200].replace("\n", " ")[:400])
    print("=== scripts ===")
    for s in re.findall(r'<script[^>]+src="([^"]+)"', body):
        print(s)