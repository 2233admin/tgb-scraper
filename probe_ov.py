import json
from pathlib import Path

import httpx
from lxml import html as LH

root = Path(__file__).parent
cks = json.loads((root / "cookies.json").read_text(encoding="utf-8"))
cookies = {c["name"]: c["value"] for c in cks}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

sets = {}
with httpx.Client(cookies=cookies, headers={"User-Agent": UA}, follow_redirects=True) as c:
    for p in (1, 2, 3, 50, 500, 5000):
        u = "https://www.tgb.cn/bbs/" if p == 1 else f"https://www.tgb.cn/bbs/{p}/0"
        r = c.get(u, timeout=20)
        codes = []
        for h in LH.fromstring(r.text).xpath('//a[contains(@href, "/a/")]/@href'):
            code = h.split("/")[2]
            if code not in codes:
                codes.append(code)
        sets[p] = codes
        print(f"page {p}: {len(codes)} codes")

for a, b in ((1, 2), (2, 3), (3, 50), (50, 500), (500, 5000)):
    print(f"重叠 {a}∩{b}: {len(set(sets[a]) & set(sets[b]))}  新增 {b}: {len(set(sets[b]) - set(sets[a]))}")