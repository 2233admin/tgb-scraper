import json

import pytest

import hot_crawler as hot


def write_config(path, crawlers):
    path.write_text(
        json.dumps({"crawlers": crawlers}, ensure_ascii=False), encoding="utf-8"
    )


def test_load_crawlers_reads_definitions(tmp_path):
    path = tmp_path / "crawlers.json"
    write_config(path, [{"id": "etf", "adapter": "akshare_etf_daily",
                         "params": {"code": "510300"}, "target": "bars"}])
    crawlers = hot.load_crawlers(path)
    assert len(crawlers) == 1
    assert crawlers[0].id == "etf"
    assert crawlers[0].params["code"] == "510300"
    assert crawlers[0].target == "bars"


def test_load_crawlers_of_missing_file_is_empty(tmp_path):
    assert hot.load_crawlers(tmp_path / "nope.json") == []


def test_write_crawlers_round_trips(tmp_path):
    path = tmp_path / "crawlers.json"
    hot.write_crawlers([hot.Crawler(id="a", adapter="x", params={"k": 1})], path)
    assert hot.load_crawlers(path)[0].params == {"k": 1}


def test_registry_reloads_when_the_file_changes(tmp_path):
    path = tmp_path / "crawlers.json"
    write_config(path, [{"id": "a", "adapter": "x"}])
    registry = hot.Registry(path)
    assert [c.id for c in registry.crawlers()] == ["a"]
    write_config(path, [{"id": "a", "adapter": "x"}, {"id": "b", "adapter": "y"}])
    import os
    import time

    stamp = time.time() + 1
    os.utime(path, (stamp, stamp))
    assert [c.id for c in registry.crawlers()] == ["a", "b"]
    assert registry.get("b").adapter == "y"


def test_save_and_load_bars_keeps_one_row_per_symbol_day(tmp_path):
    rows = [
        {"symbol": "510300", "date": "2026-01-05", "open": 1.0, "high": 2.0,
         "low": 0.5, "close": 1.5, "volume": 100},
        {"symbol": "510300", "date": "2026-01-06", "open": 1.5, "high": 2.5,
         "low": 1.0, "close": 2.0, "volume": 200},
        {"symbol": "510300", "date": "2026-01-05", "open": 1.1, "high": 2.1,
         "low": 0.6, "close": 1.6, "volume": 150},
    ]
    hot.save_bars(rows, tmp_path)
    stored = hot.load_bars("510300", tmp_path)
    assert len(stored) == 2
    assert [row["date"] for row in stored] == ["2026-01-05", "2026-01-06"]
    assert stored[0]["close"] == 1.6


def test_bars_payload_matches_the_datafeed_shape():
    rows = [
        {"symbol": "s", "date": "2026-01-05", "open": 1.0, "high": 2.0, "low": 0.5,
         "close": 1.5, "volume": 100},
        {"symbol": "s", "date": "2026-01-06", "open": 1.5, "high": 2.5, "low": 1.0,
         "close": 2.0, "volume": 200},
    ]
    payload = hot.bars_payload(rows)
    assert [bar["time"] for bar in payload] == sorted(bar["time"] for bar in payload)
    assert set(payload[0]) == {"time", "open", "high", "low", "close", "volume"}
    assert payload[0]["time"] == 1767571200000


def test_bars_payload_honours_end_and_limit():
    rows = [
        {"symbol": "s", "date": f"2026-01-{day:02d}", "open": 1.0, "high": 2.0,
         "low": 0.5, "close": 1.5, "volume": 100}
        for day in range(1, 10)
    ]
    payload = hot.bars_payload(rows, limit=3)
    assert len(payload) == 3
    assert payload[-1]["time"] > payload[0]["time"]


def test_run_crawler_reports_an_unknown_adapter():
    with pytest.raises(ValueError, match="unknown adapter"):
        hot.run_crawler(hot.Crawler(id="x", adapter="nope"), None)


def test_run_crawler_reports_an_unsupported_target():
    with pytest.raises(ValueError, match="unsupported target"):
        hot.run_crawler(hot.Crawler(id="x", adapter="akshare_etf_daily", target="news"), None)
