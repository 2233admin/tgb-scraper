import sqlite3
from pathlib import Path

db = sqlite3.connect(Path(__file__).parent.parent / "data" / "state.db", timeout=30)
print("cursor:", db.execute("SELECT board, next_page FROM cursor").fetchall())
print("seen:", db.execute("SELECT COUNT(*) FROM seen").fetchone()[0])
print("dead:", db.execute("SELECT COUNT(*) FROM dead").fetchone()[0])