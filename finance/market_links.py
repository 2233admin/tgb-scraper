"""How much of a domestic move came from the outside.

Every domestic asset's daily return is correlated with the market drivers that
trade elsewhere: the US session that closed before the Chinese open, the dollar
index, the yuan, the oil price and the US ten year yield. The table says which
driver explains which part of the day's move.
"""

from __future__ import annotations

import json
from bisect import bisect_left
from datetime import datetime

import pyarrow as pa
import pyarrow.parquet as pq

from finance.market_data import ASSETS, DOMESTIC_CLASSES, EXTERNAL_DRIVERS, OUT, load_prices


def returns(dates: list[str], closes: list[float]) -> dict[str, float]:
    """Daily returns keyed by date; the first observation has no return."""
    series = {}
    for index in range(1, len(dates)):
        previous_close = closes[index - 1]
        if previous_close:
            series[dates[index]] = closes[index] / previous_close - 1
    return series


def align(
    driver: dict[str, float], target_dates: list[str], lag: int
) -> dict[str, float]:
    """Match a driver to the target days.

    Lag 0 uses the driver value of the same day, falling back to the last one
    before it. Lag 1 uses the driver value of the session that closed before the
    target day, which is what a Chinese session can actually react to.
    """
    driver_dates = sorted(driver)
    aligned = {}
    for day in target_dates:
        if lag == 0 and day in driver:
            aligned[day] = driver[day]
            continue
        position = bisect_left(driver_dates, day) - 1
        if position < 0:
            continue
        aligned[day] = driver[driver_dates[position]]
    return aligned


def pearson(xs: list[float], ys: list[float]) -> float | None:
    """Correlation of two equal length samples."""
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    covariance = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    variance_x = sum((x - mean_x) ** 2 for x in xs)
    variance_y = sum((y - mean_y) ** 2 for y in ys)
    if variance_x <= 0 or variance_y <= 0:
        return None
    return covariance / (variance_x ** 0.5 * variance_y ** 0.5)


def link_table(prices: dict) -> list[dict]:
    """Correlate every domestic asset with every driver that has a series."""
    driver_returns = {
        name: returns(*prices[name]) for name in EXTERNAL_DRIVERS if name in prices
    }
    rows = []
    for asset, (asset_class, _, _) in ASSETS.items():
        if asset_class not in DOMESTIC_CLASSES or asset not in prices:
            continue
        dates, closes = prices[asset]
        asset_returns = returns(dates, closes)
        for driver, lag in EXTERNAL_DRIVERS.items():
            if driver not in driver_returns or driver == asset:
                continue
            aligned = align(driver_returns[driver], sorted(asset_returns), lag)
            days = [day for day in sorted(asset_returns) if day in aligned]
            if len(days) < 30:
                continue
            correlation = pearson(
                [asset_returns[day] for day in days],
                [aligned[day] for day in days],
            )
            if correlation is None:
                continue
            rows.append(
                {
                    "asset": asset,
                    "asset_class": asset_class,
                    "driver": driver,
                    "lag": lag,
                    "correlation": correlation,
                    "r_squared": correlation ** 2,
                    "observations": len(days),
                    "first_day": days[0],
                    "last_day": days[-1],
                }
            )
    rows.sort(key=lambda row: (row["asset"], -abs(row["correlation"])))
    return rows


def strongest(rows: list[dict]) -> list[dict]:
    """For each asset, the driver that explains the most of its moves."""
    best: dict[str, dict] = {}
    for row in rows:
        current = best.get(row["asset"])
        if current is None or abs(row["correlation"]) > abs(current["correlation"]):
            best[row["asset"]] = row
    return [
        {
            "asset": asset,
            "asset_class": row["asset_class"],
            "strongest_driver": row["driver"],
            "lag": row["lag"],
            "correlation": row["correlation"],
            "r_squared": row["r_squared"],
            "observations": row["observations"],
        }
        for asset, row in sorted(best.items())
    ]


def main(argv: list[str] | None = None) -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Build cross-market lag correlation links.")
    parser.add_argument("--end", default=None, help="Inclusive YYYY-MM-DD cutoff (default: rolling CST today)")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    prices = load_prices(refresh=args.refresh, end=args.end)
    rows = link_table(prices)
    top = strongest(rows)
    pq.write_table(
        pa.Table.from_pylist(rows), OUT / "market_links.parquet", compression="snappy"
    )
    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "drivers": {name: lag for name, lag in EXTERNAL_DRIVERS.items() if name in prices},
        "links": len(rows),
        "strongest": top,
    }
    (OUT / "market_links.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
