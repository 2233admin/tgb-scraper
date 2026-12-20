"""Report how deep the news corpus actually is, live rows and staged rows together.

The corpus is thin when a year holds a handful of rows, when rows carry no
date, or when the volume comes from forum posts rather than reporting. This
counts all three per source and per year so the gap is visible.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path

import pyarrow.parquet as pq

ROOT = Path(__file__).parent.parent
LIVE = ROOT / "data" / "parquet" / "board=news"
STAGING = {
    "official-2026": ROOT / "data" / "staging" / "official-2026",
    "cninfo": ROOT / "data" / "staging" / "cninfo",
    "news-deep": ROOT / "data" / "staging" / "news-deep",
}
BODY_CHARS = 40


def observation_key(row: dict) -> tuple | None:
    """Only a known body (including explicit empty text) can match another observation."""
    identity = tuple(row.get(key) for key in ("board", "url", "created_at", "title", "text"))
    if not (all(isinstance(value, str) and value.strip() for value in identity[:-1])
            and isinstance(identity[-1], str)):
        return None
    # Legacy OpenCLI rows cannot distinguish a source date from an inferred collection day.
    if row.get("source") == "opencli":
        return None
    try:
        datetime.fromisoformat(identity[2])
    except ValueError:
        return None
    return identity


def scan(folder: Path, all_observations: set | None = None) -> dict:
    """Physical row counts, distinct source observations, and coverage."""
    rows = dated = undated = with_body = 0
    observations = set()
    incomplete = 0
    years: Counter = Counter()
    boards: Counter = Counter()
    if folder.exists():
        for path in sorted(folder.rglob("*.parquet")):
            with pq.ParquetFile(path) as part:
                records = part.read().to_pylist()
            for row in records:
                rows += 1
                boards[row.get("board") or "?"] += 1
                stamp = (row.get("created_at") or "").strip()
                if (identity := observation_key(row)) is not None:
                    observations.add(identity)
                else:
                    incomplete += 1
                if stamp:
                    dated += 1
                    years[stamp[:4]] += 1
                else:
                    undated += 1
                if len(row.get("text") or "") > BODY_CHARS:
                    with_body += 1
    if all_observations is not None:
        all_observations.update(observations)
    return {
        "rows": rows,
        "source_observations": len(observations) + incomplete,
        "dated_rows": dated,
        "undated_rows": undated,
        "rows_with_body": with_body,
        "years": dict(sorted(years.items())),
        "boards": dict(boards.most_common(12)),
        "distinct_boards": len(boards),
    }


def build_report() -> dict:
    """Live corpus and every staging folder, plus the totals."""
    all_observations = set()
    incomplete = 0
    parts = {}
    for name, folder in {"live": LIVE, **STAGING}.items():
        observations = set()
        part = scan(folder, observations)
        incomplete += part["source_observations"] - len(observations)
        all_observations.update(observations)
        parts[name] = part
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
            "source_observations": len(all_observations) + incomplete,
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
            f"{name}: rows={part['rows']} source_observations={part['source_observations']} "
            f"dated={part['dated_rows']} "
            f"undated={part['undated_rows']} body={part['rows_with_body']} "
            f"boards={part['distinct_boards']}"
        )


if __name__ == "__main__":
    main()
