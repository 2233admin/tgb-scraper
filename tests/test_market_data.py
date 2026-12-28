import pandas as pd
import pytest
import pyarrow as pa
import pyarrow.parquet as pq

import finance.market_data as market_data


def test_fred_key_comes_from_the_environment_first(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "from-env")
    assert market_data.fred_api_key() == "from-env"


def test_fred_key_falls_back_to_the_local_file(monkeypatch, tmp_path):
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "fred_api_key.txt").write_text("from-file\n", encoding="utf-8")
    monkeypatch.setattr(market_data, "ROOT", tmp_path)
    assert market_data.fred_api_key() == "from-file"


def test_fred_series_are_registered_as_assets():
    assert market_data.FRED_SERIES["VIXCLS"][0] == "标普波动率"
    assert market_data.ASSETS["标普波动率"][2] == ("fred", "VIXCLS")
    assert market_data.ASSETS["美债2年"][2] == ("fred", "DGS2")


def test_assets_we_already_track_keep_their_source():
    assert market_data.ASSETS["美债10年"][2] == ("us_rate", "美国国债收益率10年")
    assert market_data.ASSET_CLASS["美债10年"] == market_data.ASSETS["美债10年"][0]


def test_every_asset_has_a_class_and_terms():
    for name, spec in market_data.ASSETS.items():
        assert market_data.ASSET_CLASS[name] == spec[0]
        assert market_data.ASSET_TERMS[name] == spec[1]


def test_load_prices_keeps_cached_rows_when_a_source_fails(tmp_path, monkeypatch):
    cache = tmp_path / "prices.parquet"
    row = {"asset": "黄金", "date": "2026-01-05", "close": 7.44, "source": "eastmoney_etf_hfq"}
    pq.write_table(pa.Table.from_pylist([row]), cache)

    def failing_reader():
        raise RuntimeError("host down")

    monkeypatch.setattr(
        market_data,
        "price_sources",
        lambda: {"黄金": (failing_reader, "日期", "收盘", "eastmoney_etf_hfq")},
    )
    prices = market_data.load_prices(cache=cache)
    assert prices["黄金"] == (["2026-01-05"], [7.44])


@pytest.mark.parametrize("refresh_result", ["failure", "empty", "missing-date", "partial"])
def test_refresh_merges_only_usable_observations(tmp_path, monkeypatch, refresh_result):
    cache = tmp_path / "prices.parquet"
    pq.write_table(pa.Table.from_pylist([
        {"asset": "黄金", "date": "2026-01-05", "close": 7.44, "source": "fixture"},
        {"asset": "白银", "date": "2026-01-05", "close": 3.0, "source": "fixture"},
        {"asset": "白银", "date": "2026-01-06", "close": 4.0, "source": "fixture"},
    ]), cache)
    original = cache.read_bytes()

    def failure():
        raise RuntimeError("fixture down")

    def silver():
        if refresh_result == "failure":
            return failure()
        if refresh_result == "empty":
            return pd.DataFrame(columns=["date", "close"])
        if refresh_result == "missing-date":
            return pd.DataFrame([{"close": 2}])
        return pd.DataFrame([
            {"date": "2026-01-05", "close": float("inf")},
            {"date": "2026-01-06", "close": 5.0},
            {"date": "2026-01-07", "close": 6.0},
            {"date": "2026-02-31", "close": 99.0},
        ])

    monkeypatch.setattr(market_data, "price_sources", lambda: {
        "黄金": (failure, "date", "close", "fixture"),
        "白银": (silver, "date", "close", "fixture"),
    })
    prices = market_data.load_prices(cache, refresh=True)
    assert prices["黄金"] == (["2026-01-05"], [7.44])
    dates, closes = prices["白银"]
    if refresh_result == "partial":
        assert list(zip(dates, closes)) == [
            ("2026-01-05", 3), ("2026-01-06", 5), ("2026-01-07", 6),
        ]
        assert market_data.load_prices(cache) == prices
    else:
        assert list(zip(dates, closes)) == [("2026-01-05", 3), ("2026-01-06", 4)]
        assert cache.read_bytes() == original


