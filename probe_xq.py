import json
from pathlib import Path

import httpx

root = Path(__file__).parent
cks = json.loads((root / "cookies_xq.json").read_text(encoding="utf-8"))
cookies = {c["name"]: c["value"] for c in cks}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

r = httpx.get("https://xueqiu.com/statuses/hot/listV2.json?since_id=-1&max_id=-1&size=20",
              headers={"User-Agent": UA, "referer": "https://xueqiu.com/"},
              cookies=cookies, follow_redirects=True, timeout=25)
print("status", r.status_code, "len", len(r.text), "ctype", r.headers.get("content-type"))
print("head:", r.text[:300].replace("\n", " "))
if r.status_code == 200 and r.text.lstrip().startswith("{"):
    d = r.json()
    items = d.get("items") or d.get("list") or []
    print("items", len(items))
    if items:
        print(json.dumps(items[0], ensure_ascii=False)[:400])