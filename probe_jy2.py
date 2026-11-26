from browser_fetch import fetch
from lxml import html as LH

html = fetch("https://www.jiuyangongshe.com/action", wait=3.0, domain="jiuyangongshe.com")
doc = LH.fromstring(html)
links = doc.xpath('//a[contains(@href,"/a/")]')
print("links", len(links))
for a in links[:3]:
    p = a
    chain = []
    for _ in range(5):
        p = p.getparent()
        if p is None:
            break
        chain.append((p.tag, (p.get("class") or "")[:40]))
    print(a.get("href"), "|", (a.text_content() or "").strip()[:30], "|", chain)