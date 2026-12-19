"""sources.json 注册表完整性：能解析、id 唯一。

只锁不挑行为的底线（防编辑器/工具写坏文件，如尾部 NUL 填充导致的
Extra data 解析失败）。不收紧解析语义：无 itemSelector 的 web_list
回退 parse_json 是有意行为，不在此断言。
"""
import json
from pathlib import Path

ROOT = Path(__file__).parent.parent


def _load():
    return json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))["sources"]


def test_sources_json_parses():
    assert len(_load()) > 100


def test_source_ids_unique():
    ids = [s["id"] for s in _load()]
    assert len(ids) == len(set(ids))

def test_json_extra_overlap_allowlisted():
    """两边 id 重叠只允许已知的两个遗留条目：EXTRA 合并时静默覆盖，url_templates 夹具仍读 sources.json 一侧。"""
    from news import EXTRA  # 局部导入：news 笨重，只在跑此测试时付成本

    json_ids = {s["id"] for s in _load()}
    extra_ids = {s["id"] for s in EXTRA}
    assert json_ids & extra_ids == {"x-zerohedge", "cn-xueqiu-hot"}


def test_kinds_within_allowlist():
    """两边注册表的 kind 都在允许集合内（jin10_mcp 走本地 MCP 配额，miit_list 是工信部 jpaas API 专用解析）。"""
    from news import EXTRA  # 局部导入：news 笨重，只在跑此测试时付成本

    allowed = {
        "rss", "json_list", "web_list", "x_search", "opencli", "cdp_json",
        "cdp_html", "jin10_mcp", "miit_list",
    }
    for s in list(_load()) + list(EXTRA):
        assert s["kind"] in allowed, s["id"]


def test_sources_md_covers_registry():
    """根目录 docs/SOURCES.md 与全部注册表一致（news + crawlers）：每个注册 id 都在清单里（防加源忘跑 gen_sources.py）。"""
    import re

    from news import EXTRA  # 局部导入：news 笨重，只在跑此测试时付成本

    by_id = {s["id"]: s for s in _load()}
    by_id.update({s["id"]: s for s in EXTRA})
    for job in json.loads((ROOT / "crawlers.json").read_text(encoding="utf-8"))["jobs"]:
        by_id.setdefault(job["id"], job)
    text = (ROOT / "docs" / "SOURCES.md").read_text(encoding="utf-8")
    md_ids = set(re.findall(r"^\| `([^`]+)` \|", text, re.M))
    assert set(by_id) == md_ids
