"""Price series for every asset the social index tracks.

One registry holds the asset, its class, the words that name it in social
posts, and where its daily closes come from. The loader caches what it fetched
to a parquet file, so the network is touched once per asset and reruns are
offline.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone
from math import isfinite
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).parent.parent
OUT = ROOT / "data" / "index" / "social-asset"
CACHE = OUT / "prices.parquet"
START = "2026-01-01"
END: str | None = None  # None = rolling CST today; pin YYYY-MM-DD for historical reproduction
CN = timezone(timedelta(hours=8))
FAILURES = OUT / "failures.json"


def resolve_end(end: str | None = None) -> str:
    """Effective inclusive upper date bound (YYYY-MM-DD, CST): arg > module END > env > today."""
    candidate = end if end is not None else (END if END is not None else os.environ.get("MARKET_DATA_END", "").strip())
    if candidate:
        parsed = date.fromisoformat(candidate).isoformat()
        if parsed != candidate:
            raise ValueError(f"invalid ISO date: {candidate!r}")
        return parsed
    return datetime.now(CN).date().isoformat()
MAX_CONSECUTIVE_FAILURES = 3
QUARANTINE_SECONDS = 3 * 86400
RATE_LIMIT_PAUSE_SECONDS = 60
FETCH_INTERVAL_SECONDS = 2

ASSETS = {
    "黄金": ("贵金属", ["黄金", "金价"], ("futures", "AU0")),
    "白银": ("贵金属", ["白银", "银价"], ("futures", "AG0")),
    "黄金股": ("贵金属", ["黄金股", "黄金股票"], ("etf", "517400")),
    "黄金ETF": ("贵金属", ["黄金ETF"], ("etf", "518880")),
    "白银LOF": ("贵金属", ["白银基金"], ("etf", "161226")),
    "沪铜": ("工业金属", ["沪铜", "铜价", "有色"], ("futures", "CU0")),
    "沪铝": ("工业金属", ["沪铝", "铝价"], ("futures", "AL0")),
    "沪锌": ("工业金属", ["沪锌", "锌价"], ("futures", "ZN0")),
    "沪镍": ("工业金属", ["沪镍", "镍价"], ("futures", "NI0")),
    "沪锡": ("工业金属", ["沪锡", "锡价"], ("futures", "SN0")),
    "有色ETF": ("工业金属", ["有色ETF", "有色金属ETF"], ("etf", "512400")),
    "稀土ETF": ("工业金属", ["稀土ETF", "稀土"], ("etf", "516780")),
    "原油": ("能源", ["原油", "油价", "布伦特"], ("futures", "SC0")),
    "燃料油": ("能源", ["燃料油", "燃油"], ("futures", "FU0")),
    "沥青": ("能源", ["沥青"], ("futures", "BU0")),
    "煤炭ETF": ("能源", ["煤炭ETF", "煤炭"], ("etf", "515220")),
    "豆粕": ("农产品", ["豆粕"], ("futures", "M0")),
    "玉米": ("农产品", ["玉米"], ("futures", "C0")),
    "棉花": ("农产品", ["棉花"], ("futures", "CF0")),
    "白糖": ("农产品", ["白糖", "糖价"], ("futures", "SR0")),
    "上证指数": ("宽基指数", ["上证指数", "上证", "大盘"], ("index", "sh000001")),
    "深证成指": ("宽基指数", ["深证成指", "深成指"], ("index", "sz399001")),
    "沪深300": ("宽基指数", ["沪深300"], ("index", "sh000300")),
    "中证500": ("宽基指数", ["中证500"], ("index", "sh000905")),
    "中证1000": ("宽基指数", ["中证1000"], ("index", "sh000852")),
    "上证50": ("宽基指数", ["上证50"], ("index", "sh000016")),
    "创业板指": ("宽基指数", ["创业板指", "创业板"], ("index", "sz399006")),
    "科创50": ("宽基指数", ["科创50", "科创板"], ("index", "sh000688")),
    "半导体ETF": ("科技成长", ["半导体ETF", "半导体"], ("etf", "512760")),
    "芯片ETF": ("科技成长", ["芯片ETF"], ("etf", "159995")),
    "AI算力": ("科技成长", ["算力", "光模块", "AI芯片"], ("etf", "158057")),
    "通信ETF": ("科技成长", ["通信ETF", "5G"], ("etf", "515880")),
    "机器人ETF": ("科技成长", ["机器人ETF", "人形机器人"], ("etf", "562500")),
    "科创100": ("科技成长", ["科创100"], ("etf", "588790")),
    "恒生指数": ("港股", ["恒生指数", "港股"], ("hk_index", "HSI")),
    "恒生科技": ("港股", ["恒生科技", "港股科技"], ("hk_index", "HSTECH")),
    "恒生互联网": ("港股", ["恒生互联网", "中概"], ("etf", "513330")),
    "纳斯达克": ("海外指数", ["纳斯达克", "纳指", "美股科技"], ("us_index", ".IXIC")),
    "标普500": ("海外指数", ["标普500", "美股"], ("us_index", ".INX")),
    "道琼斯": ("海外指数", ["道琼斯"], ("us_index", ".DJI")),
    "费城半导体": ("海外指数", ["费城半导体", "美股半导体"], ("us_index", ".SOX")),
    "日经225": ("海外指数", ["日经"], ("global_index", "日经225")),
    "法国CAC40": ("海外指数", ["法国CAC40", "欧洲股市"], ("global_index", "法国CAC40")),
    "英国富时100": ("海外指数", ["英国富时100", "富时"], ("global_index", "英国富时100")),
    "美元指数": ("全球宏观", ["美元指数", "美元"], ("global_index", "美元指数")),
    "美元人民币": ("全球宏观", ["人民币汇率", "人民币", "汇率"], ("fx", "美元")),
    "美债10年": ("全球宏观", ["美债", "美债收益率"], ("us_rate", "美国国债收益率10年")),
    "WTI原油": ("全球宏观", ["WTI", "美原油"], ("foreign_futures", "CL")),
    "布伦特原油": ("全球宏观", ["布伦特"], ("foreign_futures", "OIL")),
}

# Drivers that lead a Chinese session by one trading day.
EXTERNAL_DRIVERS = {
    "纳斯达克": 1,
    "标普500": 1,
    "费城半导体": 1,
    "WTI原油": 1,
    "美元指数": 0,
    "美元人民币": 0,
    "美债10年": 0,
}
DOMESTIC_CLASSES = ("宽基指数", "科技成长", "消费医药", "金融地产", "工业金属", "贵金属", "能源", "农产品")

# Series the Federal Reserve Bank of St. Louis publishes for free.
FRED_SERIES = {
    "DGS10": ("美债10年", "利率", ["美债10年"]),
    "DGS2": ("美债2年", "利率", ["美债2年"]),
    "T10Y2Y": ("美债期限利差", "利率", ["期限利差"]),
    "DFII10": ("美债10年实际利率", "利率", ["实际利率"]),
    "T5YIE": ("5年通胀预期", "利率", ["通胀预期"]),
    "BAMLC0A0CM": ("投资级信用利差", "利率", ["信用利差"]),
    "BAMLH0A0HYM2": ("高收益信用利差", "利率", ["高收益利差"]),
    "WALCL": ("美联储总资产", "央行", ["美联储资产"]),
    "ECBASSETSW": ("欧央行总资产", "央行", ["欧央行资产"]),
    "JPNASSETS": ("日本央行总资产", "央行", ["日本央行资产"]),
    "GFDEBTN": ("联邦债务总额", "央行", ["联邦债务"]),
    "CPIAUCSL": ("美国CPI", "宏观", ["美国CPI"]),
    "PCEPI": ("美国核心物价指数", "宏观", ["美国PCE"]),
    "UNRATE": ("美国失业率", "宏观", ["美国失业率"]),
    "PAYEMS": ("美国非农就业", "宏观", ["美国非农"]),
    "RSAFS": ("美国零售销售", "宏观", ["美国零售"]),
    "VIXCLS": ("标普波动率", "波动", ["VIX", "标普波动率"]),
    "OVXCLS": ("原油波动率", "波动", ["OVX"]),
    "GVZCLS": ("黄金波动率", "波动", ["GVZ"]),
    "DTWEXBGS": ("广义美元指数", "汇率", ["广义美元"]),
    "DCOILWTICO": ("WTI原油", "商品", ["WTI"]),
}

for _series_id, (_name, _class, _terms) in FRED_SERIES.items():
    if _name in ASSETS:  # keep the source we already track for this asset
        continue
    ASSETS[_name] = (_class, _terms, ("fred", _series_id))

ASSET_TERMS = {name: spec[1] for name, spec in ASSETS.items()}
ASSET_CLASS = {name: spec[0] for name, spec in ASSETS.items()}


def fred_api_key() -> str:
    """The FRED key: environment first, then a local file under data/."""
    key = os.environ.get("FRED_API_KEY", "").strip()
    if key:
        return key
    path = ROOT / "data" / "fred_api_key.txt"
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    raise RuntimeError("no FRED key: set FRED_API_KEY or write data/fred_api_key.txt")


def _fred_frame(series_id: str, *, start: str = START, end: str | None = None):
    """Daily observations of one FRED series."""
    import httpx
    import pandas as pd

    effective_end = resolve_end(end)
    response = httpx.get(
        "https://api.stlouisfed.org/fred/series/observations",
        params={
            "series_id": series_id,
            "api_key": fred_api_key(),
            "file_type": "json",
            "observation_start": start,
            "observation_end": effective_end,
            "sort_order": "asc",
        },
        timeout=30,
    )
    response.raise_for_status()
    observations = response.json().get("observations") or []
    rows = [
        {"observation_date": item["date"], "value": float(item["value"])}
        for item in observations
        if item.get("value") not in (None, "", ".")
    ]
    return pd.DataFrame(rows, columns=["observation_date", "value"])


def _readers(*, start: str = START, end: str | None = None):
    """Per kind: a factory that takes a symbol and returns a zero argument reader."""
    import akshare as ak

    compact_end = lambda: resolve_end(end).replace("-", "")

    return {
        "futures": (
            lambda symbol: lambda: ak.futures_main_sina(
                symbol=symbol, start_date="20250101", end_date=compact_end()
            ),
            "日期",
            "收盘价",
            "sina_futures",
        ),
        "etf": (
            lambda symbol: lambda: ak.fund_etf_hist_em(
                symbol=symbol, period="daily", start_date="20250101", end_date=compact_end(),
                adjust="hfq",
            ),
            "日期",
            "收盘",
            "eastmoney_etf_hfq",
        ),
        "index": (
            lambda symbol: lambda: ak.stock_zh_index_daily_em(symbol=symbol),
            "date",
            "close",
            "eastmoney_index",
        ),
        "hk_index": (
            lambda symbol: lambda: ak.stock_hk_index_daily_sina(symbol=symbol),
            "date",
            "close",
            "sina_hk_index",
        ),
        "us_index": (
            lambda symbol: lambda: ak.index_us_stock_sina(symbol=symbol),
            "date",
            "close",
            "sina_us_index",
        ),
        "global_index": (
            lambda symbol: lambda: ak.index_global_hist_em(symbol=symbol),
            "日期",
            "最新价",
            "eastmoney_global",
        ),
        "foreign_futures": (
            lambda symbol: lambda: ak.futures_foreign_hist(symbol=symbol),
            "date",
            "close",
            "sina_foreign_futures",
        ),
        "fx": (
            lambda symbol: lambda: ak.currency_boc_sina(
                symbol=symbol, start_date=start.replace("-", ""), end_date=compact_end()
            ),
            "日期",
            "央行中间价",
            "boc_fx",
        ),
        "us_rate": (
            lambda column: lambda: ak.bond_zh_us_rate(start_date=start.replace("-", "")),
            "日期",
            "",
            "ak_bond_us_rate",
        ),
        "fred": (
            lambda series: lambda: _fred_frame(series, start=start, end=end),
            "observation_date",
            "value",
            "fred",
        ),
    }


def price_sources(*, start: str = START, end: str | None = None) -> dict:
    """A reader plus its column names for every registered asset."""
    readers = _readers(start=start, end=end)
    sources = {}
    for asset, (_, _, spec) in ASSETS.items():
        kind, symbol = spec
        reader, date_col, close_col, source = readers[kind]
        if kind == "us_rate":
            close_col = symbol
        sources[asset] = (reader(symbol), date_col, close_col, source)
    return sources


def valid_close(asset: str, day: str, close: float | None, *, start: str = START, end: str | None = None) -> bool:
    effective_end = resolve_end(end)
    if close is None or not isfinite(close) or not start <= day <= effective_end:
        return False
    asset_class, _, (kind, _) = ASSETS[asset]
    if close <= 0 and asset_class != "利率" and kind != "us_rate":
        return False
    try:
        return date.fromisoformat(day).isoformat() == day
    except ValueError:
        return False


def load_failures(path=None):
    """Consecutive per-asset fetch failures, used to quarantine flapping hosts."""
    if path is None:
        path = FAILURES
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_failures(failures, path=None):
    if path is None:
        path = FAILURES
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(failures, ensure_ascii=False), encoding="utf-8")


def load_prices(
    cache: Path = CACHE,
    refresh: bool = False,
    *,
    start: str = START,
    end: str | None = None,
) -> dict:
    """Daily closes per asset, cached on disk so the network is touched rarely.

    A source that fails is skipped and reported, and the rows already cached for
    it are kept: a flaky host must never cost us the history we have.
    """
    grouped: dict[str, dict[str, float]] = {}
    effective_end = resolve_end(end)
    cache_ceiling = max(effective_end, resolve_end(None))
    try:
        sources = price_sources(start=start, end=effective_end)
    except TypeError:
        sources = price_sources()
    labels = {asset: source for asset, (_, _, _, source) in sources.items()}
    if cache.exists():
        with pq.ParquetFile(cache) as parquet:
            for row in parquet.read().to_pylist():
                asset = row["asset"]
                if asset not in ASSETS or (asset in sources and row.get("source") != labels[asset]):
                    continue
                if valid_close(asset, row["date"], row["close"], start=start, end=cache_ceiling):
                    grouped.setdefault(asset, {})[row["date"]] = row["close"]
                    labels[asset] = row.get("source")
    failures = load_failures()
    now = time.time()
    changed = False
    for asset in sources:
        if not refresh and asset in grouped:
            continue
        rec = failures.get(asset, {})
        if rec.get("fails", 0) >= MAX_CONSECUTIVE_FAILURES and now - rec.get("last", 0) < QUARANTINE_SECONDS:
            print(f"{asset} quarantined after {rec['fails']} consecutive failures, skip this round", flush=True)
            continue
        # 东方财富 push2 会对高频连调限流：每次抓取前让一让。
        time.sleep(FETCH_INTERVAL_SECONDS)
        reader, date_col, close_col, source = sources[asset]
        frame = None
        for _ in range(2):
            try:
                frame = reader()
                break
            except Exception as exc:  # a single flaky source must not kill the run
                msg = f"{type(exc).__name__}: {exc}"
                print(f"{asset} price fetch failed ({msg[:120]})", flush=True)
                if "429" in msg or "rate-limit" in msg.lower() or "ratelimit" in msg.lower() or "限流" in msg:
                    print(f"{asset}: rate limited, pause {RATE_LIMIT_PAUSE_SECONDS}s then move on (no retry)", flush=True)
                    time.sleep(RATE_LIMIT_PAUSE_SECONDS)
                    break
        if frame is None:
            failures[asset] = {"fails": rec.get("fails", 0) + 1, "last": time.time()}
            continue
        failures.pop(asset, None)
        actual_close = close_col if close_col in frame.columns else None
        if actual_close is None:
            for candidate in ("close", "latest", "收盘", "收盘价", "最新价"):
                if candidate in frame.columns:
                    actual_close = candidate
                    break
        if date_col not in frame.columns or actual_close is None:
            print(f"{asset} price frame has no date or close column", flush=True)
            continue
        fresh = {}
        for raw_day, raw_close in frame[[date_col, actual_close]].itertuples(index=False, name=None):
            if isinstance(raw_close, bool) or (isinstance(raw_close, str) and "_" in raw_close):
                continue
            try:
                day = datetime.fromisoformat(str(raw_day)).date().isoformat()
                close = float(raw_close)
            except (TypeError, ValueError, OverflowError):
                continue
            if valid_close(asset, day, close, start=start, end=effective_end):
                fresh[day] = close
        if not fresh:
            print(f"{asset} price frame has no usable observations", flush=True)
            continue
        grouped.setdefault(asset, {}).update(fresh)
        changed = True
    if changed:
        table = [
            {"asset": asset, "date": day, "close": close, "source": labels[asset]}
            for asset, points in grouped.items()
            for day, close in sorted(points.items())
        ]
        cache.parent.mkdir(parents=True, exist_ok=True)
        # 并发 render_argv→last_trading_day 会同时走到这里：tmp 按线程隔离，replace 原子生效，后写覆盖，内容等价。
        temporary = cache.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            pq.write_table(pa.Table.from_pylist(table), temporary, compression="snappy")
            temporary.replace(cache)
        finally:
            temporary.unlink(missing_ok=True)
    save_failures(failures)
    prices = {}
    for asset, points in grouped.items():
        days = sorted(d for d in points if start <= d <= effective_end)
        if not days:
            continue
        prices[asset] = (days, [points[day] for day in days])
    return prices


def main(argv: list[str] | None = None) -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Refresh or inspect market price cache.")
    parser.add_argument("--cache", type=Path, default=CACHE)
    parser.add_argument("--start", default=START)
    parser.add_argument("--end", default=None, help="Inclusive YYYY-MM-DD cutoff (default: rolling CST today)")
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args(argv)
    prices = load_prices(cache=args.cache, refresh=args.refresh, start=args.start, end=args.end)
    latest = max((days[-1] for days, _ in prices.values() if days), default=None)
    print(f"assets={len(prices)} end={resolve_end(args.end)} latest_obs={latest}")


if __name__ == "__main__":
    main()
