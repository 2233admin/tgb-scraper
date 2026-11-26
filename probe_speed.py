import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

root = Path(__file__).parent
cks = json.loads((root / "cookies.json").read_text(encoding="utf-8"))
cookies = {c["name"]: c["value"] for c in cks}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

db = sqlite3.connect(root / "data" / "state.db")
codes = [c for (c,) in db.execute("SELECT DISTINCT code FROM seen LIMIT 12")]


def hit(code):
    with httpx.Client(cookies=cookies, headers={"User-Agent": UA}, follow_redirects=True) as c:
        t = time.monotonic()
        r = c.get(f"https://www.tgb.cn/a/{code}", timeout=30)
        return time.monotonic() - t, len(r.text), r.status_code


for workers in (1, 4, 8):
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        res = list(ex.map(hit, codes))
    el = time.monotonic() - t0
    lat = sorted(x[0] for x in res)
    print(f"workers={workers:2d} 总 {el:5.1f}s  单页中位 {lat[len(lat)//2]:.2f}s  "
          f"最快 {lat[0]:.2f}s 最慢 {lat[-1]:.2f}s  平均大小 {sum(x[1] for x in res)//len(res)//1024}KiB")