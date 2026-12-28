"""Job definitions shared by CLI discovery and the hot crawler."""
from dataclasses import dataclass, field
import json
import re
from pathlib import Path

CONFIG = Path(__file__).resolve().parent.parent / 'crawlers.json'
DEFAULT_TIMEOUT = 180

# Insertion order is the physical column order of existing hot Parquet shards.
METRIC_PACKS = {
    "engagement": {"likes": int, "comments": int, "shares": int, "plays": int},
    "quotes": {"close": float, "volume": float, "amount": float},
    "holdings": {"hold_num": int, "ratio": float, "change": str},
}


_TZ_OFFSET = re.compile(r"^[+-](?:[01]\d|2[0-3]):[0-5]\d$")


def _validate_timezone(job_id: str, value: str) -> None:
    if not value:
        return
    if value in {"Z", "UTC"}:
        return
    if _TZ_OFFSET.fullmatch(value) and value != "-00:00":
        return
    raise ValueError(f"{job_id}: invalid timezone {value!r}")


@dataclass(frozen=True)
class Job:
    """One opencli command and how its records become corpus rows."""

    id: str
    argv: list[str]
    board: str
    market: str = "unscoped"
    records: str = "data"
    fields: dict = field(default_factory=dict)
    key: str | list[str] = "title"
    date: str = "now"
    timeout: int = DEFAULT_TIMEOUT
    keywords: list[str] = field(default_factory=list)
    date_in_url: bool = False
    kind: str = "snapshot"
    timezone: str = ""

    def __post_init__(self) -> None:
        if self.kind not in {"market", "post", "snapshot"}:
            raise ValueError(f"{self.id}: unknown job kind {self.kind!r}")
        _validate_timezone(self.id, self.timezone)


def load_jobs(path: Path = CONFIG) -> list[Job]:
    """Read the job definitions."""
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    jobs = []
    for item in payload.get("jobs", []):
        raw_key = item.get("key", "title")
        key = list(raw_key) if isinstance(raw_key, list) else raw_key
        jobs.append(
            Job(
                id=item["id"],
                argv=list(item["argv"]),
                board=item["board"],
                market=item.get("market", "unscoped"),
                records=item.get("records", "data"),
                fields=item.get("fields", {}),
                key=key,
                date=item.get("date", "now"),
                timeout=int(item.get("timeout", DEFAULT_TIMEOUT)),
                keywords=list(item.get("keywords", [])),
                date_in_url=bool(item.get("date_in_url", False)),
                kind=item.get("kind", "snapshot"),
                timezone=str(item.get("timezone", "")),
            )
        )
    return jobs


def load_job_layers(*paths: Path) -> list[Job]:
    """Compose ordered public + private job layers, rejecting duplicate id or board."""
    combined: list[Job] = []
    seen_ids: set[str] = set()
    seen_boards: set[str] = set()
    for path in paths:
        for job in load_jobs(Path(path)):
            if job.id in seen_ids:
                raise ValueError(f"duplicate job id across layers: {job.id}")
            if job.board in seen_boards:
                raise ValueError(f"duplicate board across layers: {job.board}")
            seen_ids.add(job.id)
            seen_boards.add(job.board)
            combined.append(job)
    return combined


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
                "kind": job.kind,
                **({"timezone": job.timezone} if job.timezone else {}),
            }
            for job in jobs
        ]
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)
