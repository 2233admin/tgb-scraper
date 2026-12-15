import json
from unittest.mock import patch

import pytest

from nmd_runtime import history_download as history


def test_rejected_refresh_leaves_previous_download_readable(tmp_path):
    key = "demo"
    date = "2024-01-02"
    result = {
        "url": "https://example.org/day",
        "scope": "one close",
        "complete": True,
        "records": [{"date": date, "close": 19}],
    }
    with (
        patch.dict(history.SOURCES, {key: ("Demo", date, lambda d, g: result)}),
        patch.dict(history.ALLOWED, {key: {"example.org"}}),
    ):
        saved = history.download(tmp_path, key, date)
        assert saved["count"] == 1
        for rows in ([], [{"date": "2024-01-03", "close": 20}]):
            result["records"] = rows
            with pytest.raises(ValueError):
                history.download(tmp_path, key, date)
        assert history.read_day(tmp_path, key, date)["records"] == [
            {"date": date, "close": 19}
        ]
        file = tmp_path / saved["path"]
        data = json.loads(file.read_bytes())
        data["records"][0]["close"] = 20
        file.write_text(json.dumps(data), encoding="utf8")
        with pytest.raises(ValueError):
            history.read_day(tmp_path, key, date)


def test_guide_cancel_has_no_side_effects(tmp_path):
    with (
        patch("builtins.input", side_effect=["1", "2024-06-10", "n"]),
        patch.object(history, "_get", side_effect=AssertionError("unexpected request")),
    ):
        assert history.guide(tmp_path) == {"cancelled": True}
    assert not list(tmp_path.iterdir())
