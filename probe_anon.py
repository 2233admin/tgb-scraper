import time

import httpx

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

for url in ["https://www.tgb.cn/a/2x0WTUMmqnk", "https://www.tgb.cn/bbs/"]:
    t0 = time.monotonic()
    r = httpx.get(url, headers={"User-Agent": UA}, follow_redirects=True, timeout=30)
    print(f"{url}  {r.status_code}  len={len(r.text)}  "
          f"楼层={'comment-data' in r.text}  {time.monotonic()-t0:.2f}s  "
          f"final={str(r.url)[-45:]}")