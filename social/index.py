"""Distil Xiaohongshu and Douyin feed snapshots into a retail-euphoria index.

The signal comes from what the recommendation feeds and hot lists show, not
from keyword search counts: for every day it records how much attention the
platform gives to market talk (share of finance posts, average engagement per
post), which asset dominates that talk, and where that sits against the price
path. Days that a policy or funding event distorted are flagged and excluded
from the index, so a state-driven rally is not read as retail euphoria.
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from finance.market_data import ASSET_CLASS, ASSET_TERMS, ASSETS, load_prices

ROOT = Path(__file__).parent.parent
OUT = ROOT / "data" / "index" / "social-asset"
START = "2026-01-01"

FEED_FOLDERS = {
    "xiaohongshu": "xiaohongshu",
    "douyin": "douyin",
}
SEARCH_FOLDERS = {
    "xiaohongshu_search": "xiaohongshu-search",
    "douyin_search": "douyin-search",
}

FINANCE_TERMS = (
    "A股", "港股", "美股", "股票", "股市", "大盘", "基金", "ETF", "指数", "涨停", "跌停",
    "黄金", "金价", "白银", "银价", "铜价", "原油", "期货", "港股通", "北向", "创业板",
    "科创", "恒生", "券商", "开户", "建仓", "加仓", "补仓", "持仓", "收益", "收益率",
    "牛市", "熊市", "回撤", "止盈", "止损", "定投", "理财", "私募", "主力", "庄家",
)

# Days the market moved on policy or state funding; their social data is not
# a clean read of retail behaviour.
MANUAL_OUTLIERS = (
    ("2026-11-26", "2026-11-29", "国务院常务会议与平准基金传闻下的国家队拉盘"),
)
EVENT_RETURN_THRESHOLD = 0.08


def parse_count(value) -> int:
    """Read a like or heat counter of any shape ('1184', '1.2万', '') as an int."""
    if value is None or value == "":
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    match = re.match(r"([0-9.]+)\s*([万亿]?)", text)
    if not match:
        return 0
    number = float(match.group(1))
    unit = match.group(2)
    if unit == "万":
        number *= 10_000
    elif unit == "亿":
        number *= 100_000_000
    return int(number)


def assign_asset(text: str, terms: dict[str, list[str]]) -> str | None:
    """Return the asset a post belongs to; the longest matching term wins."""
    best, best_len = None, 0
    for asset, keywords in terms.items():
        for keyword in keywords:
            if keyword in text and len(keyword) > best_len:
                best, best_len = asset, len(keyword)
    return best


def is_finance(text: str) -> bool:
    """True when a post or topic talks about markets."""
    return any(term in text for term in FINANCE_TERMS)


def zscore(values: list[float]) -> list[float | None]:
    """Standard score a series; too short or flat series score as unknown."""
    if len(values) < 3:
        return [None] * len(values)
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / len(values)
    spread = math.sqrt(variance)
    if spread == 0:
        return [None] * len(values)
    return [(value - mean) / spread for value in values]


def find_peaks(values: list[float]) -> list[int]:
    """Indices of strict local maxima."""
    return [
        index
        for index in range(1, len(values) - 1)
        if values[index] > values[index - 1] and values[index] > values[index + 1]
    ]


def max_drawdown(dates: list[str], closes: list[float]) -> dict:
    """Largest peak-to-trough drop of a price series."""
    peak_date = peak_close = trough_date = None
    worst = 0.0
    running_date = running_close = None
    for day, close in zip(dates, closes):
        if running_close is None or close > running_close:
            running_date, running_close = day, close
        drawdown = close / running_close - 1
        if drawdown < worst:
            worst, peak_date, peak_close, trough_date = drawdown, running_date, running_close, day
    return {
        "peak_date": peak_date,
        "peak_close": peak_close,
        "trough_date": trough_date,
        "drawdown": worst if peak_date else None,
    }


def forward_drawdown(dates: list[str], closes: list[float], after: str) -> dict | None:
    """Drawdown from the close at `after` to the lowest close that follows."""
    index = next((i for i, day in enumerate(dates) if day >= after), None)
    if index is None:
        return None
    reference = closes[index]
    trough_date, trough_close = min(
        list(zip(dates[index:], closes[index:])), key=lambda item: item[1]
    )
    return {
        "reference_date": dates[index],
        "reference_close": reference,
        "trough_date": trough_date,
        "trough_close": trough_close,
        "drawdown": trough_close / reference - 1 if reference else None,
    }


def outlier_days(dates: list[str], closes: list[float]) -> dict[str, str]:
    """Days that a policy or funding event distorted, with the reason."""
    flagged: dict[str, str] = {}
    for start, end, reason in MANUAL_OUTLIERS:
        for day in dates:
            if start <= day <= end:
                flagged[day] = reason
    for previous, current, previous_close, close in zip(
        dates, dates[1:], closes, closes[1:]
    ):
        if previous_close and abs(close / previous_close - 1) >= EVENT_RETURN_THRESHOLD:
            flagged.setdefault(
                current, f"指数单日波动 {close / previous_close - 1:+.1%}"
            )
    return flagged


def _posts_from_folder(root: Path, folder: str, platform: str) -> list[dict]:
    """Read one snapshot folder into flat post records."""
    base = root / "data" / "index" / folder
    if not base.exists():
        return []
    records: dict[tuple[str, str], dict] = {}
    for path in sorted(base.rglob("*.parquet")):
        for row in pq.ParquetFile(path).read().to_pylist():
            if platform == "xiaohongshu" or platform == "xiaohongshu_search":
                post_id = row.get("note_id")
                text = row.get("title") or ""
                engagement = parse_count(row.get("likes"))
            elif platform == "douyin":
                post_id = str(row.get("tag_id"))
                text = row.get("name") or ""
                engagement = parse_count(row.get("hot_value") or row.get("views"))
            else:
                post_id = row.get("url") or f"{row.get('keyword')}#{row.get('rank')}"
                text = row.get("desc") or ""
                engagement = parse_count(row.get("likes"))
            stamp = str(row.get("taken_at") or "")
            day = stamp[:10]
            if not post_id or not text or not re.match(r"\d{4}-\d{2}-\d{2}", day):
                continue
            key = (platform, str(post_id))
            record = records.setdefault(
                key,
                {
                    "platform": platform,
                    "post_id": str(post_id),
                    "text": text,
                    "days": set(),
                    "engagement": 0,
                },
            )
            record["days"].add(day)
            record["engagement"] = max(record["engagement"], engagement)
    posts = []
    for record in records.values():
        for day in sorted(record["days"]):
            posts.append(
                {
                    "platform": record["platform"],
                    "post_id": record["post_id"],
                    "text": record["text"],
                    "day": day,
                    "first_seen": min(record["days"]),
                    "engagement": record["engagement"],
                    "finance": is_finance(record["text"]),
                    "asset": assign_asset(record["text"], ASSET_TERMS),
                }
            )
    return posts


def load_posts(root: Path = ROOT) -> dict[str, list[dict]]:
    """Feed snapshots (the primary signal) and search snapshots (secondary)."""
    return {
        platform: _posts_from_folder(root, folder, platform)
        for platform, folder in {**FEED_FOLDERS, **SEARCH_FOLDERS}.items()
    }


def feed_daily(posts: list[dict]) -> dict[str, dict[str, dict]]:
    """Per platform and day: post volume, average engagement, finance share."""
    grouped: dict[tuple[str, str], dict[str, dict]] = {}
    for post in posts:
        bucket = grouped.setdefault((post["platform"], post["day"]), {})
        current = bucket.get(post["post_id"])
        if current is None or post["engagement"] > current["engagement"]:
            bucket[post["post_id"]] = post
    daily: dict[str, dict[str, dict]] = {}
    for (platform, day), bucket in grouped.items():
        engagements = [post["engagement"] for post in bucket.values() if post["engagement"] > 0]
        finance = [post for post in bucket.values() if post["finance"]]
        finance_engagements = [
            post["engagement"] for post in finance if post["engagement"] > 0
        ]
        average = sum(engagements) / len(engagements) if engagements else 0.0
        finance_average = (
            sum(finance_engagements) / len(finance_engagements) if finance_engagements else 0.0
        )
        sorted_engagements = sorted(engagements)
        daily.setdefault(platform, {})[day] = {
            "posts": len(bucket),
            "posts_with_engagement": len(engagements),
            "engagement_total": sum(engagements),
            "engagement_avg": average,
            "engagement_median": (
                sorted_engagements[len(sorted_engagements) // 2] if sorted_engagements else 0
            ),
            "finance_posts": len(finance),
            "finance_share": len(finance) / len(bucket) if bucket else 0.0,
            "finance_engagement_avg": finance_average,
            "relative_engagement": finance_average / average if average else None,
        }
    return daily


def asset_daily(posts: list[dict]) -> dict[str, dict[str, dict[str, dict]]]:
    """Per platform, asset and day: how much of the feed talks about it."""
    grouped: dict[tuple[str, str, str], dict[str, dict]] = {}
    for post in posts:
        if post["asset"] is None:
            continue
        bucket = grouped.setdefault((post["platform"], post["asset"], post["day"]), {})
        current = bucket.get(post["post_id"])
        if current is None or post["engagement"] > current["engagement"]:
            bucket[post["post_id"]] = post
    daily: dict[str, dict[str, dict[str, dict]]] = {}
    for (platform, asset, day), bucket in grouped.items():
        engagements = [post["engagement"] for post in bucket.values() if post["engagement"] > 0]
        daily.setdefault(platform, {}).setdefault(asset, {})[day] = {
            "posts": len(bucket),
            "engagement_total": sum(engagements),
            "engagement_avg": sum(engagements) / len(engagements) if engagements else 0.0,
        }
    return daily


def build_platform_index(
    daily: dict[str, dict[str, dict]], outliers: dict[str, str]
) -> list[dict]:
    """One row per platform day: relative engagement, its z-score and peaks."""
    rows = []
    for platform, days in daily.items():
        ordered = sorted(days)
        clean = [day for day in ordered if day not in outliers]
        scores = zscore(
            [days[day]["relative_engagement"] or 0.0 for day in clean]
        )
        score_by_day = dict(zip(clean, scores))
        values = [days[day]["relative_engagement"] or 0.0 for day in clean]
        peaks = find_peaks(values)
        peak_day = clean[peaks[0]] if peaks else None
        for day in ordered:
            values_row = days[day]
            rows.append(
                {
                    "platform": platform,
                    "day": day,
                    "outlier": day in outliers,
                    "outlier_reason": outliers.get(day),
                    "posts": values_row["posts"],
                    "engagement_avg": values_row["engagement_avg"],
                    "engagement_median": values_row["engagement_median"],
                    "finance_posts": values_row["finance_posts"],
                    "finance_share": values_row["finance_share"],
                    "finance_engagement_avg": values_row["finance_engagement_avg"],
                    "relative_engagement": values_row["relative_engagement"],
                    "relative_engagement_z": score_by_day.get(day),
                    "clean_days": len(clean),
                    "peak_day": peak_day,
                }
            )
    rows.sort(key=lambda row: (row["platform"], row["day"]))
    return rows


def build_asset_signal(
    daily: dict[str, dict[str, dict]],
    prices: dict[str, tuple | None],
    outliers: dict[str, str] | None = None,
) -> list[dict]:
    """One row per asset and platform: feed heat, its peak, and the price facts.

    Every asset in the registry gets a row, so an asset nobody talks about yet
    still shows its price path and the day its social heat would have to beat.
    """
    outliers = outliers or {}
    rows = []
    for platform, assets in daily.items():
        for asset in ASSETS:
            days = assets.get(asset, {})
            ordered = sorted(days)
            latest = days[ordered[-1]] if ordered else None
            counts = [days[day]["posts"] for day in ordered]
            peaks = find_peaks(counts)
            peak_day = ordered[peaks[0]] if peaks else None
            series = prices.get(asset)
            price_facts = {
                "price_peak_date": None,
                "price_peak_close": None,
                "price_trough_date": None,
                "price_max_drawdown": None,
                "price_drawdown_from_high": None,
                "price_drawdown_before_outlier": None,
                "price_last_close": None,
                "price_series_start": None,
                "price_series_end": None,
            }
            forward = None
            if series:
                price_dates, price_closes = series
                facts = max_drawdown(price_dates, price_closes)
                highest = max(price_closes)
                clean_closes = [
                    close for day, close in zip(price_dates, price_closes) if day not in outliers
                ]
                before = (
                    clean_closes[-1] / highest - 1
                    if clean_closes and max(price_closes) in clean_closes
                    else None
                )
                price_facts = {
                    "price_peak_date": facts["peak_date"],
                    "price_peak_close": facts["peak_close"],
                    "price_trough_date": facts["trough_date"],
                    "price_max_drawdown": facts["drawdown"],
                    "price_drawdown_from_high": price_closes[-1] / highest - 1,
                    "price_drawdown_before_outlier": before,
                    "price_last_close": price_closes[-1],
                    "price_series_start": price_dates[0],
                    "price_series_end": price_dates[-1],
                }
                if peak_day:
                    forward = forward_drawdown(price_dates, price_closes, peak_day)
            rows.append(
                {
                    "platform": platform,
                    "asset": asset,
                    "asset_class": ASSET_CLASS[asset],
                    "day": ordered[-1] if ordered else None,
                    "feed_days": len(ordered),
                    "posts": latest["posts"] if latest else 0,
                    "engagement_avg": latest["engagement_avg"] if latest else 0.0,
                    "engagement_total": latest["engagement_total"] if latest else 0,
                    "peak_day": peak_day,
                    "peak_posts": counts[peaks[0]] if peaks else None,
                    "forward_drawdown": forward["drawdown"] if forward else None,
                    "forward_trough_date": forward["trough_date"] if forward else None,
                    **price_facts,
                }
            )
    rows.sort(key=lambda row: (row["platform"], row["asset_class"], row["asset"]))
    return rows


def class_summary(asset_rows: list[dict]) -> list[dict]:
    """Per asset class: how many assets peaked together and how deep the drop was."""
    summary = []
    classes = sorted({row["asset_class"] for row in asset_rows})
    for name in classes:
        rows = [row for row in asset_rows if row["asset_class"] == name]
        peak_dates = sorted({row["price_peak_date"] for row in rows if row["price_peak_date"]})
        drawdowns = [
            row["price_max_drawdown"] for row in rows if row["price_max_drawdown"] is not None
        ]
        summary.append(
            {
                "asset_class": name,
                "assets": len(rows),
                "priced_assets": len(drawdowns),
                "peak_dates": peak_dates,
                "median_max_drawdown": (
                    sorted(drawdowns)[len(drawdowns) // 2] if drawdowns else None
                ),
                "worst_max_drawdown": min(drawdowns) if drawdowns else None,
            }
        )
    return summary


def main(argv: list[str] | None = None) -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Build social asset index.")
    parser.add_argument("--end", default=None, help="Inclusive YYYY-MM-DD cutoff (default: rolling CST today)")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    posts = load_posts()
    prices = load_prices(refresh=args.refresh, end=args.end)
    index_dates, index_closes = prices.get("创业板指", ([], []))
    outliers = outlier_days(index_dates, index_closes)

    feed_rows = []
    for platform, rows in posts.items():
        feed_rows.extend(build_platform_index(feed_daily(rows), outliers))
    asset_rows = build_asset_signal(asset_daily(posts["xiaohongshu"] + posts["douyin"]), prices, outliers)

    pq.write_table(
        pa.Table.from_pylist(feed_rows), OUT / "feed_daily.parquet", compression="snappy"
    )
    pq.write_table(
        pa.Table.from_pylist(asset_rows), OUT / "asset_signal.parquet", compression="snappy"
    )
    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "posts": {platform: len(rows) for platform, rows in posts.items()},
        "coverage_days": sorted(
            {post["day"] for rows in posts.values() for post in rows}
        ),
        "assets_registered": len(ASSETS),
        "assets_priced": len(prices),
        "outliers": outliers,
        "classes": class_summary(
            [row for row in asset_rows if row["platform"] == "xiaohongshu"]
        ),
        "feed_daily": feed_rows,
        "assets": asset_rows,
    }
    (OUT / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
