from dataclasses import replace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import hot_crawler as hot

import social_backtest as backtest

CALENDAR = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09"]


def test_shift_to_trading_day_moves_a_weekend_observation_forward():
    assert backtest.shift_to_trading_day("2026-01-04", CALENDAR) == "2026-01-05"
    assert backtest.shift_to_trading_day("2026-01-07", CALENDAR) == "2026-01-07"


def test_shift_by_lag_moves_one_trading_day_for_late_published_data():
    assert backtest.shift_by_lag("2026-01-07", 1, CALENDAR) == "2026-01-08"
    assert backtest.shift_by_lag("2026-01-07", 0, CALENDAR) == "2026-01-07"


def test_shift_by_lag_leaves_a_publication_beyond_the_calendar_unknown():
    assert backtest.shift_by_lag("2026-01-09", 1, ["2026-01-08", "2026-01-09"]) is None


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


def test_build_rows_aggregates_observations_that_align_to_the_same_trading_day():
    social = {
        ("cn-xiaohongshu-asset-search", "黄金"): {
            "2026-01-03": {"posts": 5, "likes_sum": 10, "engagement_sum": 15, "euphoria_posts": 1},
            "2026-01-04": {"posts": 7, "likes_sum": 20, "engagement_sum": 25, "euphoria_posts": 2},
            "2026-01-05": {"posts": 2, "likes_sum": 4, "engagement_sum": 6, "euphoria_posts": 0},
        }
    }
    rows = backtest.build_rows(social, {}, ["2026-01-05", "2026-01-06"])
    row = rows[0]
    assert row["peak_day"] == "2026-01-05"
    assert row["peak_posts"] == 14
    assert row["latest_posts"] == 14
    assert row["latest_likes_sum"] == 34
    assert row["latest_euphoria_ratio"] == pytest.approx(3 / 14)


def test_build_rows_excludes_lagged_observations_without_a_known_publication_day():
    social = {
        ("cn-etf-shares", "沪深300"): {
            "2026-01-08": {"posts": 2, "likes_sum": 0, "engagement_sum": 0, "euphoria_posts": 0},
            "2026-01-09": {"posts": 99, "likes_sum": 0, "engagement_sum": 0, "euphoria_posts": 0},
        }
    }
    prices = {"沪深300": (["2026-01-08", "2026-01-09"], [100.0, 50.0])}
    rows = backtest.build_rows(social, prices, ["2026-01-08", "2026-01-09"])
    row = rows[0]
    assert row["peak_day"] == "2026-01-09"
    assert row["peak_posts"] == 2
    assert row["forward_drawdown"] == pytest.approx(0.0)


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


def test_daily_uses_only_post_source_dates_without_rewriting_history(tmp_path, monkeypatch):
    job = hot.Job(id="social", argv=["fixture"], board="cn-verified-social-search",
                  fields={"title": "title", "text": "title", "date": "published_at",
                          "url": "url", "likes": "likes"},
                  key="url", date="source", kind="post")
    monkeypatch.setattr(hot, "run_opencli", lambda *_: {"ok": True, "data": [
        {"title": "黄金开户", "published_at": "2026-01-05", "url": "https://example.org/1", "likes": 4},
        {"title": "缺少来源时间", "url": "https://example.org/2"},
    ]})
    hot.run_job(replace(job, keywords=["黄金"]), tmp_path)
    legacy = hot.store_path("cn-douyin-asset-search", tmp_path)
    legacy.parent.mkdir()
    pq.write_table(pa.Table.from_pylist([{
        "board": "cn-douyin-asset-search", "uid": "黄金", "created_at": "2026-01-06 01:02",
        "text": "旧帖子",
    }]), legacy)
    before = legacy.read_bytes()
    for board in ("cn-eastmoney-kline", "cn-eastmoney-holders", "cn-eastmoney-money-flow",
                  "cn-ths-hot-rank", "cn-douyin-hashtag"):
        hot.save_rows([{
            "code": "snapshot", "board": board, "uid": "黄金", "created_at": "2026-01-05",
            "kind": "snapshot", "source_at": "2026-01-05 00:00", "text": "黄金",
        }], board, tmp_path)
    assert backtest.load_social_daily(tmp_path) == {
        (job.board, "黄金"): {
            "2026-01-05": {"posts": 1, "likes_sum": 4, "engagement_sum": 4, "euphoria_posts": 1},
        },
    }
    assert legacy.read_bytes() == before


@pytest.mark.parametrize("job_id", ["xhs-asset-search", "xhs-market-search"])
def test_xhs_note_id_date_remains_a_hint_not_a_post_source_time(job_id, tmp_path, monkeypatch):
    job = next(job for job in hot.load_jobs() if job.id == job_id)
    monkeypatch.setattr(hot, "run_opencli", lambda *_: [{
        "title": "黄金", "published_at": "2026-11-30",
        "url": "https://www.xiaohongshu.com/explore/692b00000000000000000000",
    }])
    hot.run_job(replace(job, keywords=["黄金"]), tmp_path)
    row, = hot.load_rows(job.board, tmp_path)
    assert (row["title"], row["created_at"][:10], row["source_at"]) == ("黄金", "2026-11-30", None)
    assert backtest.load_social_daily(tmp_path) == {}
