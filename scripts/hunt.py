"""探测候选源并自动接进 sources.json。

python hunt.py candidates.json            # 探测并追加能解析的
python hunt.py candidates.json --check    # 只报告，不写
"""
import json
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).parent.parent
SRC = ROOT / "sources.json"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

args = [a for a in sys.argv[1:] if not a.startswith("--")]
check = "--check" in sys.argv
if not args:
    raise SystemExit("用法: python hunt.py <candidates.json> [--check]")
cands = json.loads(Path(args[0]).read_text(encoding="utf-8"))

sources = json.loads(SRC.read_text(encoding="utf-8"))["sources"]
have = {s["id"] for s in sources}
added, skipped = [], []

for c in cands:
    if c["id"] in have:
        skipped.append((c["id"], "已存在"))
        continue
    try:
        if c.get("render") == "cdp":
            from nmd_runtime.browser_fetch import fetch
            html = fetch(c["url"], wait=c.get("wait", 3.5),
                         domain=c.get("domain", ""))
            r = type("R", (), {"text": html, "content": html.encode("utf-8"),
                               "status_code": 200})()
        else:
            r = httpx.get(c["url"], headers={"User-Agent": UA}, timeout=15,
                          follow_redirects=True)
    except Exception as e:  # noqa: BLE001
        skipped.append((c["id"], f"抓取失败 {type(e).__name__}"))
        continue
    body = r.text[:4000]
    kind = None
    if "<rss" in body or "<feed" in body:
        kind, cfg = "rss", {"feedUrl": c["url"]}
    elif body.lstrip().startswith(("{", "[")):
        kind, cfg = "json_list", {"url": c["url"], "mode": "json_api"}
    else:
        from collections import Counter

        from lxml import html as LH
        doc = LH.fromstring(r.content)
        cand = Counter()
        for el in doc.iter():
            for cls in (el.get("class") or "").split():
                if len(cls) >= 4:
                    cand[cls] += 1
        best = None
        for cls, n in cand.items():
            if n < 5:
                continue
            items = doc.xpath(f'//*[contains(@class,"{cls}")]')
            good = sum(1 for it in items
                       if any(len("".join(a.itertext()).strip()) >= 8
                              for a in it.xpath(".//a")))
            if good >= 5 and (best is None or good > best[0]):
                best = (good, cls)
        if not best:
            skipped.append((c["id"], f"HTML 找不到列表 {r.status_code} {len(r.text)}"))
            continue
        kind = "cdp_html" if c.get("render") == "cdp" else "web_list"
        cfg = {"url": c["url"], "itemSelector": f".{best[1]}", "linkSelector": "a"}
        skipped.append((c["id"], f"候选选择器 .{best[1]} 命中 {best[0]}"))
    entry = {"id": c["id"], "name": c["name"], "kind": kind, "config": cfg,
             "tags": c.get("tags", ["中文"])}
    if not check:
        sources.append(entry)
        have.add(c["id"])
    added.append((c["id"], kind, r.status_code, len(r.text)))

for a in added:
    print("加", *a)
for s in skipped:
    print("跳", *s)
if not check and added:
    SRC.write_text(json.dumps({"sources": sources}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
print(f"可接 {len(added)}，跳过 {len(skipped)}，{'未写入' if check else '已写入 sources.json'}")