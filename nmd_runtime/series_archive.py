"""Atomic compact read cache over hot_series observation windows.

A compact snapshots one explicit UTC window [start, end) for one job as
a single deduplicated Parquet file plus a manifest, stored outside the
normal day partitions::

    <root>/_compact/<job_id>/<start_us>_<end_us>/data.parquet
    <root>/_compact/<job_id>/<start_us>_<end_us>/manifest.json

The manifest records every input batch footer seen by
hot_series.read_attempts -- including successful empty polls and failed
captures -- so readers can tell whether the cache still matches the live
partitions. Compacting never modifies or deletes the original batch files.

read_compact serves the single cached file when the manifest inputs still
equal the live footers, and falls back to hot_series.read_window (same
table type and ascending (observed_at, batch_id, ordinal) order) when the
cache is missing or any input changed, e.g. a late batch landed after the
compact was written.
"""
import hashlib
import json
import os
from tempfile import TemporaryDirectory
from datetime import timezone
from pathlib import Path

import pyarrow.dataset as ds
import pyarrow.parquet as pq

import hot.series as hot_series
from hot.series import read_attempts, read_window


COMPACT_DIR = "_compact"
DATA_NAME = "data.parquet"
MANIFEST_NAME = "manifest.json"
SORT_KEYS = ("observed_at", "batch_id", "ordinal")


def _utc(instant):
    if instant.utcoffset() is None:
        raise ValueError("time requires an explicit zone")
    return instant.astimezone(timezone.utc)


def _slug(start, end):
    start, end = _utc(start), _utc(end)
    if end <= start:
        raise ValueError("expected start before end")
    lo = (start - hot_series.EPOCH) // hot_series.US
    hi = (end - hot_series.EPOCH) // hot_series.US
    return start, end, "%020d_%020d" % (lo, hi)


def _paths(root, job_id, slug):
    folder = hot_series._folder(Path(root) / COMPACT_DIR, job_id) / slug
    return folder / DATA_NAME, folder / MANIFEST_NAME


def _where(job_id, start, end, scope, item):
    clock = ds.field("observed_at")
    where = (clock >= start) & (clock < end) & (ds.field("job_id") == job_id)
    if scope is not None:
        where &= ds.field("scope") == scope
    if item is not None:
        where &= ds.field("item") == item
    return where


def compact(root, job_id, start, end):
    start, end, slug = _slug(start, end)
    inputs = read_attempts(root, job_id, start, end)
    table = read_window(root, job_id, start, end)
    if table.num_rows:
        bids = table.column("batch_id").to_pylist()
        ords = table.column("ordinal").to_pylist()
        seen, keep = set(), []
        for i, key in enumerate(zip(bids, ords)):
            if key not in seen:
                seen.add(key)
                keep.append(i)
        if len(keep) != table.num_rows:
            table = table.take(keep)
    data_path, manifest_path = _paths(root, job_id, slug)
    data_path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=data_path.parent) as tmp:
        tmp_data = Path(tmp) / DATA_NAME
        pq.write_table(table, tmp_data)
        with tmp_data.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        manifest = {"job_id": job_id, "start": start.isoformat(),
                    "end": end.isoformat(), "inputs": inputs,
                    "rows": table.num_rows, "data_sha256": digest}
        tmp_manifest = Path(tmp) / MANIFEST_NAME
        tmp_manifest.write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
        os.replace(tmp_data, data_path)
        os.replace(tmp_manifest, manifest_path)
    return {"data": data_path, "manifest": manifest_path,
            "rows": table.num_rows, "inputs": inputs}


def read_compact(root, job_id, start, end, *, scope=None, item=None):
    start, end, slug = _slug(start, end)
    live = read_attempts(root, job_id, start, end)
    data_path, manifest_path = _paths(root, job_id, slug)
    try:
        manifest = json.loads(manifest_path.read_bytes())
        fresh = (isinstance(manifest, dict) and manifest.get("job_id") == job_id
                 and manifest.get("start") == start.isoformat()
                 and manifest.get("end") == end.isoformat()
                 and manifest.get("inputs") == live)
        if fresh:
            with data_path.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != manifest.get('data_sha256'):
                    raise ValueError('archive checksum mismatch')
                stream.seek(0)
                table = pq.read_table(stream, schema=hot_series.SCHEMA,
                                      filters=_where(job_id, start, end, scope, item))
            if scope is None and item is None and table.num_rows != manifest.get("rows"):
                fresh = False
            else:
                return table.sort_by([(k, "ascending") for k in SORT_KEYS])
    except (OSError, ValueError):
        fresh = False
    return read_window(root, job_id, start, end, scope=scope, item=item)
