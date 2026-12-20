"""并发启动 N 个 worker，每个进程自己领页；全部结束后报时。"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).parent.parent

n = int(sys.argv[1]) if len(sys.argv) > 1 else 4
board = sys.argv[2] if len(sys.argv) > 2 else "bbs"
max_pages = sys.argv[3] if len(sys.argv) > 3 else "1000000"
interval = sys.argv[4] if len(sys.argv) > 4 else "1.5"
anon = "--anon" if (len(sys.argv) > 5 and sys.argv[5] == "anon") else None

t0 = time.monotonic()
procs = [
    subprocess.Popen([sys.executable, "nmd_runtime/worker.py", "--board", board,
                      "--max-pages", max_pages, "--interval", interval]
                     + ([anon] if anon else []), cwd=ROOT)
    for _ in range(n)
]
print(f"{n} 个 worker 已启动，board={board}", flush=True)
failed = sum(p.wait() != 0 for p in procs)
print(f"全部结束，{time.monotonic() - t0:.0f}s，{failed}/{n} 个 worker 未完成")
sys.exit(1 if failed else 0)