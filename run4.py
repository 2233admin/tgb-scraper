"""并发启动 N 个 worker；等待全部退出，任一失败则返回非零状态。"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent

n = int(sys.argv[1]) if len(sys.argv) > 1 else 4
board = sys.argv[2] if len(sys.argv) > 2 else "bbs"
max_pages = sys.argv[3] if len(sys.argv) > 3 else "1000000"
interval = sys.argv[4] if len(sys.argv) > 4 else "1.5"
anon = "--anon" if (len(sys.argv) > 5 and sys.argv[5] == "anon") else None

t0 = time.monotonic()
procs = [
    subprocess.Popen([sys.executable, "worker.py", "--board", board,
                      "--max-pages", max_pages, "--interval", interval]
                     + ([anon] if anon else []), cwd=ROOT)
    for _ in range(n)
]
print(f"{n} 个 worker 已启动，board={board}", flush=True)
failed = False
for p in procs:
    if p.wait() != 0:
        failed = True
if failed:
    raise SystemExit("worker 失败")
print(f"全部结束，{time.monotonic() - t0:.0f}s")