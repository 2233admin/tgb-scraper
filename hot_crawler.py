"""A hot crawler that runs on the user's own machine and can be edited while it runs.

The crawler definitions live in one JSON file. Saving that file reloads the
definitions without restarting the process, so a new source or a changed
selector takes effect on the next request. Fetched rows land in a local store
and the HTTP API serves them in the shape the chart engine expects: a
KatanaViewChart datafeed asks for bars with a symbol, an interval and a limit.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).parent
CONFIG = ROOT / "crawlers.json"
STORE = ROOT / "data" / "hot"
BAR_SCHEMA = pa.schema(
    [
        ("symbol", pa.string()),
        ("date", pa.string()),
        ("open", pa.float64()),
        ("high", pa.float64()),
        ("low", pa.float64()),
        ("close", pa.float64()),
        ("volume", pa.float64()),
    ]
)


@dataclass(frozen=True)
class Crawler:
    """One configured crawler: an adapter plus its parameters."""

    id: str
    adapter: str
    params: dict = field(default_factory=dict)
    target: str = "bars"


def load_crawlers(path: Path = CONFIG) -> list[Crawler]:
    """Read the crawler definitions."""
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    crawlers = []
    for item in payload.get("crawlers", []):
        crawlers.append(
            Crawler(
                id=item["id"],
                adapter=item["adapter"],
                params=item.get("params", {}),
                target=item.get("target", "bars"),
            )
        )
    return crawlers


def write_crawlers(crawlers: list[Crawler], path: Path = CONFIG) -> None:
    """Write the crawler definitions back."""
    payload = {
        "crawlers": [
            {
                "id": crawler.id,
                "adapter": crawler.adapter,
                "params": crawler.params,
                "target": crawler.target,
            }
            for crawler in crawlers
        ]
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def akshare_etf_daily(params: dict) -> list[dict]:
    """Daily bars for an A-share ETF."""
    import akshare as ak

    frame = ak.fund_etf_hist_em(
        symbol=params["code"], period="daily",
        start_date=params.get("start_date", "19900101"),
        end_date=params.get("end_date", "20261231"),
        adjust=params.get("adjust", ""),
    )
    return _frame_to_bars(frame, params["symbol"], date_col="日期", close_col="收盘")


def akshare_index_daily(params: dict) -> list[dict]:
    """Daily bars for an A-share index."""
    import akshare as ak

    frame = ak.stock_zh_index_daily_em(symbol=params["symbol"])
    return _frame_to_bars(frame, params["symbol"], date_col="date", close_col="close")


def akshare_futures_daily(params: dict) -> list[dict]:
    """Daily bars for a futures main contract."""
    import akshare as ak

    frame = ak.futures_main_sina(
        symbol=params["symbol"], start_date=params.get("start_date", "20250101"),
        end_date=params.get("end_date", "20261231"),
    )
    return _frame_to_bars(frame, params["symbol"], date_col="日期", close_col="收盘价")


def _frame_to_bars(frame, symbol: str, date_col: str, close_col: str) -> list[dict]:
    """Normalise a price frame into the bar shape."""
    rows = []
    for _, item in frame.iterrows():
        day = str(item[date_col])[:10]
        close = float(item[close_col])
        open_price = float(item.get("开盘") or item.get("open") or close)
        high = float(item.get("最高") or item.get("high") or close)
        low = float(item.get("最低") or item.get("low") or close)
        volume = float(item.get("成交量") or item.get("volume") or 0)
        rows.append(
            {
                "symbol": symbol,
                "date": day,
                "open": open_price,
                "high": high,
                "low": low,
                "close": close,
                "volume": volume,
            }
        )
    return rows


ADAPTERS = {
    "akshare_etf_daily": akshare_etf_daily,
    "akshare_index_daily": akshare_index_daily,
    "akshare_futures_daily": akshare_futures_daily,
}


def store_path(target: str = "bars", store: Path = STORE) -> Path:
    """Where a target's rows live."""
    return store / f"{target}.parquet"


def save_bars(rows: list[dict], store: Path = STORE) -> Path:
    """Merge new bars into the local bar store."""
    target = store_path("bars", store)
    target.parent.mkdir(parents=True, exist_ok=True)
    existing = []
    if target.exists():
        existing = pq.ParquetFile(target).read().to_pylist()
    merged = {(row["symbol"], row["date"]): row for row in existing}
    for row in rows:
        merged[(row["symbol"], row["date"])] = row
    ordered = [merged[key] for key in sorted(merged)]
    temporary = target.with_suffix(".tmp")
    pq.write_table(pa.Table.from_pylist(ordered, schema=BAR_SCHEMA), temporary, compression="snappy")
    temporary.replace(target)
    return target


def load_bars(symbol: str = "", store: Path = STORE) -> list[dict]:
    """Stored bars, optionally for one symbol."""
    target = store_path("bars", store)
    if not target.exists():
        return []
    rows = pq.ParquetFile(target).read().to_pylist()
    if symbol:
        rows = [row for row in rows if row["symbol"] == symbol]
    return sorted(rows, key=lambda row: row["date"])


