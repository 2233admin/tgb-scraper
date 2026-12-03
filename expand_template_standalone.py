import re

_PATTERN = re.compile(r"\{(?:raw:)?([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)*)\}")

def _lookup(item, path):
    cur = item
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return ""
        cur = cur[part]
        if cur is None:
            return ""
    if cur is None:
        return ""
    return str(cur)

def expand_template(template, item):
    return _PATTERN.sub(lambda m: _lookup(item, m.group(1)), template)

if __name__ == "__main__":
    cases = [
        ("https://x.com/{raw:author}/status/{raw:id}", {"author": "a", "id": 1}),
        ("{raw:data.url}", {"data": {"url": "u"}}),
        ("https://site/{article_id}", {"article_id": 9}),
        ("x{raw:missing}y", {}),
        ("x{raw:k}y", {"k": None}),
    ]
    for t, item in cases:
        print(repr(expand_template(t, item)))
