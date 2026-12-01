import pandas as pd
import pytest
import pyarrow as pa
import pyarrow.parquet as pq

import market_data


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
