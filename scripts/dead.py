import sqlite3
from pathlib import Path

db = sqlite3.connect(Path(__file__).parent.parent / "data" / "state.db", timeout=30)
for (c, r, ts) in db.execute("SELECT code, reason, ts FROM dead ORDER BY ts DESC LIMIT 5"):
    print(c, r, ts)