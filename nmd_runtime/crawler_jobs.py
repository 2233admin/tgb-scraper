"""Job definitions shared by CLI discovery and the hot crawler."""
from dataclasses import dataclass, field
import json
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / 'crawlers.json'
DEFAULT_TIMEOUT = 180

# Insertion order is the physical column order of existing hot Parquet shards.
METRIC_PACKS = {
    "engagement": {"likes": int, "comments": int, "shares": int, "plays": int},
    "quotes": {"close": float, "volume": float, "amount": float},
    "holdings": {"hold_num": int, "ratio": float, "change": str},
}


@dataclass(frozen=True)
class Job:
    """One opencli command and how its records become corpus rows."""

    id: str
    argv: list[str]
    board: str
    market: str = "unscoped"
    records: str = "data"
    fields: dict = field(default_factory=dict)
    key: str = "title"
    date: str = "now"
    timeout: int = DEFAULT_TIMEOUT
    keywords: list[str] = field(default_factory=list)
    date_in_url: bool = False
    timezone: str = ""


def load_jobs(path: Path = CONFIG) -> list[Job]:
    """Read the job definitions."""
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    jobs = []
    for item in payload.get("jobs", []):
        jobs.append(
            Job(
                id=item["id"],
                argv=list(item["argv"]),
                board=item["board"],
                market=item.get("market", "unscoped"),
                records=item.get("records", "data"),
                fields=item.get("fields", {}),
                key=item.get("key", "title"),
                date=item.get("date", "now"),
                timeout=int(item.get("timeout", DEFAULT_TIMEOUT)),
                keywords=list(item.get("keywords", [])),
                date_in_url=bool(item.get("date_in_url", False)),
                timezone=str(item.get("timezone", "")),
            )
        )
    return jobs


def write_jobs(jobs: list[Job], path: Path = CONFIG) -> None:
    """Write the job definitions back."""
    payload = {
        "jobs": [
            {
                "id": job.id,
                "market": job.market,
                "argv": job.argv,
                "board": job.board,
                "records": job.records,
                "fields": job.fields,
                "key": job.key,
                "date": job.date,
                "timeout": job.timeout,
                "keywords": job.keywords,
                "date_in_url": job.date_in_url,
                "timezone": job.timezone,
            }
            for job in jobs
        ]
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
