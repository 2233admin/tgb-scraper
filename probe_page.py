import httpx
from lxml import html as LH

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
c = httpx.Client(headers={"User-Agent": UA}, timeout=20, follow_redirects=True)
r = c.get("https://www.tgb.cn/a/2x2ATUvpaB4")
print(r.status_code, len(r.text), r.url)
d = LH.fromstring(r.text)
for cls in ("comment-data", "article-data", "article-content", "article-tittle", "reply_", "floor"):
    print(cls, len(d.xpath(f'//*[contains(@class,"{cls}")]')), len(d.xpath(f'//*[contains(@id,"{cls}")]')))
print([x for x in set(__import__("re").findall(r'class="([^"]{3,30})"', r.text))][:30])