import json
import sys
from pathlib import Path

import httpx

from scrape import UA, Limiter, fetch_one, load_cookies

root = Path(__file__).parent
cookies = load_cookies(root / "cookies.json")
client = httpx.Client(cookies=cookies, headers={"User-Agent": UA}, follow_redirects=True)
lim = Limiter(0)
for code in sys.argv[1:]:
    rows = fetch_one(code, "bbs", client, lim)
    print(f"{code}: {len(rows)} 行")
    for r in rows[:2]:
        print("   ", r["author"], "|", r["created_at"], "|", r["title"][:30], "|", r["text"][:60])