from pathlib import Path

from scrape import flush

rows = [
    {"created_at": "2026-11-25 10:00", "text": "a"},
    {"created_at": "2026-11-25 11:00", "text": "b"},
    {"created_at": "2026-10-01 09:00", "text": "c"},
    {"created_at": "", "text": "d"},
]
out = Path("data/_flush_test")
for p in flush(rows, out):
    print(p.parent.name, p.name, p.stat().st_size, "bytes")