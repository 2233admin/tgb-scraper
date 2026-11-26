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
for name in ["article-topic", "comment-lists", "article-content", "article-data", "article-tittle"]:
    for e in doc.xpath(f"//*[contains(@class, '{name}')]")[:2]:
        t = (e.text_content() or "").strip().replace("\n", " | ")[:200]
        print(f"{name} <{e.tag} id={e.get('id')}> {t}")
        print("   ", LH.tostring(e, encoding="unicode")[:400].replace("\n", " "))
        print()