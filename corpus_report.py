"""Report how deep the news corpus actually is, live rows and staged rows together.

The corpus is thin when a year holds a handful of rows, when rows carry no
date, or when the volume comes from forum posts rather than reporting. This
counts all three per source and per year so the gap is visible.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(__file__).parent
LIVE = ROOT / "data" / "parquet" / "board=news"
STAGING = {
    "official-2026": ROOT / "data" / "staging" / "official-2026",
    "cninfo": ROOT / "data" / "staging" / "cninfo",
    "news-deep": ROOT / "data" / "staging" / "news-deep",
}
BODY_CHARS = 40


def scan(folder: Path) -> dict:
    """Row counts, date coverage and body coverage for one folder."""
    rows = dated = undated = with_body = 0
    years: Counter = Counter()
    boards: Counter = Counter()
    if folder.exists():
        for path in sorted(folder.rglob("*.parquet")):
            for row in pq.ParquetFile(path).read().to_pylist():
                rows += 1
                boards[row.get("board") or "?"] += 1
                stamp = (row.get("created_at") or "").strip()
                if stamp:
                    dated += 1
                    years[stamp[:4]] += 1
                else:
                    undated += 1
                if len(row.get("text") or "") > BODY_CHARS:
                    with_body += 1
    return {
        "rows": rows,
        "dated_rows": dated,
        "undated_rows": undated,
        "rows_with_body": with_body,
        "years": dict(sorted(years.items())),
        "boards": dict(boards.most_common(12)),
        "distinct_boards": len(boards),
    }


def build_report() -> dict:
    """Live corpus and every staging folder, plus the totals."""
    parts = {"live": scan(LIVE)}
    for name, folder in STAGING.items():
        parts[name] = scan(folder)
    total_rows = sum(part["rows"] for part in parts.values())
    total_dated = sum(part["dated_rows"] for part in parts.values())
    total_body = sum(part["rows_with_body"] for part in parts.values())
    years: Counter = Counter()
    for part in parts.values():
        years.update(part["years"])
    return {
        "parts": parts,
        "totals": {
            "rows": total_rows,
            "dated_rows": total_dated,
            "undated_rows": total_rows - total_dated,
            "rows_with_body": total_body,
            "years": dict(sorted(years.items())),
            "years_covered": len(years),
        },
    }


def main() -> None:
    report = build_report()
    target = ROOT / "data" / "staging" / "news-deep" / "corpus_report.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    totals = report["totals"]
    print(json.dumps(totals, ensure_ascii=False, indent=2))
    for name, part in report["parts"].items():
        print(
            f"{name}: rows={part['rows']} dated={part['dated_rows']} "
            f"undated={part['undated_rows']} body={part['rows_with_body']} "
            f"boards={part['distinct_boards']}"
        )


if __name__ == "__main__":
    main()
