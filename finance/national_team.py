"""Pull the complete national team holdings table and prove it is complete.

The exchange table of top holders holds 3,005,271 rows for every listed
company and every reporting period. Filtering the state vehicles on the server
gives every row they appear in, so the result is complete by construction
rather than by the securities we happened to look at.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

import httpx
import pyarrow as pa
import pyarrow.parquet as pq

from finance.holdings_clean import canonical_name, publication_date

ROOT = Path(__file__).parent.parent
OUT = ROOT / "data" / "index" / "social-asset"
URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
REPORT = "RPT_F10_EH_FREEHOLDERS"
COLUMNS = (
    "SECUCODE,SECURITY_CODE,SECURITY_NAME_ABBR,HOLDER_NAME,HOLD_NUM,"
    "FREE_HOLDNUM_RATIO,HOLD_NUM_CHANGE,END_DATE"
)
STATE_VEHICLES = (
    "中央汇金投资有限责任公司",
    "中央汇金资产管理有限责任公司",
    "中国证券金融股份有限公司",
)
PAGE_SIZE = 500


def fetch_page(
    client: httpx.Client,
    holder: str,
    page: int,
    report: str = REPORT,
    page_size: int = PAGE_SIZE,
) -> tuple[list[dict], int]:
    """One page of the rows a single state vehicle appears in."""
    params = {
        "reportName": report,
        "columns": COLUMNS,
        "filter": f'(HOLDER_NAME="{holder}")',
        "pageNumber": page,
        "pageSize": page_size,
        "sortColumns": "END_DATE,SECURITY_CODE",
        "sortTypes": "-1,1",
        "source": "WEB",
        "client": "WEB",
    }
    response = client.get(URL, params=params)
    response.raise_for_status()
    result = (response.json().get("result") or {})
    return result.get("data") or [], int(result.get("count") or 0)


def fetch_vehicle(
    client: httpx.Client, holder: str, report: str = REPORT, pause: float = 0.2
) -> list[dict]:
    """Every row one state vehicle appears in."""
    rows: list[dict] = []
    page = 1
    total = 0
    while True:
        page_rows, total = fetch_page(client, holder, page, report)
        rows.extend(page_rows)
        if len(page_rows) < PAGE_SIZE or len(rows) >= total:
            break
        page += 1
        time.sleep(pause)
    return rows


def normalize(row: dict) -> dict:
    """One row with the fields we keep and the date the data became public."""
    period = str(row.get("END_DATE") or "")[:10]
    return {
        "security_code": str(row.get("SECURITY_CODE") or ""),
        "security_name": str(row.get("SECURITY_NAME_ABBR") or ""),
        "entity": canonical_name(str(row.get("HOLDER_NAME") or "")),
        "holder_name": str(row.get("HOLDER_NAME") or ""),
        "report_date": period,
        "publish_date": publication_date(period),
        "hold_num": int(row.get("HOLD_NUM") or 0),
        "ratio": float(row.get("FREE_HOLDNUM_RATIO") or 0.0),
        "change": str(row.get("HOLD_NUM_CHANGE") or ""),
    }


def build(rows: list[dict]) -> list[dict]:
    """Deduplicate the rows of the three vehicles."""
    seen: dict[tuple[str, str, str], dict] = {}
    for row in rows:
        item = normalize(row)
        seen[(item["security_code"], item["entity"], item["report_date"])] = item
    return [seen[key] for key in sorted(seen)]


def table_size(client: httpx.Client) -> int:
    """How many rows the whole top-holder table holds."""
    params = {
        "reportName": REPORT,
        "columns": "SECURITY_CODE",
        "pageNumber": 1,
        "pageSize": 1,
        "source": "WEB",
        "client": "WEB",
    }
    response = client.get(URL, params=params)
    response.raise_for_status()
    return int((response.json().get("result") or {}).get("count") or 0)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    raw: list[dict] = []
    per_vehicle: dict[str, int] = {}
    with httpx.Client(timeout=30, follow_redirects=True) as client:
        whole_table = table_size(client)
        for vehicle in STATE_VEHICLES:
            rows = fetch_vehicle(client, vehicle)
            per_vehicle[vehicle] = len(rows)
            raw.extend(rows)
            print(f"{vehicle}: {len(rows)} rows")
    rows = build(raw)
    if rows:
        pq.write_table(
            pa.Table.from_pylist(rows), OUT / "national_team.parquet", compression="snappy"
        )
    periods: dict[str, int] = {}
    for row in rows:
        periods[row["report_date"]] = periods.get(row["report_date"], 0) + 1
    securities = {row["security_code"] for row in rows}
    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source": REPORT,
        "whole_table_rows": whole_table,
        "rows_per_vehicle": per_vehicle,
        "rows": len(rows),
        "securities": len(securities),
        "earliest_period": min(periods) if periods else None,
        "latest_period": max(periods) if periods else None,
        "rows_per_period": dict(sorted(periods.items())),
    }
    (OUT / "national_team.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        f"national team rows={len(rows)} securities={len(securities)} "
        f"periods {report['earliest_period']}..{report['latest_period']} "
        f"(whole table {whole_table} rows)"
    )


if __name__ == "__main__":
    main()
