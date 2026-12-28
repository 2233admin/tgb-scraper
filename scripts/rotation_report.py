"""Measure the rotation: what rose, what fell, and where the money went.

The question is whether money that left one corner of the market showed up in
another, and whether the buyers of the winners are crowding in. Prices come
from the same cache the rest of the work uses; ETF share counts come from the
exchange and are published a day later, so they are read with that lag in mind.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from finance.market_data import ASSET_CLASS, OUT, load_prices, resolve_end

ROOT = Path(__file__).parent.parent
JUNE_END = "2026-06-30"
NAT_ETF = {
    "510300": "华泰柏瑞沪深300",
    "510310": "易方达沪深300",
    "510330": "华夏沪深300",
    "510050": "华夏上证50",
    "510500": "南方中证500",
    "588000": "华夏科创50",
}
FOCUS = {"600584": "长电科技", "601398": "工商银行"}


def window_stats(dates: list[str], closes: list[float]) -> dict:
    """June move, the high, and where the price sits now."""
    june_start = next((c for d, c in zip(dates, closes) if d >= "2026-06-01"), None)
    june_end_close = next((c for d, c in zip(dates, closes) if d > JUNE_END), None)
    june_end_close = next(
        (c for d, c in reversed(list(zip(dates, closes))) if d <= JUNE_END), june_end_close
    )
    high = max(closes)
    high_day = dates[closes.index(high)]
    last = closes[-1]
    return {
        "days": len(dates),
        "first_day": dates[0],
        "last_day": dates[-1],
        "june_return": june_end_close / june_start - 1 if june_start and june_end_close else None,
        "high": high,
        "high_day": high_day,
        "last_close": last,
        "from_high": last / high - 1,
        "since_june_end": last / june_end_close - 1 if june_end_close else None,
    }


def stock_series(code: str, start: str = "20260601", end: str | None = None) -> tuple[list[str], list[float]]:
    """Backward adjusted daily closes for one stock."""
    import akshare as ak

    effective_end = end if (end and "-" not in end) else resolve_end(end).replace("-", "")
    frame = ak.stock_zh_a_hist(
        symbol=code, period="daily", start_date=start, end_date=effective_end, adjust="hfq"
    )
    frame["日期"] = frame["日期"].astype(str)
    return list(frame["日期"]), list(frame["收盘"])


def etf_prices(code: str, start: str = "20260601", end: str | None = None) -> dict[str, float]:
    """Backward adjusted closes of an ETF, keyed by day."""
    import akshare as ak

    effective_end = end if (end and "-" not in end) else resolve_end(end).replace("-", "")
    frame = ak.fund_etf_hist_em(
        symbol=code, period="daily", start_date=start, end_date=effective_end, adjust="hfq"
    )
    frame["日期"] = frame["日期"].astype(str)
    return dict(zip(frame["日期"], frame["收盘"]))


def share_flows(days: list[str], codes: dict[str, str]) -> dict[str, dict]:
    """Exchange share counts per ETF, with the money they represent."""
    import akshare as ak

    series: dict[str, list[tuple[str, float]]] = {code: [] for code in codes}
    for day in days:
        try:
            frame = ak.fund_etf_scale_sse(date=day.replace("-", ""))
        except Exception:
            continue
        if "基金代码" not in frame.columns or "基金份额" not in frame.columns:
            continue
        frame["基金代码"] = frame["基金代码"].astype(str)
        for _, item in frame[frame["基金代码"].isin(codes)].iterrows():
            series[item["基金代码"]].append((day, float(item["基金份额"])))
    flows = {}
    for code, points in series.items():
        if len(points) < 2:
            continue
        points.sort()
        first_day, first_shares = points[0]
        last_day, last_shares = points[-1]
        flows[code] = {
            "name": codes[code],
            "first_day": first_day,
            "last_day": last_day,
            "first_shares": first_shares,
            "last_shares": last_shares,
            "share_change": last_shares - first_shares,
            "share_change_pct": last_shares / first_shares - 1,
            "observations": len(points),
        }
    return flows


def margin_trend(start: str = "2026-06-01", end: str | None = None) -> dict:
    """Margin balance and buying over the window."""
    import akshare as ak

    effective_end = resolve_end(end)
    frame = ak.stock_margin_account_info()
    frame["日期"] = frame["日期"].astype(str)
    frame = frame[(frame["日期"] >= start) & (frame["日期"] <= effective_end)]
    if frame.empty or "融资余额" not in frame.columns:
        return {}
    first, last = frame.iloc[0], frame.iloc[-1]
    return {
        "first_day": first["日期"],
        "last_day": last["日期"],
        "first_balance": float(first["融资余额"]),
        "last_balance": float(last["融资余额"]),
        "change_pct": float(last["融资余额"]) / float(first["融资余额"]) - 1,
    }


def main(argv: list[str] | None = None) -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Build sector rotation report.")
    parser.add_argument("--end", default=None, help="Inclusive YYYY-MM-DD cutoff (default: rolling CST today)")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args(argv)
    effective_end = resolve_end(args.end)
    OUT.mkdir(parents=True, exist_ok=True)
    prices = load_prices(refresh=args.refresh, end=effective_end)
    rows = []
    for code, name in FOCUS.items():
        dates, closes = stock_series(code, end=effective_end)
        stats = window_stats(dates, closes)
        rows.append({"asset": name, "code": code, "kind": "stock", **stats})
    for asset in ("科创50", "创业板指", "上证50", "沪深300"):
        dates, closes = prices[asset]
        rows.append(
            {
                "asset": asset,
                "code": asset,
                "kind": "index",
                "asset_class": ASSET_CLASS.get(asset),
                **window_stats(dates, closes),
            }
        )
    calendar = sorted({d for dates, _ in prices.values() for d in dates})
    flows = share_flows([d for d in calendar if "2026-06-01" <= d <= effective_end], NAT_ETF)
    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "end": effective_end,
        "prices": rows,
        "etf_share_flows": flows,
        "margin": margin_trend(end=effective_end),
    }
    (OUT / "rotation_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    pq.write_table(pa.Table.from_pylist(rows), OUT / "rotation_prices.parquet", compression="snappy")
    for row in rows:
        print(
            f"  {row['asset']:10s} 6月 {row['june_return']:+.2%} "
            f"高 {row['high']:.2f}@{row['high_day']} 现在 {row['last_close']:.2f} "
            f"距高 {row['from_high']:+.2%} 自6月末 {row['since_june_end']:+.2%}"
        )
    for code, flow in sorted(flows.items()):
        print(
            f"  {code} {flow['name']}: 份额 {flow['first_shares']:,.0f} -> {flow['last_shares']:,.0f} "
            f"({flow['share_change_pct']:+.2%})"
        )
    print("  两融:", report["margin"])


if __name__ == "__main__":
    main()
