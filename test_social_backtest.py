import pytest

import social_backtest as backtest

CALENDAR = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09"]


def test_shift_to_trading_day_moves_a_weekend_observation_forward():
    assert backtest.shift_to_trading_day("2026-01-04", CALENDAR) == "2026-01-05"
    assert backtest.shift_to_trading_day("2026-01-07", CALENDAR) == "2026-01-07"


def test_shift_by_lag_moves_one_trading_day_for_late_published_data():
    assert backtest.shift_by_lag("2026-01-07", 1, CALENDAR) == "2026-01-08"
    assert backtest.shift_by_lag("2026-01-07", 0, CALENDAR) == "2026-01-07"


def test_detect_peak_takes_the_earliest_day_when_tied():
    assert backtest.detect_peak(["a", "b", "c"], [1.0, 3.0, 3.0]) == "b"
    assert backtest.detect_peak([], []) is None


def test_forward_drawdown_only_uses_prices_after_the_peak():
    dates = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"]
    closes = [100.0, 120.0, 90.0, 130.0]
    result = backtest.forward_drawdown(dates, closes, "2026-01-06")
    assert result["reference_close"] == 120.0
    assert result["trough_date"] == "2026-01-07"
    assert result["drawdown"] == pytest.approx(-0.25)
    assert backtest.forward_drawdown(dates, closes, "2026-01-09") is None


def test_asset_for_keyword_maps_words_to_price_series():
    assert backtest.asset_for_keyword("黄金") == "黄金"
    assert backtest.asset_for_keyword("铜") == "沪铜"
    assert backtest.asset_for_keyword("算力") == "AI算力"
    assert backtest.asset_for_keyword("没这个词") is None


def test_build_rows_links_the_peak_to_the_forward_drawdown():
    social = {
        ("cn-xiaohongshu-asset-search", "黄金"): {
            "2026-01-05": {"posts": 2, "likes_sum": 20, "engagement_sum": 20, "euphoria_posts": 0},
            "2026-01-06": {"posts": 9, "likes_sum": 90, "engagement_sum": 90, "euphoria_posts": 4},
            "2026-01-07": {"posts": 3, "likes_sum": 30, "engagement_sum": 30, "euphoria_posts": 1},
        }
    }
    prices = {"黄金": (CALENDAR, [100.0, 120.0, 90.0, 110.0, 80.0])}
    rows = backtest.build_rows(social, prices, CALENDAR)
    row = rows[0]
    assert row["peak_day"] == "2026-01-06"
    assert row["peak_posts"] == 9
    assert row["asset"] == "黄金"
    assert row["forward_drawdown"] == pytest.approx(80.0 / 120.0 - 1)
    assert row["publish_lag_days"] == 0


def test_build_rows_shifts_late_published_boards_by_their_lag():
    social = {
        ("cn-etf-shares", "沪深300"): {
            "2026-01-05": {"posts": 1, "likes_sum": 0, "engagement_sum": 0, "euphoria_posts": 0},
            "2026-01-06": {"posts": 5, "likes_sum": 0, "engagement_sum": 0, "euphoria_posts": 0},
        }
    }
    rows = backtest.build_rows(social, {}, CALENDAR)
    assert rows[0]["publish_lag_days"] == 1
    assert rows[0]["first_day"] == "2026-01-06"
    assert rows[0]["peak_day"] == "2026-01-07"
    assert rows[0]["forward_drawdown"] is None
