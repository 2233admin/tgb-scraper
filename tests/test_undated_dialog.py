import io
import json
from contextlib import redirect_stdout
from unittest.mock import patch

from nmd_runtime import finance_dialog


def ask(root, question, offline=False):
    out = io.StringIO()
    with redirect_stdout(out):
        rc = finance_dialog.run(root, question, offline=offline, json_output=True)
    return rc, json.loads(out.getvalue())


def test_cold_lookup_is_readonly_and_date_free(tmp_path):
    from nmd_runtime import history_download

    raw = dict(
        success=True,
        code=0,
        result=dict(
            count=1,
            pages=1,
            data=[
                dict(
                    SECURITY_CODE="301337",
                    SECURITY_NAME_ABBR="亚华电子",
                    TRADE_DATE="2024-08-26 00:00:00",
                    TRADE_ID=5043963,
                    EXPLANATION="日换手率达到30%的前5只证券",
                )
            ],
        ),
    )
    with patch.object(history_download, "_get", return_value=json.dumps(raw).encode()):
        rc, result = ask(tmp_path, "亚华电子以前为什么上龙虎榜？")
    assert (
        rc == 0
        and result["kind"] == "online"
        and result["source"] == "eastmoney-longhu"
    )
    assert [(r["date"], r["name"], r["reason"]) for r in result["rows"]] == [
        ("2024-08-26", "亚华电子", "日换手率达到30%的前5只证券")
    ]
    assert not list(tmp_path.iterdir())


def test_latest_longhu_question_keeps_all_reasons_for_latest_day(tmp_path):
    from nmd_runtime import undated_market

    question = "亚华电子以前为什么上龙虎榜？给我最近一次的日期、原因和出处。"
    url = "https://data.eastmoney.com/"
    rows = [
        dict(date=day, reason=reason, url=url + reason)
        for day, reason in [
            ("2024-01-05", "a"),
            ("2024-01-05", "b"),
            ("2024-01-04", "c"),
        ]
    ]
    with patch.object(
        undated_market, "query", return_value=dict(rows=rows, scope="最近20条", url=url)
    ):
        rc, result = ask(tmp_path, question)
    assert rc == 0 and result["kind"] == "online" and result["term"] == "亚华电子"
    assert result["rows"] == rows[:2] and result["matched"] == 2
    assert "2024-01-04" not in result["message"]
    with patch.object(
        undated_market, "query", side_effect=AssertionError("unexpected network")
    ):
        assert ask(tmp_path, question, True)[1]["kind"] == "search"
        assert ask(tmp_path, "只查本地：" + question)[1]["kind"] == "search"
    assert not list(tmp_path.iterdir())


def test_remote_refusal_does_not_become_local_empty(tmp_path):
    from nmd_runtime import history_download

    with patch.object(
        history_download, "_get", side_effect=PermissionError("HTTP 403")
    ):
        rc, r = ask(tmp_path, "查龙虎榜：301337")
    assert (
        rc != 0 and r["status"] == "error" and "403" in r["message"] and "rows" not in r
    )


def test_explicit_offline_local_and_period_constraints(tmp_path):
    from nmd_runtime import history_download

    with patch.object(
        history_download, "_get", side_effect=AssertionError("unexpected transport")
    ):
        rc, r = ask(tmp_path, "亚华电子以前为什么上龙虎榜？", True)
        assert rc == 0 and r["days"] == 0 and r["kind"] == "search"
        rc, r = ask(tmp_path, "查本地历史：301337")
        assert rc == 0 and r["days"] == 0
        rc, r = ask(tmp_path, "查源站 龙虎榜：301337", True)
        assert rc and "离线" in r["message"]
        rc, r = ask(tmp_path, "查源站 龙虎榜：2024-01-05")
        assert rc != 0
        rc, r = ask(tmp_path, "同期有哪些相关新闻？")
        assert rc and "先查" in r["message"]
        rc, r = ask(tmp_path, "把 2024 年 1 月 5 日的龙虎榜下载下来")
        assert rc and r["status"] == "needs_confirmation"


def test_local_word_not_disclosed_as_stock_name(tmp_path):
    from nmd_runtime import history_download

    with patch.object(
        history_download, "_get", side_effect=AssertionError("unexpected network")
    ):
        for prefix in ("本地", "本机", "已保存", "离线"):
            rc, r = ask(tmp_path, prefix + "亚华电子以前为什么上龙虎榜？")
            assert rc == 0 and r["days"] == 0 and r["kind"] == "search"
            assert r["query"]["groups"] == [["亚华电子"]]


def test_gld_counts_before_display_limit(tmp_path):
    from datetime import date
    from test_undated_market import chart
    from nmd_runtime import history_download

    # A fixed month of NY trading dates; the display cap must not change the match count.
    dates = [date(2024, 4, d) for d in range(1, 30) if date(2024, 4, d).weekday() < 5]
    for count in (20, 21):
        days = dates[:count]
        raw = chart(count)
        bar = raw["chart"]["result"][0]
        bar["timestamp"] = [
            (d - date(1970, 1, 1)).days * 86400 + 13 * 3600 + 1800 for d in days
        ]
        bar["indicators"]["quote"][0]["volume"] = list(range(count))
        with patch.object(
            history_download, "_get", return_value=json.dumps(raw).encode()
        ):
            rc, result = ask(tmp_path, "查源站 GLD")
        assert rc == 0 and result["matched"] == count
        assert [(r["date"], r["volume"]) for r in result["rows"]] == [
            (days[i].isoformat(), i) for i in range(count - 1, count - 21, -1)
        ]
        assert f"匹配 {count} 条，显示 20 条" in result["message"]
    assert not list(tmp_path.iterdir())
