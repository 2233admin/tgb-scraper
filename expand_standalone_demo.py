"""Standalone template expander (scratch reimplementation, no repo imports)."""
from __future__ import annotations

import re

_PLACEHOLDER = re.compile(r"\{(?:raw:)?([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*)\}")


def _resolve(item: dict, dotted: str):
    node = item
    for chunk in dotted.split("."):
        if not isinstance(node, dict):
            return None
        if chunk not in node:
            return None
        node = node[chunk]
    return node


def expand_template(template: str, item: dict) -> str:
    def _fill(m: re.Match) -> str:
        found = _resolve(item, m.group(1))
        return "" if found is None else str(found)

    return _PLACEHOLDER.sub(_fill, template)


_CASES = [
    ("https://x.com/{raw:author}/status/{raw:id}", {"author": "a", "id": 1}),
    ("{raw:data.url}", {"data": {"url": "u"}}),
    ("https://site/{article_id}", {"article_id": 9}),
    ("x{raw:missing}y", {}),
    ("x{raw:k}y", {"k": None}),
]


if __name__ == "__main__":
    for template, item in _CASES:
        print(f"{template!r} + {item!r} => {expand_template(template, item)!r}")
