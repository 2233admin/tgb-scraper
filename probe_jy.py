from browser_fetch import fetch

url = "https://www.jiuyangongshe.com/action"
html = fetch(url, wait=3.0, domain="jiuyangongshe.com")
print("len", len(html))
print("has 登录:", "登录" in html)
print("head:", html[:400].replace("\n", " "))

from lxml import html as LH
doc = LH.fromstring(html)
for sel in ["article-item", "action-item", "feed-item", "list-item", "card"]:
    print(sel, len(doc.xpath(f"//*[contains(@class,'{sel}')]")))
print("links /a/:", len(doc.xpath('//a[contains(@href,"/a/")]')))