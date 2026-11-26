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

urls = [
    "https://www.tgb.cn/sitemap.xml",
    "https://www.tgb.cn/sitemap_index.xml",
    "https://www.tgb.cn/robots.txt",
    "https://www.tgb.cn/blog/11931076",
]
with httpx.Client(cookies=cookies, headers={"User-Agent": UA}, follow_redirects=True) as c:
    for u in urls:
        r = c.get(u, timeout=20)
        body = r.text
        codes = []
        if "xml" not in u:
            doc = LH.fromstring(body)
            for h in doc.xpath('//a[contains(@href, "/a/")]/@href'):
                code = h.split("/")[2]
                if code not in codes:
                    codes.append(code)
            pg = sorted({h for h in doc.xpath("//a/@href") if re.search(r"pageNo|page=|/\d+$", h or "")})
        else:
            pg = re.findall(r"<loc>([^<]+)</loc>", body)[:5]
        print(f"{u} -> {r.status_code} len={len(body)} codes={len(codes)} hint={pg[:5]}")
        if "robots" in u:
            print(body.strip())