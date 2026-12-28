"""Generate the inventory from live registries, without running collectors."""

import argparse
import sys
import json
from collections import Counter
from pathlib import Path

from news import EXTRA, SKIP

ROOT = Path(__file__).resolve().parent.parent
MARKETS = {
    "china": "国内",
    "global": "全球与跨市场",
    "unscoped": "无固定市场",
    "unknown": "待核对",
}


def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def index(rows):
    result = {row["id"]: row for row in rows}
    if len(result) != len(rows):
        raise ValueError("Duplicate IDs in registry")
    return result


def labels(groups, registries):
    result = {}
    for label, namespaces in groups.items():
        for namespace, ids in namespaces.items():
            for id_ in ids:
                key = (namespace, id_)
                if id_ not in registries[namespace] or key in result:
                    raise ValueError(f"Unknown or duplicate classification: {key}")
                result[key] = label
    return result


def route(source):
    kind, config = source["kind"], source["config"]
    if kind in SKIP:
        return "跳过"
    if kind == "jin10_mcp":
        return "官方 MCP（本地配额）"
    if kind == "opencli":
        return "OpenCLI 命令"
    if kind in {"cdp_json", "cdp_html"}:
        return "浏览器 CDP"
    if kind == "rss":
        return "HTTP RSS"
    if kind not in {"json_list", "miit_list"} and "itemSelector" in config:
        return "OpenCLI 网页" if config.get("via") == "opencli" else "HTTP HTML"
    label = "HTTP JSON"
    if config.get("accessTier") == "official":
        label += "（官方开放数据）"
    elif config.get("accessTier") == "contractless":
        label += "（公开无契约）"
    return label


def table_row(*cells):
    return (
        "| "
        + " | ".join(str(cell).replace("|", "\\|").replace("\n", " ") for cell in cells)
        + " |"
    )


def render():
    base, extra = index(load("sources.json")["sources"]), index(EXTRA)
    news = base | extra
    hot = index(load("crawlers.json")["jobs"])
    registries = {"news": news, "hot": hot}
    taxonomy = load("catalog/classification.json")
    markets = labels(taxonomy["markets"], registries)
    types = labels(taxonomy["types"], registries)
    regions = labels(taxonomy["regions"], registries)
    if not taxonomy["markets"].keys() <= MARKETS.keys() - {"unknown"}:
        raise ValueError("Unknown market key")
    buckets = {market: [] for market in MARKETS}
    for namespace, registry in registries.items():
        for id_, source in registry.items():
            key = (namespace, id_)
            if namespace == "hot":
                name, method, origin = source["board"], "OpenCLI 命令", "热点任务"
                default_type = "待核对"
            else:
                config = source["config"]
                name, method = source.get("name", id_), route(source)
                origin = (
                    "代码覆盖"
                    if id_ in base and id_ in extra
                    else "代码新增"
                    if id_ in extra
                    else "配置"
                )
                if method == "跳过":
                    method += f"（{source['kind']}）"
                if source["kind"] == "x_search" or config.get("argv", [])[:1] == [
                    "twitter"
                ]:
                    default_type = "社媒与榜单"
                else:
                    default_type = "资讯与文章" if source["kind"] == "rss" else "待核对"
            market = markets.get(key, "unknown")
            buckets[market].append(
                (
                    method,
                    id_,
                    name,
                    types.get(key, default_type),
                    origin,
                    regions.get(key, "待核对"),
                )
            )
    lines = [
        "# 数据源目录",
        "",
        "由 `python gen_sources.py` 生成。归类改 `catalog/classification.json`，采集配置不在此表维护。",
        "",
        f"资讯配置 {len(base)} 条；代码新增 {len(extra.keys() - base.keys())} 条、覆盖 {len(extra.keys() & base.keys())} 条；合并后 {len(news)} 条（含跳过项）。热点任务另有 {len(hot)} 条，同一数据集可能在两处登记，不能相加当作独立信源数。",
        "市场按数据集覆盖范围划分，不按站点语言、公司注册地或 ID 前缀划分。全球一栏包含海外单一市场和跨市场源。无固定市场表示采集范围不按金融市场限定；待核对表示证据不足，不能确定范围。",
        "来源地区按原发布方、数据服务方或明确采集的地区版本标注；第三方转载不改变原发布方。关注流的来源地区随关注列表变化，不按平台总部归类。证据不足时标「待核对」。",
        "数据类型按配置与可核实的输出归类，不按源的显示名称归类。待核对不表示采集故障。采集方式按代码分派列出，不代表已验证出数。",
        "",
        "| 市场 | 资讯登记 | 热点任务 | OpenCLI（两类合计） |",
        "|---|---:|---:|---:|",
    ]
    for market, name in MARKETS.items():
        rows = buckets[market]
        hot_count = sum(row[4] == "热点任务" for row in rows)
        opencli_count = sum(row[0].startswith("OpenCLI ") for row in rows)
        lines.append(table_row(name, len(rows) - hot_count, hot_count, opencli_count))
    for market, name in MARKETS.items():
        lines += ["", f"## {name}"]
        for method, count in sorted(Counter(row[0] for row in buckets[market]).items()):
            lines += [
                "",
                f"### {method}（{count}）",
                "",
                "| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |",
                "|---|---|---|---|---|",
            ]
            lines.extend(
                table_row(f"`{id_}`", title, type_, region, origin)
                for route_, id_, title, type_, origin, region in sorted(buckets[market])
                if route_ == method
            )
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check", action="store_true", help="Check catalog without writing"
    )
    args = parser.parse_args(argv)
    target = ROOT / "docs" / "SOURCES.md"
    expected = render()
    if args.check:
        if not target.exists() or target.read_text(encoding="utf-8") != expected:
            print("docs/SOURCES.md 与注册表不同步；去掉 --check 重跑 python gen_sources.py")
            return 1
        print("docs/SOURCES.md matches registries and classification")
    else:
        target.write_text(expected, encoding="utf-8", newline="\n")
        print("Generated docs/SOURCES.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
