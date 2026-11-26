import json
import re
from pathlib import Path

import httpx
from lxml import html as LH

root = Path(__file__).parent
cks = json.loads((root / "cookies.json").read_text(encoding="utf-8"))
cookies = {c["name"]: c["value"] for c in cks}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

BOARDS = ["bbs", "zongban", "jinghua", "shenghuoba", "newIndex/1", "dianzan"]
with httpx.Client(cookies=cookies, headers={"User-Agent": UA}, follow_redirects=True) as c:
    for b in BOARDS:
        r = c.get(f"https://www.tgb.cn/{b}/", timeout=20)
        doc = LH.fromstring(r.text)
        codes = []
        for h in doc.xpath('//a[contains(@href, "/a/")]/@href'):
            code = h.split("/")[2]
            if code not in codes:
                codes.append(code)
        pages = sorted({h for h in doc.xpath("//a/@href") if re.search(r"page|/\d{4,}", h or "")})
        print(f"{b:14s} {r.status_code} len={len(r.text):7d} codes={len(codes):3d} pages={pages[:4]}")