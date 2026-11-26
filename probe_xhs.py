import re

from browser_fetch import fetch
from lxml import html as LH

html = fetch("https://www.xiaohongshu.com/explore", wait=3.5, domain="xiaohongshu.com")
print("len", len(html), "登录" in html)
doc = LH.fromstring(html)
cards = doc.xpath('//*[contains(@class,"note-item")] | //section')
print("note-item/section:", len(cards))
links = doc.xpath('//a[contains(@href,"/explore/")]')
print("explore links:", len(links))
for a in links[:3]:
    print("  ", a.get("href")[:60], "|", (a.text_content() or "").strip()[:40])
print("title:", re.search(r"<title>(.*?)</title>", html, re.S).group(1)[:40])