def test_refresh_rejects_nonpositive_index_values_but_accepts_signed_rates(tmp_path, monkeypatch):
    cache = tmp_path / "prices.parquet"
    day = "2026-11-27"
    pq.write_table(pa.Table.from_pylist([
        {"asset": "沪深300", "date": day, "close": 100.0, "source": "fixture"},
    ]), cache)
    frames = {
        "沪深300": [(day, 0), ("2026-11-26", -1)],
        "美债10年": [(day, 0)],
        "美债期限利差": [(day, -0.5)],
    }
    monkeypatch.setattr(market_data, "price_sources", lambda: {
        name: (lambda rows=rows: pd.DataFrame(rows, columns=["date", "close"]), "date", "close", "fixture")
        for name, rows in frames.items()
    })
    prices = market_data.load_prices(cache, refresh=True)
    assert prices == {
        "沪深300": ([day], [100.0]), "美债10年": ([day], [0.0]), "美债期限利差": ([day], [-0.5]),
    }
    assert market_data.load_prices(cache) == prices



def test_quarantined_asset_is_skipped_without_fetch(tmp_path, monkeypatch):
    monkeypatch.setattr(market_data, "FAILURES", tmp_path / "failures.json")
    monkeypatch.setattr(market_data, "FETCH_INTERVAL_SECONDS", 0)
    (tmp_path / "failures.json").write_text(
        '{"黄金": {"fails": 3, "last": 9999999999}}', encoding="utf-8"
    )

    def must_not_run():
        raise AssertionError("quarantined source must not be fetched")

    monkeypatch.setattr(
        market_data,
        "price_sources",
        lambda: {"黄金": (must_not_run, "日期", "收盘", "eastmoney_etf_hfq")},
    )
    assert market_data.load_prices(cache=tmp_path / "prices.parquet") == {}


def test_rate_limit_skips_retry_and_records(tmp_path, monkeypatch):
    monkeypatch.setattr(market_data, "FAILURES", tmp_path / "failures.json")
    monkeypatch.setattr(market_data, "FETCH_INTERVAL_SECONDS", 0)
    monkeypatch.setattr(market_data, "RATE_LIMIT_PAUSE_SECONDS", 0)
    calls = []

    def limited_reader():
        calls.append(1)
        raise RuntimeError("429 Too Many Requests")

    monkeypatch.setattr(
        market_data,
        "price_sources",
        lambda: {"黄金": (limited_reader, "日期", "收盘", "eastmoney_etf_hfq")},
    )
    assert market_data.load_prices(cache=tmp_path / "prices.parquet") == {}
    assert len(calls) == 1
    assert market_data.load_failures(tmp_path / "failures.json")["黄金"]["fails"] == 1


def test_success_clears_failure_record(tmp_path, monkeypatch):
    monkeypatch.setattr(market_data, "FAILURES", tmp_path / "failures.json")
    monkeypatch.setattr(market_data, "FETCH_INTERVAL_SECONDS", 0)
    (tmp_path / "failures.json").write_text(
        '{"黄金": {"fails": 2, "last": 9999999999}}', encoding="utf-8"
    )
    monkeypatch.setattr(
        market_data,
        "price_sources",
        lambda: {"黄金": (_stub_frame, "日期", "收盘", "eastmoney_etf_hfq")},
    )
    prices = market_data.load_prices(cache=tmp_path / "prices.parquet")
    assert prices["黄金"] == (["2026-01-05"], [7.44])
    assert market_data.load_failures(tmp_path / "failures.json") == {}


def _stub_frame():
    import pandas as pd

    return pd.DataFrame([{"日期": "2026-01-05", "收盘": 7.44}])


def test_valid_close_accepts_post_2026_11_29_by_default_and_rejects_future_dates(monkeypatch):
    class _FixedDatetime(market_data.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 28, 12, 0, 0, tzinfo=tz or market_data.CN)

    monkeypatch.setattr(market_data, "datetime", _FixedDatetime)
    monkeypatch.setattr(market_data, "END", None)
    monkeypatch.delenv("MARKET_DATA_END", raising=False)

    assert market_data.valid_close("黄金", "2026-12-15", 600.0) is True
    assert market_data.valid_close("黄金", "2026-12-28", 605.0) is True
    assert market_data.valid_close("黄金", "2026-12-29", 610.0) is False
    assert market_data.valid_close("黄金", "2099-01-01", 610.0) is False


