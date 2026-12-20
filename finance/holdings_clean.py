"""Clean the shareholder lists into who actually holds what.

The exchange feed gives every top holder by name: funds, insurance, social
security, trusts, qualified foreigners, individuals and the state vehicles.
Only some of those are the state team, and the same vehicle shows up under
several names. This module classifies each holder, keeps the state vehicles,
and aggregates them per security and reporting period.

Reporting period is not publication date. A holder list for 2026-09-30 was
published days later, so the publication date is derived here and used for any
join with prices.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).parent.parent
HOT = ROOT / "data" / "hot"
OUT = ROOT / "data" / "index" / "social-asset"

NATIONAL_TEAM = (
    "中央汇金投资有限责任公司",
    "中央汇金资产管理有限责任公司",
    "中央汇金有限责任公司",
    "中国证券金融股份有限公司",
)
NATIONAL_PATTERNS = ("中央汇金", "中国证券金融", "证券金融股份")

CATEGORY_RULES = (
    ("国家队", NATIONAL_PATTERNS),
    ("社保", ("全国社会保障基金", "社会保障基金", "社保")),
    ("年金", ("企业年金", "年金")),
    ("保险", ("保险", "人寿", "财险", "养老", "再保险")),
    ("外资", ("合格境外", "QFII", "摩根", "高盛", "瑞银", "花旗", "野村", "美林", "渣打",
              "香港中央结算", "中央结算有限公司")),
    ("公募及资管", ("基金", "资产管理", "资管", "ETF", "计划")),
    ("券商", ("证券", "券商")),
    ("信托", ("信托",)),
    ("产业资本", ("控股", "集团", "有限公司")),
)
ORG_WORDS = ("公司", "集团", "基金", "计划", "合伙", "银行", "保险", "证券", "信托", "中心")


def canonical_name(name: str) -> str:
    """One label per real owner.

    The same holder shows up under several names: 香港中央结算有限公司 and
    香港中央结算（代理人）有限公司 are one owner, 港股股东A is the aggregate
    nominee for Stock Connect investors, and fund and insurance products carry
    a trailing product description.
    """
    text = normalize_name(name)
    if "中央结算" in text:
        return "香港中央结算"
    if "港股股东" in text:
        return "港股通投资者合计"
    if "证金" in text or "证券金融股份" in text:
        return "中国证券金融"
    if "汇金投资" in text:
        return "中央汇金投资"
    if "汇金资产" in text:
        return "中央汇金资产管理"
    head = re.split(r"[-－]", text)[0]
    return head if len(head) >= 4 else text


def classify(name: str) -> str:
    """Which kind of holder a name belongs to."""
    text = (name or "").strip()
    for category, patterns in CATEGORY_RULES:
        if any(pattern in text for pattern in patterns):
            return category
    if any(word in text for word in ORG_WORDS):
        return "其他机构"
    return "自然人"


def is_national_team(name: str) -> bool:
    """Whether a holder name is one of the state vehicles."""
    return any(pattern in (name or "") for pattern in NATIONAL_PATTERNS)


def normalize_name(name: str) -> str:
    """Collapse spacing so the same vehicle matches across periods."""
    return re.sub(r"\s+", "", name or "")


def publication_date(report_date: str) -> str:
    """When a holder list for a period could first be public.

    Quarterly lists appear within a month of the period end, annual lists within
    four months. The date is a conservative upper bound, so a join that uses it
    cannot look ahead.
    """
    try:
        moment = datetime.strptime(report_date, "%Y-%m-%d")
    except ValueError:
        return report_date
    if moment.month in (3, 12):
        return (moment + timedelta(days=120)).strftime("%Y-%m-%d")
    return (moment + timedelta(days=45)).strftime("%Y-%m-%d")


def load_holders(store: Path = HOT) -> list[dict]:
    """Every holder row we have collected."""
    rows = []
    path = store / "cn-eastmoney-holders" / "rows.parquet"
    if not path.exists():
        return rows
    for row in pq.ParquetFile(path).read().to_pylist():
        rows.append(
            {
                "symbol": row.get("uid") or "",
                "holder": (row.get("title") or "").strip(),
                "report_date": (row.get("created_at") or "")[:10],
                "hold_num": int(row.get("hold_num") or 0),
                "ratio": float(row.get("ratio") or 0.0),
                "change": row.get("change") or "",
            }
        )
    return rows


def clean(rows: list[dict]) -> list[dict]:
    """Add the classification and the publication date to every row."""
    cleaned = []
    for row in rows:
        holder = normalize_name(row["holder"])
        if not holder:
            continue
        cleaned.append(
            {
                **row,
                "holder": holder,
                "entity": canonical_name(holder),
                "category": classify(holder),
                "national_team": is_national_team(holder),
                "publish_date": publication_date(row["report_date"]),
            }
        )
    return cleaned


def aggregate(rows: list[dict]) -> list[dict]:
    """One row per security and period: the state vehicles and everyone else."""
    grouped: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        grouped.setdefault((row["symbol"], row["report_date"]), []).append(row)
    newest = max((row["report_date"] for row in rows), default="")
    out = []
    for (symbol, report_date), group in sorted(grouped.items()):
        team = [row for row in group if row["national_team"]]
        others = [row for row in group if not row["national_team"]]
        categories: dict[str, int] = {}
        for row in group:
            categories[row["category"]] = categories.get(row["category"], 0) + 1
        out.append(
            {
                "symbol": symbol,
                "report_date": report_date,
                "publish_date": group[0]["publish_date"],
                "stale": bool(newest) and report_date != newest,
                "holders": len(group),
                "entities": len({row.get("entity") or row["holder"] for row in group}),
                "team_holders": len(team),
                "team_entities": len({row.get("entity") or row["holder"] for row in team}),
                "team_hold_num": sum(row["hold_num"] for row in team),
                "team_ratio": sum(row["ratio"] for row in team),
                "team_names": "、".join(
                    sorted({row.get("entity") or row["holder"] for row in team})
                ),
                "other_hold_num": sum(row["hold_num"] for row in others),
                "categories": categories,
            }
        )
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = clean(load_holders())
    summary = aggregate(rows)
    if summary:
        pq.write_table(
            pa.Table.from_pylist(summary), OUT / "holdings_clean.parquet", compression="snappy"
        )
    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "rows": len(rows),
        "securities": len({row["symbol"] for row in rows}),
        "periods": sorted({row["report_date"] for row in rows}),
        "categories": {},
        "national_team_securities": sum(1 for row in summary if row["team_holders"]),
        "summary": summary,
    }
    for row in rows:
        report["categories"][row["category"]] = report["categories"].get(row["category"], 0) + 1
    (OUT / "holdings_clean.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"rows={len(rows)} securities={report['securities']} with_team={report['national_team_securities']}")
    print("categories:", report["categories"])
    for row in summary:
        if row["team_holders"]:
            print(
                f"  {row['symbol']} {row['report_date']} 国家队 {row['team_holders']} 家 "
                f"持股 {row['team_hold_num']:,} 占比 {row['team_ratio']:.2f}% "
                f"({row['team_names']}) 公布日 {row['publish_date']}"
            )


if __name__ == "__main__":
    main()
