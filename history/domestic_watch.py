"""Current-user domestic collector: no AI wake, machine service, or external command in configuration."""

import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "data/ops/domestic-cycle"
POLL = 30
DAY = 86400
RETRY = 900
INPUTS = (
    "config/history/history_domestic.json",
    "config/training_sources.json",
    "config/history/history_qiuwen_approved.json",
    "history/openeuler.py",
    "history/qiuwen.py",
    "history/openeuler_dates.py",
    "history/candidate_queue.py",
    "history/blog_queue.py",
    "config/history/history_blog_files.json",
)


def _resolve_input(name):
    path = ROOT / name
    if not path.exists() and name == "config/training_sources.json":
        legacy = ROOT / "training_sources.json"
        if legacy.exists():
            return legacy
    return path


def fingerprint():
    return hashlib.sha256(
        b"\0".join(_resolve_input(name).read_bytes() for name in INPUTS)
    ).hexdigest()


def collect():
    try:
        return subprocess.run(
            [
                sys.executable,
                "-B",
                "-u",
                "-X",
                "utf8",
                "-m",
                "history.domestic_cycle",
                "--worker",
            ],
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            timeout=900,
            check=False,
        ).returncode
    except subprocess.TimeoutExpired:
        return 124


def supervise(
    directory, inputs=fingerprint, run=collect, clock=time.time, pause=time.sleep
):
    directory.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(directory / "watch.lock", timeout=0)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise RuntimeError("domestic watcher already running") from exc
            raise
        with closing(sqlite3.connect(directory / "watch.sqlite3")) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, pid INTEGER NOT NULL, input TEXT NOT NULL, started REAL NOT NULL, ended REAL, rc INTEGER)"
            )
            while not (directory / "stop").exists():
                token = inputs()
                now = clock()
                last = db.execute(
                    "SELECT input,ended,rc FROM runs ORDER BY id DESC LIMIT 1"
                ).fetchone()
                delay = {0: DAY, 3: 0}.get(last[2], RETRY) if last else 0
                if (
                    not last
                    or token != last[0]
                    or last[1] is None
                    or now - last[1] >= delay
                ):
                    row = db.execute(
                        "INSERT INTO runs(pid,input,started) VALUES(?,?,?)",
                        (os.getpid(), token, now),
                    ).lastrowid
                    db.commit()
                    rc = run()
                    db.execute(
                        "UPDATE runs SET ended=?,rc=? WHERE id=?", (clock(), rc, row)
                    )
                    db.commit()
                if not (directory / "stop").exists():
                    pause(POLL)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["run", "stop", "status"])
    a = p.parse_args()
    if a.action == "run":
        if (STATE / "stop").exists():
            p.exit(1, "Stop marker is set; remove it before explicitly restarting.\n")
        try:
            supervise(STATE)
        except RuntimeError as exc:
            p.exit(1, str(exc) + "\n")
    elif a.action == "stop":
        STATE.mkdir(parents=True, exist_ok=True)
        (STATE / "stop").touch()
        print("stop requested; current cycle may finish")
    elif (STATE / "watch.sqlite3").is_file():
        with closing(
            sqlite3.connect((STATE / "watch.sqlite3").as_uri() + "?mode=ro", uri=True)
        ) as db:
            db.row_factory = sqlite3.Row
            print(
                json.dumps(
                    [
                        dict(r)
                        for r in db.execute(
                            "SELECT id,pid,input,started,ended,rc FROM runs ORDER BY id DESC LIMIT 5"
                        )
                    ]
                )
            )
    else:
        print("[]")
