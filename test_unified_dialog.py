from pathlib import Path
from unittest.mock import patch
import io, json
from contextlib import redirect_stdout
from nmd_runtime.finance_dialog import run
from nmd_runtime import finance_research as fr, history_download as hd


def test_finance_to_press_in_one_offline_session(tmp_path):
    day = "2024-08-10"
    title = "微软数据中心扩建"
    url = "https://www.chinanews.com/"
    with patch.dict(
        hd.SOURCES,
        {
            "cn-chinanews-index": (
                "test",
                day,
                lambda *_: dict(
                    records=[
                        dict(date=day, title=t, url=url)
                        for t in (title, "谷歌数据中心", "微软零售")
                    ],
                    url=url,
                    scope="测试目录",
                    complete=False,
                ),
            )
        },
    ):
        hd.download(tmp_path, "cn-chinanews-index", day)
    fr._save(
        fr._database(tmp_path),
        dict(
            cik="0000789019",
            symbol="MSFT",
            start="2024-07-01",
            end="2024-09-30",
            ocf=200,
            capex=100,
            filing_url="fixture",
            evidence=[],
            checked_at="2024-11-01",
        ),
    )
    out = io.StringIO()
    with (
        patch("socket.socket.connect", side_effect=AssertionError("offline")),
        patch(
            "sys.stdin",
            io.StringIO("微软 2024Q3 FCF\n那一季有提到数据中心的报道吗？\n最新快讯\n"),
        ),
        redirect_stdout(out),
    ):
        rc = run(tmp_path, offline=True, json_output=True)
    finance, news, wire = map(json.loads, out.getvalue().splitlines())
    assert (
        finance["rows"][0]["fcf"] == 100
        and news["matched"] == 1
        and news["rows"][0]["record"]["title"] == title
    )
    assert (
        news["query"]["start"] == "2024-07-01" and news["query"]["end"] == "2024-09-30"
    )
    assert rc != 0 and wire["domain"] == "news" and wire["status"] == "error"


def test_no_scope_is_not_a_negative_result(tmp_path):
    out = io.StringIO()
    with redirect_stdout(out):
        run(tmp_path, "亚华电子以前为什么上龙虎榜？", offline=True, json_output=True)
    obj = json.loads(out.getvalue())
    assert obj["days"] == 0 and obj["query"]["groups"] == [["亚华电子"]]
    assert "未收录" in obj["message"] and "没有上榜" not in obj["message"]
