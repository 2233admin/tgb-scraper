"""Map OpenCLI records without loading a browser, storage engine or market feed."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone

from nmd_runtime.crawler_jobs import METRIC_PACKS, Job
from newsroom.temporal import TIME_FIELDS, publication


def extract_records(payload, path: str = "data", *, strict: bool = False) -> list[dict]:
    """Extract records in source order; strict mode distinguishes malformed from empty."""
    if strict and path != "data" and not isinstance(payload, dict):
        raise ValueError("opencli response has no configured record field")
    if isinstance(payload, dict):
        aliases = ("items", "result", "list")
        if strict and (path in payload or path != "data"):
            payload = payload.get(path)
        else:
            keys = [k for k in (path, "data", *aliases) if isinstance(payload.get(k), list)]
            if strict and len(keys) > 1:
                raise ValueError("opencli response has ambiguous record lists")
            payload = payload[keys[0]] if keys else None
    if isinstance(payload, list):
        records = [item for item in payload if isinstance(item, dict)]
        if records or not payload:
            return records
    if strict:
        raise ValueError("opencli response has no usable record list")
    return []


def pick(record: dict, source: str | None) -> str:
    """Read one field from a record, supporting dotted paths."""
    if not source:
        return ""
    value: object = record
    for part in source.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        else:
            return ""
    if value is None:
        return ""
    return str(value).strip()


def pick_count(record: dict, source: str | None) -> int:
    """Read an engagement counter that may be a number or a written count."""
    text = pick(record, source).replace(",", "")
    if not text:
        return 0
    match = re.match(r"([0-9.]+)\s*([万亿]?)", text)
    if not match:
        return 0
    number = float(match.group(1))
    if match.group(2) == "万":
        number *= 10_000
    elif match.group(2) == "亿":
        number *= 100_000_000
    return int(number)


def pick_number(record: dict, source: str | None) -> float:
    """Read a numeric field that may arrive as a number or as text."""
    text = pick(record, source)
    if not text:
        return 0.0
    match = re.search(r"-?[0-9]+(\.[0-9]+)?", text.replace(",", ""))
    return float(match.group(0)) if match else 0.0


def normalize_date(value: str) -> str:
    """A date we can sort and bucket by month, empty when the text is not a date."""
    text = (value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"):
        try:
            return datetime.strptime(text[:19], fmt).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            continue
    return ""


def _origin_key_for(job: Job, record: dict) -> str | None:
    """Qualified journal identity from the raw upstream record.

    Only ``id:<upstream id>`` (read from the record before any keyword UID
    assignment) or ``url:<single article URL>`` qualify. Anything else —
    digest codes, titles, scopes, keyword UIDs — must not become a key.
    """
    raw_id = pick(record, job.fields.get("uid"))
    if raw_id:
        return "id:" + raw_id
    url = pick(record, job.fields.get("url"))
    if url.startswith(("http://", "https://")):
        return "url:" + url
    return None


_READERS = {int: pick_count, float: pick_number, str: pick}
_METRICS = tuple((key, _READERS[kind]) for pack in METRIC_PACKS.values() for key, kind in pack.items())


def build_rows(records: list[dict], job: Job, scope: str = "") -> list[dict]:
    """Turn opencli records into corpus rows."""
    captured = datetime.now().strftime("%Y-%m-%d %H:%M")
    observed = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    temporal = bool(getattr(job, "timezone", "")) and job.date == "source"
    rows = []
    for record in records:
        title = pick(record, job.fields.get("title"))
        text = pick(record, job.fields.get("text"))
        url = pick(record, job.fields.get("url"))
        stamp = pick(record, job.fields.get("date"))
        if job.date == "now":
            created = captured
        else:
            created = normalize_date(stamp)
            if not created and job.date_in_url:
                match = re.search(r"/(20\d\d)-(\d\d)-(\d\d)/", url)
                if match:
                    created = "-".join(match.groups())
        if not title and not text:
            continue
        if isinstance(job.key, list):
            parts = [pick(record, path) for path in job.key]
            if not created or not parts or not all(parts):
                continue
            key = json.dumps([created[:10], *parts], ensure_ascii=False)
        else:
            key = pick(record, job.key) or title or text
        digest = hashlib.sha1(f"{job.board}|{scope}|{key}".encode("utf-8")).hexdigest()[:12]
        row = {
            "code": digest,
            "url": url,
            "board": job.board,
            "title": title or text[:80],
            "floor": 1,
            "uid": pick(record, job.fields.get("uid")),
            "author": pick(record, job.fields.get("author")),
            "created_at": created,
            "text": text,
            "n_img": 0,
            "source": job.argv[0] if job.argv else "opencli",
        }
        for name, read in _METRICS:
            row[name] = read(record, job.fields.get(name))
        if temporal:
            for name in TIME_FIELDS:
                row[name] = None
            if stamp:
                row.update(
                    publication(
                        stamp,
                        field=job.fields.get("date", ""),
                        kind=job.id,
                        offset=getattr(job, "timezone", "") or None,
                    )
                )
            row["_origin_key"] = _origin_key_for(job, record)
            row["_observed_at"] = observed
        rows.append(row)
    return rows