def test_explicit_end_pins_returned_window_without_truncating_shared_cache(tmp_path, monkeypatch):
    class _FixedDatetime(market_data.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 28, 12, 0, 0, tzinfo=tz or market_data.CN)

    monkeypatch.setattr(market_data, "datetime", _FixedDatetime)
    monkeypatch.setattr(market_data, "END", None)
    monkeypatch.setattr(market_data, "FAILURES", tmp_path / "failures.json")
    monkeypatch.setattr(market_data.time, "sleep", lambda _s: None)

    cache = tmp_path / "prices.parquet"
    seed = [
        {"asset": "黄金", "date": "2026-11-27", "close": 580.0, "source": "sina_futures"},
        {"asset": "黄金", "date": "2026-12-15", "close": 615.0, "source": "sina_futures"},
    ]
    pq.write_table(pa.Table.from_pylist(seed), cache)

    def fake_sources(*, start=market_data.START, end=None):
        return {
            "黄金": (
                lambda: pd.DataFrame({"日期": ["2026-11-27"], "收盘价": [580.0]}),
                "日期", "收盘价", "sina_futures",
            ),
            "白银": (
                lambda: pd.DataFrame({"日期": ["2026-11-27", "2026-12-15"], "收盘价": [7000.0, 7200.0]}),
                "日期", "收盘价", "sina_futures",
            ),
        }

    monkeypatch.setattr(market_data, "price_sources", fake_sources)
    pinned = market_data.load_prices(cache=cache, refresh=False, end="2026-11-29")
    assert pinned["黄金"] == (["2026-11-27"], [580.0])
    assert pinned["白银"] == (["2026-11-27"], [7000.0])

    # Shared cache on disk must retain the post-2026-11-29 row for 黄金.
    stored = pq.ParquetFile(cache).read().to_pylist()
    gold_dates = sorted(r["date"] for r in stored if r["asset"] == "黄金")
    assert gold_dates == ["2026-11-27", "2026-12-15"]


def test_fred_and_akshare_readers_forward_effective_end(monkeypatch):
    import sys
    import types

    captured = {}

    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"observations": [{"date": "2026-12-10", "value": "4.2"}]}

    fake_httpx = types.SimpleNamespace(
        get=lambda url, params=None, timeout=None: (captured.setdefault("fred", params), FakeResp())[1]
    )
    fake_ak = types.SimpleNamespace(
        futures_main_sina=lambda **kw: (captured.setdefault("futures", kw), pd.DataFrame())[1],
        fund_etf_hist_em=lambda **kw: (captured.setdefault("etf", kw), pd.DataFrame())[1],
        currency_boc_sina=lambda **kw: (captured.setdefault("fx", kw), pd.DataFrame())[1],
        stock_zh_index_daily_em=lambda **kw: pd.DataFrame(),
        stock_hk_index_daily_sina=lambda **kw: pd.DataFrame(),
        index_us_stock_sina=lambda **kw: pd.DataFrame(),
        index_global_hist_em=lambda **kw: pd.DataFrame(),
        futures_foreign_hist=lambda **kw: pd.DataFrame(),
        bond_zh_us_rate=lambda **kw: pd.DataFrame(),
    )
    monkeypatch.setitem(sys.modules, "httpx", fake_httpx)
    monkeypatch.setitem(sys.modules, "akshare", fake_ak)
    monkeypatch.setattr(market_data, "fred_api_key", lambda: "test-key")

    readers = market_data._readers(start="2026-01-01", end="2026-12-20")
    readers["fred"][0]("DGS10")()
    readers["futures"][0]("AU0")()
    readers["etf"][0]("510300")()
    readers["fx"][0]("美元")()

    assert captured["fred"]["observation_end"] == "2026-12-20"
    assert captured["futures"]["end_date"] == "20261220"
    assert captured["etf"]["end_date"] == "20261220"
    assert captured["fx"]["end_date"] == "20261220"


def test_resolve_end_uses_cst_clock_and_precedence(monkeypatch):
    from datetime import datetime as _dt, timedelta, timezone

    class _UsEveningDatetime(market_data.datetime):
        @classmethod
        def now(cls, tz=None):
            # 2026-12-27 19:00 -08:00 == 2026-12-28 11:00 +08:00
            utc_dt = _dt(2026, 12, 28, 3, 0, 0, tzinfo=timezone.utc)
            return utc_dt.astimezone(tz) if tz is not None else utc_dt

    monkeypatch.setattr(market_data, "datetime", _UsEveningDatetime)
    monkeypatch.setattr(market_data, "END", None)
    monkeypatch.delenv("MARKET_DATA_END", raising=False)
    assert market_data.resolve_end() == "2026-12-28"

    monkeypatch.setenv("MARKET_DATA_END", "2026-12-10")
    assert market_data.resolve_end() == "2026-12-10"

    monkeypatch.setattr(market_data, "END", "2026-11-29")
    assert market_data.resolve_end() == "2026-11-29"
    assert market_data.resolve_end("2026-12-05") == "2026-12-05"

    with pytest.raises(ValueError):
        market_data.resolve_end("2026-02-30")
