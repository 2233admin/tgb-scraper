"""sources.json 注册表完整性：能解析、id 唯一。

只锁不挑行为的底线（防编辑器/工具写坏文件，如尾部 NUL 填充导致的
Extra data 解析失败）。不收紧解析语义：无 itemSelector 的 web_list
回退 parse_json 是有意行为，不在此断言。
"""
import json
from pathlib import Path

ROOT = Path(__file__).parent


def _load():
    return json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))["sources"]


def test_sources_json_parses():
    assert len(_load()) > 100


def test_source_ids_unique():
    ids = [s["id"] for s in _load()]
    assert len(ids) == len(set(ids))
