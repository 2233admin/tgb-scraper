import pytest

import social.index as si


def post(platform, post_id, text, day, engagement=0, first_seen=None):
    return {
        "platform": platform,
        "post_id": post_id,
        "text": text,
        "day": day,
        "first_seen": first_seen or day,
        "engagement": engagement,
        "finance": si.is_finance(text),
        "asset": si.assign_asset(text, si.ASSET_TERMS),
    }


def test_parse_count_handles_units_blanks_and_missing():
    assert si.parse_count("1184") == 1184
    assert si.parse_count("1.2万") == 12000
    assert si.parse_count("3.5亿") == 350000000
    assert si.parse_count("") == 0
    assert si.parse_count(None) == 0
    assert si.parse_count("赞") == 0


def test_assign_asset_prefers_the_most_specific_term():
    terms = {"黄金股": ["黄金股"], "黄金": ["黄金"], "白银": ["白银"]}
    assert si.assign_asset("黄金股ETF今天暴涨", terms) == "黄金股"
    assert si.assign_asset("今天黄金跌了", terms) == "黄金"
    assert si.assign_asset("写代码的一天", terms) is None


def test_is_finance_marks_market_talk_only():
    assert si.is_finance("A股三大指数集体高开")
    assert si.is_finance("今天黄金怎么买")
    assert not si.is_finance("东方美学手工花绣")


def test_feed_daily_reports_average_engagement_and_finance_share():
    posts = [
        post("xiaohongshu", "1", "A股开户教程", "2026-11-27", 100),
        post("xiaohongshu", "2", "东方美学手工花绣", "2026-11-27", 10),
        post("xiaohongshu", "3", "黄金涨了", "2026-11-27", 40),
    ]
    daily = si.feed_daily(posts)["xiaohongshu"]["2026-11-27"]
    assert daily["posts"] == 3
    assert daily["engagement_avg"] == pytest.approx(50.0)
    assert daily["engagement_median"] == 40
    assert daily["finance_posts"] == 2
    assert daily["finance_share"] == pytest.approx(2 / 3)
    assert daily["finance_engagement_avg"] == pytest.approx(70.0)
    assert daily["relative_engagement"] == pytest.approx(1.4)


def test_feed_daily_keeps_the_strongest_engagement_per_post():
    posts = [
        post("douyin", "1", "A股全线收红", "2026-11-27", 100),
        post("douyin", "1", "A股全线收红", "2026-11-27", 900),
    ]
    daily = si.feed_daily(posts)["douyin"]["2026-11-27"]
    assert daily["posts"] == 1
    assert daily["engagement_avg"] == 900


def test_outlier_days_flag_policy_and_large_moves():
    dates = ["2026-11-25", "2026-11-26", "2026-11-27"]
    closes = [2200.0, 2300.0, 2600.0]
    flagged = si.outlier_days(dates, closes)
    assert "2026-11-26" in flagged
    assert "2026-11-27" in flagged
    assert "2026-11-25" not in flagged


def test_platform_index_leaves_outlier_days_without_a_score():
    posts = []
    for day, finance_engagement, other_engagement in (
        ("2026-11-23", 10, 10),
        ("2026-11-24", 100, 10),
        ("2026-11-25", 20, 20),
        ("2026-11-26", 900, 900),
    ):
        posts.append(post("xiaohongshu", f"{day}-a", "A股", day, finance_engagement))
        posts.append(post("xiaohongshu", f"{day}-b", "做饭", day, other_engagement))
    daily = si.feed_daily(posts)
    rows = si.build_platform_index(daily, {"2026-11-26": "国家队拉盘"})
    by_day = {row["day"]: row for row in rows}
    assert by_day["2026-11-26"]["outlier"] is True
    assert by_day["2026-11-26"]["relative_engagement_z"] is None
    assert by_day["2026-11-24"]["relative_engagement_z"] is not None
    assert by_day["2026-11-26"]["clean_days"] == 3


