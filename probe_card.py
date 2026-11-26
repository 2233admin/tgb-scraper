from browser_fetch import fetch
from lxml import html as LH

html = fetch("https://www.jiqizhixin.com/articles", wait=3.0, domain="__none__")
doc = LH.fromstring(html)
card = doc.xpath('//*[contains(@class,"article-card")]')[0]
print(LH.tostring(card, encoding="unicode")[:800])