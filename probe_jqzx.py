import re
from collections import Counter

from browser_fetch import fetch
from lxml import html as LH

html = fetch("https://www.jiqizhixin.com/articles", wait=3.0, domain="__none__")
doc = LH.fromstring(html)
print("len", len(html))
cls = Counter()
for e in doc.xpath("//div[@class] | //li[@class] | //a[@class]"):
    for c in (e.get("class") or "").split():
        cls[c] += 1
print("top classes:", cls.most_common(12))
links = doc.xpath('//a[contains(@href,"/articles/")]')
print("article links:", len(links))
for a in links[:3]:
    print("  ", a.get("href"), "|", (a.text_content() or "").strip()[:50])