"""Opt-in live contract check: run against an installed CLI, not the source checkout."""

import argparse
from datetime import date, datetime
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

# Independent inventory: an accidentally deleted adapter must not reduce the check set.
EXPECTED = set(
    "eastmoney-industry eastmoney-strategy eastmoney-longhu yahoo-gld cn-gov-policy history_fomc_2018 history_etf_orders cn-chinanews-index cnstock-paper cctv-early readhub-digest".split()
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", required=True)
    parser.add_argument("exe", type=Path)
    parser.add_argument(
        "--report",
        type=Path,
        help="write JSON evidence outside the temporary workspace",
    )
    args = parser.parse_args()
    exe = args.exe.resolve(strict=True)
    receipts = []
    with TemporaryDirectory() as tmp:

        def ask(q):
            p = subprocess.run(
                [str(exe), "--workspace", tmp, "research", "--json", q],
                env=dict(
                    os.environ,
                    PYTHONUTF8="1",
                    PYTHONIOENCODING="utf-8",
                    SEC_USER_AGENT="",
                ),
                cwd=tmp,
                capture_output=True,
                encoding="utf8",
                timeout=150,
                check=False,
            )
            if p.returncode:
                raise ValueError((p.stdout or p.stderr).strip())
            if any(Path(tmp).iterdir()):
                raise ValueError("read-only lookup wrote to the workspace")
            return json.loads(p.stdout)

        listing = ask("哪些来源不用日期")["sources"]
        if {r["id"] for r in listing} != EXPECTED or len(listing) != len(EXPECTED):
            raise ValueError("audit inventory drift")
        for item in listing:
            sid = item["id"]
            q = item["prompt"]
            rec = dict(source=sid, prompt=q)
            try:
                if not item["enabled"]:
                    raise ValueError("unsupported: " + item["scope"])
                result = ask(q)
                rows = result["rows"]
                if not (
                    result["kind"] == "online"
                    and result["status"] == "ok"
                    and result["source"] == sid
                    and rows
                    and result["scope"]
                    and 0 < len(rows) <= 20
                    and len(rows) <= result["matched"]
                    and 0 < result["requests"] <= 10
                ):
                    raise ValueError(
                        "expected verified dated source rows, not a listing/error/empty result"
                    )
                if datetime.fromisoformat(result["fetched_at"]).tzinfo is None:
                    raise ValueError("missing observation timezone")
                for row in rows:
                    if (
                        date.fromisoformat(row["date"]).isoformat() != row["date"]
                        or urlsplit(row["url"]).scheme != "https"
                        or not urlsplit(row["url"]).hostname
                    ):
                        raise ValueError("missing source identity or record date")
                if sid == "eastmoney-longhu" and any(
                    "301337" not in r.values() or "亚华电子" not in r.values()
                    for r in rows
                ):
                    raise ValueError("stock identity mismatch")
                rec.update(
                    ok=True,
                    scope=result["scope"],
                    matched=result["matched"],
                    shown=len(rows),
                    first=rows[0],
                    fetched_at=result["fetched_at"],
                    requests=result["requests"],
                    url=result["url"],
                )
            except (
                ValueError,
                OSError,
                KeyError,
                IndexError,
                TypeError,
                subprocess.TimeoutExpired,
            ) as exc:
                rec.update(ok=False, error=str(exc))
            receipts.append(rec)
            print(json.dumps(rec, ensure_ascii=False), flush=True)
    if args.report:
        args.report.write_text(
            json.dumps(receipts, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
        )
    ok = sum(r["ok"] for r in receipts)
    print(f"cold-start evidence: {ok}/{len(EXPECTED)}")
    return int(ok != len(EXPECTED))


if __name__ == "__main__":
    raise SystemExit(main())
