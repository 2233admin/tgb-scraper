"""Replay verified local Jin10 calendar pages for search, not PIT, training or coverage."""

import hashlib
import json
import os
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode

import pyarrow as pa
import pyarrow.parquet as pq

import news


SOURCE = "jin10-flash"
ENDPOINT = "https://flash-api.jin10.com/get_flash_list?channel=-8200&vip=1"
EXTRA = (
    "history_ref",
    "raw_sha256",
    "observed_at",
    "acquisition_mode",
    "receipt_status",
)
CALENDAR_FIELDS = (
    "name",
    "country",
    "time_period",
    "pub_time",
    "actual",
    "previous",
    "consensus",
    "revised",
    "unit",
    "multiple",
    "num_decimal",
    "data_id",
    "indicator_id",
    "star",
    "compare_period",
    "measure",
    "affect",
    "type",
)


def _calendar_row(raw, cfg):
    d, ident, stamp = raw["data"], raw["id"], raw.get("time")
    if (
        not isinstance(stamp, str)
        or not isinstance(d.get("name"), str)
        or not d["name"].strip()
    ):
        return None
    fields = {k: d[k] for k in CALENDAR_FIELDS if k in d}
    if any(type(v) not in (int, float, str, type(None)) for v in fields.values()):
        return None
    if not any(k in fields for k in ("actual", "previous", "consensus", "revised")):
        return None
    if not all(
        isinstance(fields.get(k) or "", str)
        for k in ("country", "time_period", "name", "unit")
    ):
        return None
    if any(
        marker in str(v)
        for v in (*fields.values(), d.get("title"), d.get("content"))
        for marker in cfg["ingestNoiseFilter"]["dropMarkers"]
    ):
        return None
    priority = raw.get("important")
    if priority is not None and type(priority) is not int:
        return None
    title = "".join(fields.get(k) or "" for k in ("country", "time_period", "name"))
    body = " ".join(
        f"{k}={fields[k]}"
        for k in ("actual", "previous", "consensus", "revised", "unit")
        if k in fields and fields[k] is not None
    )
    values = json.dumps(
        fields,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    version = json.dumps(
        ("jin10-archived-calendar/1", ident, stamp, priority, fields),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    url = "https://flash.jin10.com/detail/" + ident
    row = news.row(SOURCE, url, title, body, stamp, "jin10-archived-calendar")
    row.update(
        news.publication(
            stamp,
            field="time",
            kind="jin10-history",
            offset=cfg["publishedAtUtcOffset"],
        ),
        code=hashlib.sha256(version.encode()).hexdigest(),
        upstream_id=ident,
        flash_type=1,
        important=priority,
        jin10_calendar=values,
        body_complete=False,
    )
    return row


def _page(data, path, entry):
    """Never follow a locator from a receipt; match it to the expected local file and URL."""
    if (
        not isinstance(entry, dict)
        or entry.get("file") != path.relative_to(data).as_posix()
    ):
        raise ValueError("page locator")
    cursor = entry["cursor"]
    if (
        datetime.strptime(cursor, "%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d %H:%M:%S")
        != cursor
    ):
        raise ValueError("page cursor")
    if (
        entry.get("url") != ENDPOINT + "&" + urlencode({"max_time": cursor})
        or entry.get("http_status") != 200
    ):
        raise ValueError("page origin or status")
    stamp = datetime.fromisoformat(entry["received_at"])
    if stamp.utcoffset() is None or path.resolve() != path:
        raise ValueError("page location or clock")
    content = path.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    if digest != entry.get("sha256"):
        raise ValueError("page digest")
    payload = json.loads(content)
    if (
        not isinstance(payload, dict)
        or payload.get("status") != 200
        or not isinstance(payload.get("data"), list)
    ):
        raise ValueError("page business status or shape")
    return payload["data"], dict(
        history_ref=entry["file"],
        raw_sha256=digest,
        observed_at=stamp.astimezone(timezone.utc).isoformat(timespec="microseconds"),
    )


def _pages(data, counts):
    for path in sorted((data / "ops" / "jin10-backfill").glob("*/*/receipt.json")):
        try:
            if path.resolve() != path or not all(
                re.fullmatch(r"[0-9a-f]{32}", p.name)
                for p in (path.parent, path.parent.parent)
            ):
                raise ValueError("receipt location")
            receipt = json.loads(path.read_bytes())
            if (
                not isinstance(receipt, dict)
                or receipt.get("mode") != "automatic"
                or receipt.get("closing") != path.parent.parent.name
                or receipt.get("receipt") != path.relative_to(data).as_posix()
                or receipt.get("status") not in ("reconciled", "incomplete")
                or not isinstance(receipt.get("pages"), list)
            ):
                raise ValueError("receipt scope")
        except (ValueError, OSError):
            counts["unverified_receipts"] += 1
            continue
        for index, entry in enumerate(receipt["pages"], 1):
            try:
                records, evidence = _page(
                    data, path.with_name(f"page-{index}.json"), entry
                )
            except (KeyError, TypeError, ValueError, OSError, OverflowError):
                counts["unverified_pages"] += 1
                continue
            counts["verified_pages"] += 1
            counts["pages_from_" + receipt["status"]] += 1
            yield records, dict(evidence, receipt_status=receipt["status"])


def _public_card(raw):
    if (
        not isinstance(raw, dict)
        or type(raw.get("type")) is not int
        or raw["type"] != 1
    ):
        return False
    data, ident = raw.get("data"), raw.get("id")
    if (
        not isinstance(data, dict)
        or not isinstance(ident, str)
        or not re.fullmatch("[0-9]+", ident)
    ):
        return False
    # Use only the observed public channel envelope; no locked/VIP fallback.
    channels = raw.get("channel")
    if (
        not isinstance(channels, list)
        or 1 not in channels
        or any(type(c) is not int or c not in (1, 2, 3) for c in channels)
    ):
        return False
    for envelope in (raw, data):
        if any(
            envelope.get(k)
            for k in (
                "lock",
                "vip",
                "is_priced",
                "vip_title",
                "vip_desc",
                "vip_level",
                "exclusive_to",
            )
        ):
            return False
    return True


def _store(dest, row, schema):
    """Publish a finished, immutable shard. Concurrent writers cannot replace one another."""
    if not dest.exists():
        with NamedTemporaryFile(dir=dest.parent, suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
        try:
            pq.write_table(
                pa.Table.from_pylist([row], schema=schema), temp, compression="snappy"
            )
            try:
                os.link(temp, dest)
                return True
            except FileExistsError:
                pass
        finally:
            temp.unlink(missing_ok=True)
    # A pre-existing name alone is not evidence that this version is staged.
    if dest.resolve() != dest:
        raise ValueError("unexpected staging link")
    (stored,) = pq.ParquetFile(dest).read().to_pylist()
    if stored != {k: row.get(k) for k in schema.names}:
        raise ValueError("existing calendar content or receipt mismatch")
    return False


def replay(data):
    data = Path(data).resolve()
    (src,) = [
        s
        for s in json.loads((news.ROOT / "sources.json").read_bytes())["sources"]
        if s["id"] == SOURCE
    ]
    cfg = src["legacyReplayConfig"]
    if cfg["url"] != ENDPOINT or cfg["publishedAtUtcOffset"] != "+08:00":
        raise ValueError("unreviewed archived source configuration")
    schema = news.NEWS_SCHEMA
    for name in (*EXTRA, "upstream_id", "jin10_calendar"):
        schema = schema.append(pa.field(name, pa.string()))
    for name in ("flash_type", "important"):
        schema = schema.append(pa.field(name, pa.int64()))
    counts = Counter(
        written=0, existing=0, calendar_observations=0, repeat_observations=0
    )
    versions = {}
    for records, evidence in _pages(data, counts):
        for raw in records:
            if not _public_card(raw):
                continue
            row = _calendar_row(raw, cfg)
            if not row or not row["published_at"]:
                counts["unmapped_calendar_cards"] += 1
                continue
            row.update(
                evidence,
                acquisition_mode="archived_page_replay",
                first_seen_at=None,
                first_fetched_at=None,
                last_fetched_at=None,
            )
            counts["calendar_observations"] += 1
            old = versions.get(row["code"])
            if old is not None:
                if any(
                    old[k] != row[k]
                    for k in (
                        "upstream_id",
                        "jin10_calendar",
                        "published_at",
                        "title",
                        "text",
                    )
                ):
                    raise ValueError("calendar mapper revision collision")
                counts["repeat_observations"] += 1
                if (old["observed_at"], old["history_ref"]) <= (
                    row["observed_at"],
                    row["history_ref"],
                ):
                    continue
            versions[row["code"]] = row
    folder = data / "staging" / "jin10-calendar"
    if folder.resolve() != folder:
        raise ValueError("unexpected staging location")
    if versions:
        folder.mkdir(parents=True, exist_ok=True)
    for code, row in sorted(versions.items()):
        created = _store(folder / f"part-{code}.parquet", row, schema)
        counts["written" if created else "existing"] += 1
    return dict(
        counts,
        unique_versions=len(versions),
        unique_ids=len({r["upstream_id"] for r in versions.values()}),
        scope="verified archived pages only; no window coverage, PIT or training claim",
    )


if __name__ == "__main__":
    print(json.dumps(replay(news.ROOT / "data"), sort_keys=True))
