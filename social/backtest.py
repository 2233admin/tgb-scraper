"""Join social attention to what the market did afterwards, point in time.

The rules follow the house pipeline: read the raw snapshots, check them, use
backward adjusted prices, align to the trading calendar, keep the whole
universe so nothing is dropped for being delisted, shift anything that was
published later by its publication lag, and write a new version instead of
touching the raw files.

Nothing here may look ahead. A peak in social attention is dated by the day it
was observed, the drawdown only uses prices after that day, and data that the
market only learned later (daily ETF shares are published T+1) is shifted by
its lag before it is used.
"""

from __future__ import annotations

import json
from bisect import bisect_left
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from hot.crawler import normalize_date
from finance.market_data import ASSETS, OUT, load_prices

ROOT = Path(__file__).parent.parent
HOT = ROOT / "data" / "hot"
CALENDAR = ROOT / "data" / "index" / "social-asset" / "trading-days.json"
# Boards whose numbers the market only saw later, in trading days.
PUBLISH_LAG = {"cn-etf-shares": 1}
EUPHORIA_MARKERS = (
    "开户", "收益", "翻倍", "梭哈", "加仓", "上车", "暴涨", "起飞", "暴富",
    "买它", "抄底", "牛市", "涨停", "带单", "跟投", "稳赚", "攻略", "教程",
)


def load_social_daily(store: Path = HOT) -> dict[tuple[str, str], dict[str, dict]]:
    """Daily attention from posts with explicit source-time provenance."""
    daily: dict[tuple[str, str], dict[str, dict]] = {}
    if not store.exists():
        return daily
    for path in sorted(store.rglob("rows.parquet")):
        for row in pq.ParquetFile(path).read().to_pylist():
            if row.get("kind") != "post":
                continue
            day = normalize_date(row.get("source_at") or "")[:10]
            if not day:
                continue
            board = row["board"]
            # Only keyword boards carry a word; other boards are one series each.
            keyword = (row.get("uid") or "") if board.endswith("-search") else board
            if not keyword:
                continue
            key = (board, keyword)
            bucket = daily.setdefault(key, {}).setdefault(
                day,
                {"posts": 0, "likes_sum": 0, "engagement_sum": 0, "euphoria_posts": 0},
            )
            bucket["posts"] += 1
            bucket["likes_sum"] += int(row.get("likes") or 0)
            bucket["engagement_sum"] += int(row.get("likes") or 0) + int(
                row.get("comments") or 0
            ) + int(row.get("shares") or 0)
            if any(marker in (row.get("text") or "") for marker in EUPHORIA_MARKERS):
                bucket["euphoria_posts"] += 1
    return daily


def trading_days(prices: dict) -> list[str]:
    """Every day the market traded, taken from the price series we hold."""
    days: set[str] = set()
    for dates, _ in prices.values():
        days.update(dates)
    return sorted(days)


def shift_to_trading_day(day: str, calendar: list[str]) -> str:
    """The first trading day on or after the observation."""
    position = bisect_left(calendar, day)
    if position >= len(calendar):
        return day
    return calendar[position]


def shift_by_lag(day: str, lag: int, calendar: list[str]) -> str:
    """Move an observation forward by its publication lag in trading days."""
    position = bisect_left(calendar, day)
    position += lag
    if position >= len(calendar):
        return calendar[-1] if calendar else day
    return calendar[position]


def detect_peak(days: list[str], values: list[float]) -> str | None:
    """The day with the highest attention; the earliest one when tied."""
    if not values:
        return None
    best = max(values)
    return days[values.index(best)]


def forward_drawdown(dates: list[str], closes: list[float], after: str) -> dict | None:
    """The deepest drop from the close on `after` to any later close."""
    index = next((i for i, day in enumerate(dates) if day >= after), None)
    if index is None:
        return None
    reference = closes[index]
    tail = list(zip(dates[index:], closes[index:]))
    trough_date, trough_close = min(tail, key=lambda item: item[1])
    return {
        "reference_date": dates[index],
        "reference_close": reference,
        "trough_date": trough_date,
        "trough_close": trough_close,
        "drawdown": trough_close / reference - 1 if reference else None,
    }


