import pytest

import scripts.rotation_report as rotation


def test_window_stats_splits_june_from_the_rest():
    dates = ["2026-06-01", "2026-06-30", "2026-07-15"]
    closes = [100.0, 120.0, 90.0]
    stats = rotation.window_stats(dates, closes)
    assert stats["june_return"] == pytest.approx(0.2)
    assert stats["high"] == 120.0
    assert stats["high_day"] == "2026-06-30"
    assert stats["from_high"] == pytest.approx(-0.25)
    assert stats["since_june_end"] == pytest.approx(-0.25)
    assert stats["last_close"] == 90.0


def test_window_stats_handles_a_series_that_starts_inside_june():
    dates = ["2026-06-10", "2026-06-20"]
    closes = [50.0, 55.0]
    stats = rotation.window_stats(dates, closes)
    assert stats["june_return"] == pytest.approx(0.1)
    assert stats["high_day"] == "2026-06-20"
