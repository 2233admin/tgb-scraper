"""Check an installed CLI against a disposable, synthetic workspace."""

import argparse
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import zlib


def smoke(cli, generator, cwd):
    workspace = cwd / "demo workspace"
    # Allowlist child variables rather than guessing names of tokens or provider credentials.
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "PATHEXT"}
    }
    env.update(
        HOME=str(cwd),
        USERPROFILE=str(cwd),
        TMP=str(cwd),
        TEMP=str(cwd),
        PYTHONDONTWRITEBYTECODE="1",
        PYTHONIOENCODING="utf-8",
    )
    options = dict(
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
    )

    def run(argv, error=None):
        p = subprocess.run(argv, **options)
        if error is None and p.returncode == 0:
            return p.stdout
        if (
            error
            and p.returncode == 1
            and error.lower() in p.stderr.lower()
            and "Traceback" not in p.stderr
        ):
            return
        raise ValueError(
            f"{argv[-1]}: expected {error or 'success'}, got exit {p.returncode}: {p.stderr.strip()}"
        )

    if "API setup" not in run([cli, "--help"]):
        raise ValueError("cannot discover API setup from installed help")
    if "config fmp" not in run([cli, "config"]):
        raise ValueError("cannot discover FMP setup from the guide")
    run([cli, "config", "set", "fmp"], error="interactive terminal")
    run([cli, "config", "set", "fmp", "not-an-argument"], error="hidden prompt")
    env["OPENALICE_FMP_API_KEY"] = "   "
    if "Environment: not set" not in run([cli, "config", "fmp"]):
        raise ValueError("blank FMP key reported as present")
    env["OPENALICE_FMP_API_KEY"] = "fictional-smoke-input"
    env["SEC_USER_AGENT"] = "Fictional Contact contact@example.invalid"
    fmp = run([cli, "config", "fmp"])
    sec = run([cli, "config", "sec"])
    if (
        "Environment: set" not in fmp
        or "not installed" not in fmp
        or "https://site.financialmodelingprep.com/register" not in fmp
        or "https://tushare.pro/weborder/#/login"
        not in run([cli, "config", "tushare-pro"])
        or "market refresh us" not in run([cli, "config", "us"])
        or "Contact: set" not in sec
        or any(
            value in fmp + sec
            for value in (env["OPENALICE_FMP_API_KEY"], env["SEC_USER_AGENT"])
        )
    ):
        raise ValueError(
            "offline setup check misreported prerequisites or exposed an input"
        )
    del env["OPENALICE_FMP_API_KEY"], env["SEC_USER_AGENT"]

    run([sys.executable, "-I", str(generator), str(workspace)])
    prefix = [cli, "--workspace", str(workspace)]
    if "{article,flash}" not in run(prefix + ["news", "latest", "--help"]):
        raise ValueError("installed news command lacks latest article/flash selections")
    jobs = json.loads(run(prefix + ["jobs"]))
    if [j["id"] for j in jobs] != ["demo-harbor-bulletin"]:
        raise ValueError("jobs did not return the synthetic job")
    news = prefix + ["news", "read", "safe-qa", "demo:harbor-001"]
    article = json.loads(run(news))
    if (
        article["key"] != news[-1]
        or article["use_status"] != "reference_cache_only"
        or not article["text"].startswith("In this fictional bulletin,")
        or sha256(article["text"].encode()).hexdigest() != article["text_sha256"]
    ):
        raise ValueError("news did not return the intact demo article")
    if json.loads(run(news + ["--day", article["date"]])) != article:
        raise ValueError("date-scoped replay changed the verified article")
    ready = json.loads(run(prefix + ["news", "index", "safe-qa"]))
    if ready["indexed_keys"] != 1 or ready["refreshed_batches"] != 0:
        raise ValueError("index was not reusable in a fresh process")
    run(news[:-1] + ["demo:missing"], error="demo:missing")
    accession = "9999999999-18-000001"
    filing = json.loads(run(prefix + ["filings", "manifest", accession]))
    if filing["accession"] != accession or [
        (d["role"], d["name"]) for d in filing["documents"]
    ] != [("primary", "primary.txt"), ("exhibit", "exhibit.txt")]:
        raise ValueError("filing did not return the synthetic primary and exhibit")
    offline = prefix + ["data"]
    run(
        offline + ["query", "sec-filings", "--key", accession],
        error="no prepared snapshot",
    )
    result = json.loads(run(offline + ["index", "sec-filings"]))
    if result["rows"] != 1:
        raise ValueError("expected one stored filing")
    # Prove the next process reads only its prepared snapshot.
    (workspace / "data/ops/sec-filings").rename(workspace / "data/ops/unmounted")
    match = json.loads(run(offline + ["query", "sec-filings", "--key", accession]))[
        "records"
    ]
    if [d.get("text", "").strip() for d in match[0]["data"]["documents"]] != [
        "Synthetic filing: Harbor Workshop opened a reading room.",
        "Synthetic exhibit: The reading room has twelve chairs.",
    ]:
        raise ValueError("installed reader did not return both stored texts")
    if json.loads(run(offline + ["query", "sec-filings", "--key", "missing"]))[
        "records"
    ]:
        raise ValueError("unknown key matched a stored filing")
    run(prefix + ["market", "feed", "eastmoney"], error="OpenAlice feed not installed")
    screen = prefix + ["market", "screen-us"]
    run(screen + ["mcap > 10b"], error="no stock snapshot")
    quotes = cwd / "invented-quotes.json"
    quote = dict(
        symbol="DEMO",
        quoteType="EQUITY",
        market="us_market",
        currency="USD",
        marketCap=12_000_000_000,
        regularMarketPrice=20,
        trailingPE=12,
    )
    page = dict(canonicalName="MOST_ACTIVES", start=0, count=1, total=1, quotes=[quote])
    quotes.write_text(
        json.dumps(dict(finance=dict(error=None, result=[page]))), encoding="utf8"
    )
    imported = json.loads(
        run(prefix + ["market", "refresh-us", "--yahoo-file", str(quotes)])
    )
    selected = json.loads(run(screen + ["mcap > 10b and 0 < pe < 20"]))
    if selected["snapshot_id"] != imported["snapshot_id"] or [
        r["symbol"] for r in selected["matches"]
    ] != ["DEMO"]:
        raise ValueError("installed screener failed to reuse the imported snapshot")
    found = json.loads(
        run(prefix + ["sources", "--market", "us", "--type", "snapshot"])
    )["sources"]
    observed = [r for r in found if r["evidence"] == "local_receipt"]
    if [(r["source"], r["snapshot_id"]) for r in observed] != [
        ("yahoo-most-actives-import", imported["snapshot_id"])
    ]:
        raise ValueError("catalog misattributed the imported snapshot")
    registered = json.loads(
        run(
            prefix
            + [
                "sources",
                "--market",
                "global",
                "--type",
                "news",
                "--include-registered",
            ]
        )
    )["sources"]
    if not any(
        r["source"] == "cn-gelonghui-live" and r["command"] is None for r in registered
    ):
        raise ValueError("installed catalog lost inventory-only status")
    db_path = workspace / "data/ops/body-cache-2018-safe-qa/job.sqlite3"
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=rw", uri=True)) as db, db:
        changed = db.execute(
            "UPDATE objects SET payload=?", (zlib.compress(b"[]"),)
        ).rowcount
        if changed != 1:
            raise ValueError("expected one synthetic news object to tamper with")
    run(news, error="corrupt batch")
    print(
        f"PASS job={jobs[0]['id']} news={article['key']} accession={filing['accession']}; "
        "missing feed and tampered article rejected"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installed_cli", metavar="INSTALLED_CLI")
    parser.add_argument("demo_script", type=Path, metavar="DEMO_SCRIPT")
    args = parser.parse_args()
    cli = shutil.which(args.installed_cli)
    if not cli:
        parser.error(f"installed executable not found: {args.installed_cli}")
    try:
        with TemporaryDirectory(prefix="release-smoke-") as temp:
            smoke(
                str(Path(cli).absolute()),
                args.demo_script.resolve(strict=True),
                Path(temp).resolve(),
            )
    except (
        OSError,
        ValueError,
        KeyError,
        sqlite3.Error,
        subprocess.TimeoutExpired,
    ) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")
