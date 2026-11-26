import re

from browser_fetch import fetch

for name, url in [
    ("jiqizhixin", "https://www.jiqizhixin.com/"),
    ("tmtpost", "https://www.tmtpost.com/"),
    ("emreport", "https://data.eastmoney.com/report/"),
]:
    try:
        html = fetch(url, wait=2.5, domain="__none__")
    except SystemExit as e:
        print(name, "ERR", e)
        continue
    t = re.search(r"<title>(.*?)</title>", html, re.S)
    links = re.findall(r'href="([^"]*(?:/a/|article|report|info/)[^"]*)"', html)
    print(f"{name:12s} len={len(html):7d} title={(t.group(1)[:30] if t else '-')}")
    print(f"             links={len(links)} sample={links[:3]}")