def asset_for_keyword(keyword: str) -> str | None:
    """The price series that belongs to a social word."""
    if keyword in ASSETS:
        return keyword
    mapping = {"铜": "沪铜", "算力": "AI算力", "红利": "中证红利ETF", "银行": "银行ETF",
               "券商": "券商ETF", "地产": "地产ETF", "医药": "医药ETF", "白酒": "白酒ETF",
               "新能源车": "新能源车ETF", "半导体": "半导体ETF", "光伏": "光伏ETF",
               "机器人": "机器人ETF", "军工": "军工ETF", "有色": "有色ETF",
               "稀土": "稀土ETF", "纳指": "纳斯达克", "标普500": "标普500", "美债": "美债10年",
               "人民币": "美元人民币", "原油": "原油", "上证指数": "上证指数",
               "沪深300": "沪深300", "上证50": "上证50", "中证500": "中证500",
               "中证1000": "中证1000"}
    return mapping.get(keyword)


def build_rows(
    social: dict[tuple[str, str], dict[str, dict]],
    prices: dict,
    calendar: list[str],
) -> list[dict]:
    """One row per platform and word: the peak, and what the market did after."""
    rows = []
    for (board, keyword), days in sorted(social.items()):
        lag = PUBLISH_LAG.get(board, 0)
        observed = {
            shift_to_trading_day(day, calendar): values for day, values in days.items()
        }
        if lag:
            observed = {
                shift_by_lag(day, lag, calendar): values for day, values in observed.items()
            }
        ordered = sorted(observed)
        counts = [observed[day]["posts"] for day in ordered]
        peak_day = detect_peak(ordered, counts)
        asset = asset_for_keyword(keyword)
        series = prices.get(asset) if asset else None
        forward = None
        if series and peak_day:
            forward = forward_drawdown(series[0], series[1], peak_day)
        latest = observed[ordered[-1]] if ordered else {}
        rows.append(
            {
                "platform": board,
                "keyword": keyword,
                "asset": asset,
                "days": len(ordered),
                "first_day": ordered[0] if ordered else None,
                "last_day": ordered[-1] if ordered else None,
                "peak_day": peak_day,
                "peak_posts": max(counts) if counts else None,
                "latest_posts": latest.get("posts"),
                "latest_likes_sum": latest.get("likes_sum"),
                "latest_euphoria_ratio": (
                    latest["euphoria_posts"] / latest["posts"] if latest.get("posts") else None
                ),
                "publish_lag_days": lag,
                "forward_drawdown": forward["drawdown"] if forward else None,
                "forward_trough_date": forward["trough_date"] if forward else None,
            }
        )
    return rows


def main(argv: list[str] | None = None) -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Run social peak forward-drawdown backtest.")
    parser.add_argument("--end", default=None, help="Inclusive YYYY-MM-DD cutoff (default: rolling CST today)")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    prices = load_prices(refresh=args.refresh, end=args.end)
    calendar = trading_days(prices)
    (OUT / "trading-days.json").write_text(
        json.dumps(calendar, ensure_ascii=False), encoding="utf-8"
    )
    social = load_social_daily()
    rows = build_rows(social, prices, calendar)
    table = pa.Table.from_pylist(rows) if rows else pa.table({"platform": pa.string()})
    pq.write_table(table, OUT / "social_backtest.parquet", compression="snappy")
    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "calendar_days": len(calendar),
        "series": len(rows),
        "rows": rows,
    }
    (OUT / "social_backtest.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"series={len(rows)} calendar_days={len(calendar)}")
    for row in rows:
        print(
            f"  {row['platform']:28s} {row['keyword']:12s} asset={str(row['asset']):10s} "
            f"days={row['days']:3d} peak={row['peak_day']} "
            f"fwd_dd={row['forward_drawdown'] if row['forward_drawdown'] is None else format(row['forward_drawdown'], '.2%')}"
        )


if __name__ == "__main__":
    main()
