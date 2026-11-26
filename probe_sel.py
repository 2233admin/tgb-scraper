"""给中文新闻站自动找列表选择器：重复 class + 内含链接，打分最高者胜出。"""
import re
import sys
from collections import Counter

import httpx
from lxml import html as LH

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

URLS = {
    "zqrb": "http://www.zqrb.cn/finance/",
    "eeo": "http://www.eeo.com.cn/",
    "21jingji": "https://www.21jingji.com/",
    "cs": "https://www.cs.com.cn/xwzx/",
    "safe": "https://www.safe.gov.cn/safe/whxw/index.html",
    "chinamoney": "https://www.chinamoney.com.cn/chinese/rdgz/",
    "sse": "https://www.sse.com.cn/aboutus/mediacenter/hotandd/",
    "ndrc": "https://www.ndrc.gov.cn/xwdt/xwfb/",
    "ce": "http://finance.ce.cn/rolling/",
}


def best(doc):
    cand = Counter()
    for el in doc.iter():
        cls = el.get("class")
        if not cls:
            continue
        for c in cls.split():
            if len(c) >= 4:
                cand[c] += 1
    scored = []
    for c, n in cand.items():
        if n < 5:
            continue
        items = doc.xpath(f'//*[contains(@class,"{c}")]')
        good = 0
        for it in items:
            for a in it.xpath(".//a"):
                txt = "".join(a.itertext()).strip()
                if len(txt) >= 10 and "javascript" not in (a.get("href") or ""):
                    good += 1
                    break
        with_a = good
        if with_a < 5:
            continue
        scored.append((with_a, n, c))
    scored.sort(reverse=True)
    return scored[:3]


for name, u in URLS.items():
    try:
        r = httpx.get(u, headers={"User-Agent": UA}, timeout=20, follow_redirects=True)
        doc = LH.fromstring(r.content)
        top = best(doc)
        print(f"\n== {name} {r.status_code} {len(r.text)}")
        for with_a, n, c in top:
            items = doc.xpath(f'//*[contains(@class,"{c}")]')
            a = next((it for it in items if it.xpath(".//a/@href")), None)
            t = (a.xpath(".//a/text()")[0].strip()[:30] if a is not None and a.xpath(".//a/text()") else "")
            print(f"   .{c}  出现{n} 带链{with_a}  样例: {t}")
    except Exception as e:
        print(f"\n== {name} FAIL {type(e).__name__}: {e}")