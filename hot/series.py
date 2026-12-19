"""Offline hot observations: one immutable batch, not one mutable document."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
import math
from pathlib import Path
import re
import subprocess

import pyarrow as pa
import pyarrow.dataset as ds
import pyarrow.parquet as pq

from hot.rows import pick
from newsroom.temporal import publication
from nmd_runtime.crawler_jobs import METRIC_PACKS
from nmd_runtime.receipts import replay


META = b"tgb.observation.v1"
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
US = timedelta(microseconds=1)
TYPES = {str: pa.string(), int: pa.int64(), float: pa.float64()}
METRICS = {key: kind for pack in METRIC_PACKS.values() for key, kind in pack.items()}
SCHEMA = pa.schema([
    ("batch_id", pa.string()), ("ordinal", pa.uint64()),
    ("observed_at", pa.timestamp("us", tz="UTC")),
    ("job_id", pa.string()), ("scope", pa.string()), ("item", pa.string()),
    ("source_time_raw", pa.string()), ("published_at", pa.string()),
    ("published_at_precision", pa.string()), ("published_timezone", pa.string()),
    ("title", pa.string()), ("text", pa.string()), ("url", pa.string()),
    ("invalid_fields", pa.string()),
    *((key, TYPES[kind]) for key, kind in METRICS.items()),
])
NUMBER = re.compile(r"([+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)\s*([万亿%]?)")


def _utc(instant):
    if instant.utcoffset() is None:
        raise ValueError("time requires an explicit zone")
    return instant.astimezone(timezone.utc)


def _metric(name, text, kind):
    if kind is str:
        return text
    match = NUMBER.fullmatch(text)
    if not match:
        raise ValueError(name)
    literal, unit = match.groups()
    if unit == "%" and name != "ratio":
        raise ValueError(name)
    number = Decimal(literal.replace(",", ""))
    if unit in ("万", "亿"):
        number *= 10000 if unit == "万" else 100000000
    if kind is int:
        if not 0 <= number < 2**63 or number != number.to_integral_value():
            raise ValueError(name)
        return int(number)
    value = float(number)
    if not math.isfinite(value):
        raise ValueError(name)
    return value


def _point(job, receipt, observed, ordinal, raw):
    if not isinstance(raw, dict):
        raise ValueError(f"invalid raw row {ordinal}")
    fields = job.fields
    stamp = pick(raw, fields.get("date"))
    point = dict(batch_id=receipt["id"], ordinal=ordinal, observed_at=observed,
                 job_id=job.id, scope=receipt["scope"], item=pick(raw, job.key) or None,
                 source_time_raw=stamp or None)
    for name in ("title", "text", "url"):
        point[name] = pick(raw, fields.get(name)) or None
    if job.date == "source" and job.timezone and stamp:
        pub = publication(stamp, field=fields["date"], kind=job.id, offset=job.timezone)
        for name in ("published_at", "published_at_precision", "published_timezone"):
            point[name] = pub[name]
    invalid = []
    for name, path in fields.items():
        if name not in METRICS:
            continue
        value = pick(raw, path)
        if value:
            try:
                point[name] = _metric(name, value, METRICS[name])
            except ValueError:
                invalid.append(name)
    point["invalid_fields"] = ",".join(sorted(invalid))
    return point


def project_batch(db, job, batch_id):
    receipt = replay(db, batch_id)
    if receipt["source"] != "hot:" + job.id or receipt["stage"] != "opencli_records":
        raise ValueError("wrong source or capture stage")
    observed = _utc(datetime.fromisoformat(receipt["captured_at"]))
    rows = receipt["rows"] or []
    status = receipt["outcome"]
    if status not in ("captured", "empty", "error") or (status == "captured") != bool(rows):
        raise ValueError("inconsistent receipt outcome")
    contract = [job.board, job.key, job.fields, job.date, job.timezone]
    header = dict(batch_id=batch_id, source=receipt["source"], scope=receipt["scope"],
                  observed_us=(observed - EPOCH) // US, outcome=receipt["outcome"],
                  rows=len(rows), error=receipt["error"], sha256=receipt["sha256"],
                  key_field=job.key, mapping_sha256=sha256(json.dumps(contract, sort_keys=True).encode()).hexdigest())
    schema = SCHEMA.with_metadata({META: json.dumps(header, sort_keys=True).encode()})
    return pa.RecordBatch.from_pylist([_point(job, receipt, observed, i, row)
                                      for i, row in enumerate(rows)], schema=schema)


def batch_info(path):
    metadata = pq.read_metadata(path)
    info = json.loads(metadata.metadata[META])
    if info["rows"] != metadata.num_rows:
        raise ValueError("receipt length mismatch")
    return info


def _folder(root, job_id):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", job_id):
        raise ValueError("invalid job id")
    return Path(root) / job_id


def export_batch(db, job, batch_id, root, *, writer):
    """Publish one receipt atomically. Replaying it must not change its interpretation."""
    batch = project_batch(db, job, batch_id)
    info = json.loads(batch.schema.metadata[META])
    day = (EPOCH + info["observed_us"] * US).date().isoformat()
    path = _folder(root, job.id) / day / (sha256(batch_id.encode()).hexdigest() + ".parquet")
    if not path.exists():
        sink = pa.BufferOutputStream()
        with pa.ipc.new_stream(sink, batch.schema) as stream:
            stream.write_batch(batch)
        result = subprocess.run([str(writer), str(path)], input=memoryview(sink.getvalue()),
                                stderr=subprocess.PIPE)
        if result.returncode and not path.exists():
            raise RuntimeError(result.stderr.decode("utf-8", "replace"))
    if batch_info(path) != info:
        raise ValueError("existing receipt conflict")
    return path


def _window(root, job_id, start, end):
    start, end = _utc(start), _utc(end)
    if end <= start:
        raise ValueError("expected start before end")
    folder = _folder(root, job_id)
    lo, hi = start.date().isoformat(), (end - US).date().isoformat()
    paths = [f for day in folder.iterdir() if lo <= day.name <= hi and day.is_dir()
             for f in day.glob("*.parquet")]
    return start, end, paths


def read_attempts(root, job_id, start, end, *, scope=None):
    """Read batch footers, including successful empty polls and failures, without reading bodies."""
    start, end, paths = _window(root, job_id, start, end)
    lo, hi = (start - EPOCH) // US, (end - EPOCH) // US
    results = []
    for path in paths:
        info = batch_info(path)
        if info["source"] != "hot:" + job_id:
            raise ValueError("wrong source in observation partition")
        if lo <= info["observed_us"] < hi and (scope is None or scope == info["scope"]):
            results.append(info)
    return sorted(results, key=lambda r: (r["observed_us"], r["batch_id"]))


def read_window(root, job_id, start, end, *, scope=None, item=None):
    """UTC observation interval [start, end); not a publication or trading-time query."""
    start, end, paths = _window(root, job_id, start, end)
    if not paths:
        return SCHEMA.empty_table()
    clock = ds.field("observed_at")
    where = (clock >= start) & (clock < end) & (ds.field("job_id") == job_id)
    if scope is not None:
        where &= ds.field("scope") == scope
    if item is not None:
        where &= ds.field("item") == item
    table = ds.dataset(paths, format="parquet", schema=SCHEMA).to_table(filter=where)
    return table.sort_by([(k, "ascending") for k in ("observed_at", "batch_id", "ordinal")])
