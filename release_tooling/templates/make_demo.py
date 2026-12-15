"""Create a new, synthetic offline workspace. Never runs a crawler."""

import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import zlib

DAY = "2018-04-12"
AT = DAY + "T12:00:00+00:00"
STAGE = "dated_evidence_v1"
BATCH = "demo-batch-001"
KEY = "demo:harbor-001"
ACCESSION = "9999999999-18-000001"
JOB = "demo-harbor-bulletin"


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def write_news(folder):
    folder.mkdir(parents=True)
    text = "In this fictional bulletin, Harbor Workshop opens a second reading room."
    row = dict(
        key=KEY,
        date=DAY,
        title="A reading room for Harbor Workshop",
        text=text,
        url="https://example.invalid/harbor/reading-room",
        material="full_text",
        body_complete=True,
        use_status="reference_cache_only",
        text_sha256=sha256(text.encode()).hexdigest(),
    )
    raw = json.dumps([row], sort_keys=True, separators=(",", ":")).encode()
    digest = sha256(raw).hexdigest()
    with closing(sqlite3.connect(folder / "job.sqlite3")) as db, db:
        db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE objects(sha256 TEXT PRIMARY KEY, payload BLOB NOT NULL);
            CREATE TABLE batches(id TEXT PRIMARY KEY, source TEXT NOT NULL, scope TEXT NOT NULL,
                stage TEXT NOT NULL, captured_at TEXT NOT NULL, outcome TEXT NOT NULL,
                count INTEGER, sha256 TEXT REFERENCES objects(sha256), error TEXT);
            CREATE INDEX batches_source_time ON batches(source,captured_at);
            CREATE TABLE plan(id INTEGER PRIMARY KEY CHECK(id=1), spec TEXT NOT NULL);
            CREATE TABLE units(rank INTEGER PRIMARY KEY, source TEXT NOT NULL, day TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'pending', batch TEXT, n INTEGER NOT NULL DEFAULT 0,
                reason TEXT, attempts INTEGER NOT NULL DEFAULT 0, updated TEXT, UNIQUE(source,day));
            CREATE INDEX units_state ON units(state,rank);
            CREATE TABLE holds(source TEXT PRIMARY KEY, until REAL, reason TEXT NOT NULL);
        """)
        db.execute(
            "INSERT INTO plan VALUES (1,?)",
            (json.dumps([[DAY] * 3, ["safe-qa"], STAGE]),),
        )
        db.execute("INSERT INTO objects VALUES (?,?)", (digest, zlib.compress(raw)))
        db.execute(
            "INSERT INTO batches VALUES (?,'job:safe-qa',?,?,?,'captured',1,?,NULL)",
            (BATCH, DAY, STAGE, AT, digest),
        )
        db.execute(
            "INSERT INTO units VALUES (1,'safe-qa',?,'captured',?,1,NULL,1,?)",
            (DAY, BATCH, AT),
        )


def generate(dest):
    dest.mkdir(parents=True, exist_ok=False)
    write_json(
        dest / "crawlers.json",
        {"jobs": [dict(id=JOB, argv=["demo-only"], board="Harbor Workshop")]},
    )
    ops = dest / "data/ops"
    write_news(ops / "body-cache-2018-safe-qa")
    folder = ops / "sec-filings" / ACCESSION
    folder.mkdir(parents=True)
    docs = []
    for role, kind, text in [
        ("primary", "8-K", "Synthetic filing: Harbor Workshop opened a reading room."),
        (
            "exhibit",
            "EX-99.1",
            "Synthetic exhibit: The reading room has twelve chairs.",
        ),
    ]:
        name = role + ".txt"
        raw = (text + "\n").encode()
        text_file = f"{len(docs) + 1:02}.txt"
        (folder / text_file).write_bytes(raw)
        digest = sha256(raw).hexdigest()
        docs.append(
            dict(
                role=role,
                type=kind,
                name=name,
                status="captured",
                raw_file=text_file,
                text_file=text_file,
                sha256=digest,
                text_sha256=digest,
                bytes=len(raw),
                characters=len(raw.decode()),
            )
        )
    write_json(
        folder / "manifest.json",
        dict(
            accession=ACCESSION,
            issuer="Harbor Workshop (fictional)",
            cik="9999999999",
            filing_date=DAY,
            observed_at=AT,
            form="8-K",
            documents=docs,
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "dest", type=Path, metavar="DEST", help="directory to create (must not exist)"
    )
    dest = parser.parse_args().dest
    try:
        generate(dest)
    except (OSError, sqlite3.Error) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
    print(f"Created {dest}: job={JOB} news={KEY} accession={ACCESSION}")
