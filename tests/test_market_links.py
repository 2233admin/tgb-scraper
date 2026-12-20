import pytest

import finance.market_links as links


def test_returns_compute_daily_change():
    dates = ["2026-01-02", "2026-01-05", "2026-01-06"]
    closes = [100.0, 110.0, 99.0]
    series = links.returns(dates, closes)
    assert series["2026-01-05"] == pytest.approx(0.1)
    assert series["2026-01-06"] == pytest.approx(-0.1)


def test_align_lag_one_uses_the_session_that_closed_before_the_target_day():
    driver = {"2026-01-02": 0.01, "2026-01-05": 0.02}
    aligned = links.align(driver, ["2026-01-06"], 1)
    assert aligned == {"2026-01-06": 0.02}


def test_align_lag_zero_uses_the_same_day_when_present():
    driver = {"2026-01-02": 0.01, "2026-01-05": 0.02}
    aligned = links.align(driver, ["2026-01-05"], 0)
    assert aligned == {"2026-01-05": 0.02}


def test_align_lag_zero_falls_back_to_the_last_earlier_value():
    driver = {"2026-01-02": 0.01}
    assert links.align(driver, ["2026-01-05"], 0) == {"2026-01-05": 0.01}


def test_pearson_matches_known_values():
    assert links.pearson([1, 2, 3], [2, 4, 6]) == pytest.approx(1.0)
    assert links.pearson([1, 2, 3], [6, 4, 2]) == pytest.approx(-1.0)
    assert links.pearson([1, 1, 1], [1, 2, 3]) is None
    assert links.pearson([1, 2], [1, 2]) is None


def test_link_table_correlates_a_domestic_asset_with_a_leading_driver():
    days = [f"2026-01-{day:02d}" for day in range(1, 21)]
    days += [f"2026-02-{day:02d}" for day in range(1, 21)]
    driver_closes = [100.0]
    for day in range(39):
        driver_closes.append(driver_closes[-1] * (1.02 if day % 2 == 0 else 0.98))
    asset_closes = [100.0]
    for day in range(39):
        asset_closes.append(asset_closes[-1] * (1.03 if day % 2 == 1 else 0.97))
    prices = {
        "创业板指": (days, asset_closes),
        "纳斯达克": (days, driver_closes),
    }
    rows = links.link_table(prices)
    row = next(r for r in rows if r["asset"] == "创业板指" and r["driver"] == "纳斯达克")
    assert row["lag"] == 1
    assert row["correlation"] > 0.8
    assert row["observations"] >= 20


def test_strongest_picks_the_largest_correlation():
    rows = [
        {"asset": "创业板指", "asset_class": "宽基指数", "driver": "纳斯达克", "lag": 1,
         "correlation": 0.3, "r_squared": 0.09, "observations": 100},
        {"asset": "创业板指", "asset_class": "宽基指数", "driver": "美元指数", "lag": 0,
         "correlation": -0.6, "r_squared": 0.36, "observations": 100},
    ]
    best = links.strongest(rows)
    assert best[0]["strongest_driver"] == "美元指数"
    assert best[0]["r_squared"] == 0.36
