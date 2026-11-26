"""按粉丝量列出关注列表，挑重要的。"""
import json
import subprocess
from pathlib import Path

EXE = Path.home() / "AppData/Roaming/npm/opencli.cmd"
p = subprocess.run([str(EXE), "twitter", "following", "-f", "json"],
                   capture_output=True, timeout=180)
if p.returncode != 0:
    raise SystemExit(p.stderr.decode("utf-8", "replace")[:300])
data = json.loads(p.stdout.decode("utf-8"))["data"]
data.sort(key=lambda a: -(a.get("followers") or 0))
print(f"关注 {len(data)} 个，按粉丝量排：\n")
for a in data:
    bio = (a.get("bio") or "").replace("\n", " ")[:60]
    print(f"{a.get('followers', 0):>9d}  @{a['screen_name']:18s} {a.get('name','')[:18]:18s} {bio}")