def run_crawler(crawler: Crawler, store: Path = STORE) -> dict:
    """Run one crawler and store what it returned."""
    adapter = ADAPTERS.get(crawler.adapter)
    if adapter is None:
        raise ValueError(f"unknown adapter: {crawler.adapter}")
    if crawler.target != "bars":
        raise ValueError(f"unsupported target: {crawler.target}")
    rows = adapter(crawler.params)
    save_bars(rows, store)
    return {"id": crawler.id, "rows": len(rows), "target": crawler.target}


class Registry:
    """The crawler definitions, reloaded from disk when the file changes."""

    def __init__(self, path: Path = CONFIG):
        self.path = path
        self._crawlers: list[Crawler] = []
        self._mtime = 0.0
        self._lock = threading.Lock()
        self.reload()

    def reload(self) -> bool:
        """Re-read the definitions when the file changed on disk."""
        mtime = self.path.stat().st_mtime if self.path.exists() else 0.0
        if mtime == self._mtime:
            return False
        with self._lock:
            self._crawlers = load_crawlers(self.path)
            self._mtime = mtime
        return True

    def crawlers(self) -> list[Crawler]:
        self.reload()
        with self._lock:
            return list(self._crawlers)

    def get(self, crawler_id: str) -> Crawler | None:
        return next((c for c in self.crawlers() if c.id == crawler_id), None)


def bars_payload(rows: list[dict], end: int | None = None, limit: int = 500) -> list[dict]:
    """Bars in the datafeed shape: Unix milliseconds, ascending time."""
    selected = [row for row in rows if not end or _epoch_ms(row["date"]) <= end]
    selected = selected[-limit:]
    return [
        {
            "time": _epoch_ms(row["date"]),
            "open": row["open"],
            "high": row["high"],
            "low": row["low"],
            "close": row["close"],
            "volume": row["volume"],
        }
        for row in selected
    ]


def _epoch_ms(day: str) -> int:
    from datetime import datetime, timezone

    moment = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(moment.timestamp() * 1000)


def make_handler(registry: Registry, store: Path = STORE):
    """Build the HTTP handler bound to a registry and a store."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):  # keep the console quiet
            return

        def _send(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 - http.server naming
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            if parsed.path == "/api/v1/datafeed":
                symbol = (query.get("symbol") or [""])[0]
                end = (query.get("end") or [None])[0]
                limit = int((query.get("limit") or ["500"])[0])
                rows = bars_payload(load_bars(symbol, store), int(end) if end else None, limit)
                self._send({"bars": rows, "count": len(rows)})
                return
            if parsed.path == "/api/v1/crawlers":
                self._send(
                    {
                        "crawlers": [
                            {
                                "id": crawler.id,
                                "adapter": crawler.adapter,
                                "params": crawler.params,
                                "target": crawler.target,
                            }
                            for crawler in registry.crawlers()
                        ],
                        "config": str(registry.path),
                    }
                )
                return
            if parsed.path == "/api/v1/health":
                self._send({"ok": True, "symbols": sorted({row["symbol"] for row in load_bars(store=store)})})
                return
            self._send({"error": "not found"}, status=404)

        def do_POST(self) -> None:  # noqa: N802 - http.server naming
            parsed = urlparse(self.path)
            crawler_id = parse_qs(parsed.query).get("id", [""])[0]
            crawler = registry.get(crawler_id)
            if crawler is None:
                self._send({"error": f"unknown crawler: {crawler_id}"}, status=404)
                return
            try:
                result = run_crawler(crawler, store)
            except Exception as exc:  # noqa: BLE001 - report the failure, keep serving
                self._send({"error": f"{type(exc).__name__}: {exc}"}, status=502)
                return
            self._send(result)

    return Handler


def serve(config: Path = CONFIG, store: Path = STORE, port: int = 8787) -> None:
    """Run the local crawler API until interrupted."""
    registry = Registry(config)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(registry, store))
    print(f"hot crawler on http://127.0.0.1:{port} config={config}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=str(CONFIG))
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--run", default="", help="run one crawler and exit")
    parser.add_argument("--run-all", action="store_true", help="run every crawler and exit")
    parser.add_argument("--list", action="store_true")
    arguments = parser.parse_args()
    config_path = Path(arguments.config)
    if arguments.list:
        print(json.dumps([c.__dict__ for c in load_crawlers(config_path)], ensure_ascii=False, indent=2))
    elif arguments.run:
        crawler = next((c for c in load_crawlers(config_path) if c.id == arguments.run), None)
        if crawler is None:
            raise SystemExit(f"unknown crawler: {arguments.run}")
        print(json.dumps(run_crawler(crawler), ensure_ascii=False))
    elif arguments.run_all:
        results = [run_crawler(crawler) for crawler in load_crawlers(config_path)]
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        serve(config_path, port=arguments.port)