def test_zscore_needs_three_points_and_nonzero_spread():
    assert si.zscore([1.0, 2.0]) == [None, None]
    assert si.zscore([1.0, 1.0, 1.0]) == [None, None, None]
    scored = si.zscore([1.0, 2.0, 3.0])
    assert scored[0] < 0 < scored[2]


def test_find_peaks_marks_local_maximum_only():
    assert si.find_peaks([1.0, 3.0, 1.0]) == [1]
    assert si.find_peaks([3.0, 1.0, 2.0]) == []
    assert si.find_peaks([]) == []


def test_max_drawdown_reports_peak_and_trough_dates():
    dates = ["2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07"]
    closes = [100.0, 120.0, 90.0, 110.0]
    result = si.max_drawdown(dates, closes)
    assert result["peak_date"] == "2026-01-05"
    assert result["trough_date"] == "2026-01-06"
    assert result["drawdown"] == pytest.approx(-0.25)
    assert result["peak_close"] == 120.0


def test_forward_drawdown_after_social_peak_uses_prices_after_that_day():
    dates = ["2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07"]
    closes = [100.0, 120.0, 90.0, 110.0]
    result = si.forward_drawdown(dates, closes, "2026-01-05")
    assert result["drawdown"] == pytest.approx(-0.25)
    assert result["trough_date"] == "2026-01-06"
    assert si.forward_drawdown(dates, closes, "2026-02-01") is None


def test_asset_signal_links_feed_peak_to_the_price_path():
    daily = {
        "xiaohongshu": {
            "黄金": {
                "2026-11-26": {"posts": 2, "engagement_avg": 10.0, "engagement_total": 20},
                "2026-11-27": {"posts": 9, "engagement_avg": 90.0, "engagement_total": 810},
                "2026-11-28": {"posts": 3, "engagement_avg": 30.0, "engagement_total": 90},
            }
        }
    }
    prices = {"黄金": (["2026-11-26", "2026-11-27", "2026-11-28", "2026-12-01"],
                       [100.0, 120.0, 110.0, 80.0])}
    rows = si.build_asset_signal(daily, prices)
    gold = next(row for row in rows if row["asset"] == "黄金")
    assert gold["peak_day"] == "2026-11-27"
    assert gold["forward_drawdown"] == pytest.approx(80.0 / 120.0 - 1)
    assert gold["price_max_drawdown"] == pytest.approx(80.0 / 120.0 - 1)
    assert gold["asset_class"] == "贵金属"


def test_asset_signal_without_prices_keeps_the_social_numbers():
    daily = {"xiaohongshu": {"黄金": {"2026-11-27": {"posts": 4, "engagement_avg": 40.0,
                                                     "engagement_total": 160}}}}
    rows = si.build_asset_signal(daily, {"黄金": None})
    gold = next(row for row in rows if row["asset"] == "黄金")
    assert gold["posts"] == 4
    assert gold["price_max_drawdown"] is None
    assert gold["price_peak_date"] is None


def test_asset_signal_covers_every_registered_asset():
    rows = si.build_asset_signal({"xiaohongshu": {}}, {})
    assert len(rows) == len(si.ASSETS)
    assert all(row["posts"] == 0 for row in rows)


def test_asset_daily_counts_feed_posts_per_asset():
    posts = [
        post("xiaohongshu", "1", "黄金股又新高", "2026-11-27", 30),
        post("xiaohongshu", "2", "黄金股回调", "2026-11-27", 10),
        post("xiaohongshu", "3", "做饭", "2026-11-27", 5),
    ]
    daily = si.asset_daily(posts)
    assert daily["xiaohongshu"]["黄金股"]["2026-11-27"]["posts"] == 2
    assert daily["xiaohongshu"]["黄金股"]["2026-11-27"]["engagement_avg"] == pytest.approx(20.0)
