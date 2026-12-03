"""生成 SOURCES.md；--check 只检查清单是否同步，不写文件。"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).parent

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

def render(sources, extra):
    by_id = {s["id"]: s for s in sources}
    by_id.update({s["id"]: s for s in extra})
    rows = []
    for s in by_id.values():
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
    return "\n".join(lines)


def load():
    from news import EXTRA

    sources = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))["sources"]
    return sources, EXTRA


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只检查清单是否同步，不写文件")
    args = parser.parse_args(argv)
    text = render(*load())
    content = text.encode("utf-8")
    target = ROOT / "SOURCES.md"
    if args.check:
        if not target.exists() or target.read_bytes() != content:
            print("SOURCES.md 已过期；去掉 --check 重跑 python gen_sources.py。")
            return 1
        return 0
    target.write_bytes(content)
    summary = text.splitlines()[-1].removeprefix("共 ").removesuffix("。")
    print(f"{summary} -> SOURCES.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())