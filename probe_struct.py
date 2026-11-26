import json
import sys
from pathlib import Path

import httpx
from lxml import html as LH

root = Path(__file__).parent
cks = json.loads((root / "cookies.json").read_text(encoding="utf-8"))
cookies = {c["name"]: c["value"] for c in cks}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

code = sys.argv[1]
r = httpx.get(f"https://www.tgb.cn/a/{code}", headers={"User-Agent": UA},
              cookies=cookies, follow_redirects=True, timeout=30)
doc = LH.fromstring(r.text)
print("len", len(r.text))
for sel in ["comment-data", "comment_data", "floor", "reply_item", "artMain",
            "topicContent", "d_content", "c_content", "louzhu"]:
    print(f"{sel:16s} {len(doc.xpath(f'//*[contains(@class, \"{sel}\")]'))}")
ids = [e.get("id") for e in doc.xpath("//*[@id]") if e.get("id")]
print("ids:", [i for i in ids if "reply" in i.lower() or "floor" in i.lower()][:8])
cls = {}
for e in doc.xpath("//div[@class]"):
    for c in e.get("class").split():
        if "com" in c or "flo" in c or "art" in c:
            cls[c] = cls.get(c, 0) + 1
print("classes:", sorted(cls.items(), key=lambda x: -x[1])[:10])