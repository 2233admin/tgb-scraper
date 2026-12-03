"""Standalone template expander (no dependency on news.py)."""
import re

_TOKEN = re.compile(r"\{(?:raw:)?([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*)\}")


def _resolve(source, dotted):
    node = source
    for chunk in dotted.split("."):
        if type(node) is not dict or chunk not in node:
            return None
        node = node[chunk]
    return node


def expand_template(template, item):
    """Fill {path} / {raw:path}; dotted lookup, missing or None renders empty."""
    out = []
    cursor = 0
    for found in _TOKEN.finditer(template):
        out.append(template[cursor:found.start()])
        picked = _resolve(item, found.group(1))
        out.append("" if picked is None else str(picked))
        cursor = found.end()
    out.append(template[cursor:])
    return "".join(out)


if __name__ == "__main__":
    demos = [
        ("dotted", "{data.url}",
         {"data": {"url": "https://example.test/a"}}),
        ("bare", "https://www.simuwang.com/news/{article_id}.html",
         {"article_id": 123}),
        ("missing", "https://example.test/{raw:data.url}", {}),
        ("null", "https://example.test/{data.url}",
         {"data": {"url": None}}),
        ("raw-missing-nested", "https://example.test/{raw:data.user}/{article_id}/{raw:missing.path}",
         {"data": {"user": "alice"}, "article_id": 123}),
    ]
    for label, tmpl, payload in demos:
        print(f"{label}: {expand_template(tmpl, payload)!r}")
