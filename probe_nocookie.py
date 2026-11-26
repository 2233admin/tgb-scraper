"""验证 /a/ 正文页是否需要登录态，并对比 pagesift 的耗时。"""
import json
import subprocess
import time
from pathlib import Path

import httpx

root = Path(__file__).parent
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
URL = "https://www.tgb.cn/a/2x0WTUMmqnk"

t0 = time.monotonic()
r = httpx.get(URL, headers={"User-Agent": UA}, follow_redirects=True, timeout=30)
print(f"httpx 无 cookie: {r.status_code} len={len(r.text)} 有楼层={'comment-data' in r.text} {time.monotonic()-t0:.2f}s")

cks = json.loads((root / "cookies.json").read_text(encoding="utf-8"))
cookies = {c["name"]: c["value"] for c in cks}
t0 = time.monotonic()
r2 = httpx.get(URL, headers={"User-Agent": UA}, cookies=cookies, follow_redirects=True, timeout=30)
print(f"httpx 带 cookie: {r2.status_code} len={len(r2.text)} {time.monotonic()-t0:.2f}s")

for i in range(3):
    t0 = time.monotonic()
    p = subprocess.run(["pagesift", "scrape", URL, "--format", "md"], capture_output=True, timeout=120)
    print(f"pagesift #{i+1}: rc={p.returncode} md={len(p.stdout)//1024}KiB {time.monotonic()-t0:.2f}s")