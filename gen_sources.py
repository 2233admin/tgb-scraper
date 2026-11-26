"""生成 SOURCES.md：所有信源的状态表，可复用。"""
import json
from pathlib import Path

ROOT = Path(__file__).parent
from news import EXTRA
srcs = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))["sources"]
by_id = {s["id"]: s for s in srcs}
by_id.update({s["id"]: s for s in EXTRA})
srcs = list(by_id.values())

BAD = {
    "cn-xueqiu-hot": "WAF 挑战页，要 Kaze",
    "cn-aibase-news": "Next.js 转义字符串，要专用解析",
    "cn-wallstreetcn-live": "SSL EOF",
    "cn-gacc-news": "412 Precondition Failed",
    "rss-quantified-strategies": "403",
    "truthsocial-donald-trump": "403",
    "web-barrons-markets": "配置无 itemSelector",
    "cn-ce-xwzx": "日期未解析，落 unknown",
}
SKIP_KIND = {"x_search": "要 X 授权"}

rows = []
for s in srcs:
    kind = s["kind"]
    if kind in SKIP_KIND:
        status = SKIP_KIND[kind]
    elif s["id"] in BAD:
        status = BAD[s["id"]]
    else:
        status = "已接"
    url = s["config"].get("feedUrl") or s["config"].get("url") or ""
    rows.append((s["id"], s.get("name", ""), kind, status, url))

lines = ["# 信源清单", "", "| id | 名称 | 类型 | 状态 | 地址 |", "|---|---|---|---|---|"]
for r in sorted(rows, key=lambda x: (x[3] != "已接", x[0])):
    lines.append(f"| `{r[0]}` | {r[1]} | {r[2]} | {r[3]} | {r[4][:70]} |")
ok = sum(1 for r in rows if r[3] == "已接")
lines += ["", f"共 {len(rows)} 个源，已接 {ok}，待补 {len(rows) - ok}。", ""]
(ROOT / "SOURCES.md").write_text("\n".join(lines), encoding="utf-8")
print(f"{len(rows)} 个源，已接 {ok}，待补 {len(rows) - ok} -> SOURCES.md")