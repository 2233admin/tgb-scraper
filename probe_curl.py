import json
import time
from pathlib import Path

from curl_cffi import requests

root = Path(__file__).parent
cks = json.loads((root / "cookies.json").read_text(encoding="utf-8"))
cookies = {c["name"]: c["value"] for c in cks}
URL = "https://www.tgb.cn/a/2x0WTUMmqnk"

for imp in ("chrome131", "chrome124", "edge101"):
    t0 = time.monotonic()
    try:
        r = requests.get(URL, cookies=cookies, impersonate=imp, timeout=30, allow_redirects=True)
        print(f"{imp:10s} {r.status_code} len={len(r.text)} 楼层={'comment-data' in r.text} "
              f"{time.monotonic()-t0:.2f}s url={str(r.url)[-40:]}")
    except Exception as e:
        print(f"{imp:10s} 失败 {type(e).__name__}: {e}")