"""清掉最近 N 小时内被误记为死信的 code（WAF 拦截时写的）。"""
import sqlite3
import sys
import time
from pathlib import Path

hours = float(sys.argv[1]) if len(sys.argv) > 1 else 1.0
db = sqlite3.connect(Path(__file__).parent.parent / "data" / "state.db", timeout=30)
cut = time.time() - hours * 3600
n = db.execute("SELECT COUNT(*) FROM dead WHERE ts >= ?", (cut,)).fetchone()[0]
db.execute("DELETE FROM dead WHERE ts >= ?", (cut,))
db.commit()
left = db.execute("SELECT COUNT(*) FROM dead").fetchone()[0]
print(f"清掉 {n} 条，剩余死信 {left}")