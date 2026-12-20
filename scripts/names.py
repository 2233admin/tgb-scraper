import json
from pathlib import Path

cks = json.loads((Path(__file__).parent.parent / "cookies.json").read_text(encoding="utf-8"))
for c in cks:
    print(f"{c['domain']:12s} {c['name']:28s} len={len(c['value'])} httpOnly={c.get('httpOnly')}")