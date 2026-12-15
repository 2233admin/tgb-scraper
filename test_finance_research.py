from unittest.mock import patch
from nmd_runtime import finance_research as research


def row(start, end, ocf, capex):
    return dict(
        start=start,
        end=end,
        ocf=ocf,
        capex=capex,
        filing_url="https://www.sec.gov/Archives/edgar/data/1/report.htm",
        evidence=[
            {
                "metric": "ocf",
                "tag": "CFO",
                "start": start,
                "end": end,
                "value": ocf,
                "url": "https://www.sec.gov/Archives/edgar/data/1/report.htm",
                "accession": "fixture",
            },
            {
                "metric": "capex",
                "tag": "PPE",
                "start": start,
                "end": end,
                "value": capex,
                "url": "https://www.sec.gov/Archives/edgar/data/1/report.htm",
                "accession": "fixture",
            },
        ],
    )


def test_common_period_and_offline_recalculation(tmp_path):
    q = ("2024-07-01", "2024-09-30")
    newer = ("2024-10-01", "2024-12-31")

    def data(cik, get):
        return (
            {q: row(*q, 70, 80), newer: row(*newer, 110, 20)}
            if int(cik) == 1
            else {q: row(*q, 65, 10)}
        )

    with (
        patch.object(
            research,
            "_issuers",
            return_value={"AAA": "0000000001", "BBB": "0000000002"},
        ),
        patch.object(research, "_collect", side_effect=data),
    ):
        live = research.answer(
            tmp_path,
            ["AAA", "BBB"],
            None,
            offline=False,
            user_agent="Fixture fixture@example.test",
            reasons=False,
        )
    with patch.object(
        research, "_transport", side_effect=AssertionError("offline accessed network")
    ):
        saved = research.answer(
            tmp_path, ["AAA", "BBB"], None, offline=True, user_agent=None, reasons=False
        )
        absent = research.answer(
            tmp_path,
            ["CCC", "AAA"],
            (2024, 3),
            offline=True,
            user_agent=None,
            reasons=False,
        )
    assert (
        live["comparable"]
        and saved["rows"] == live["rows"]
        and [r["fcf"] for r in saved["rows"]] == [-10, 55]
    )
    assert (
        not absent["comparable"]
        and "CCC" in absent["errors"]
        and absent["rows"][0]["symbol"] == "AAA"
    )


def test_nonmatching_windows_not_ranked(tmp_path):
    a = ("2024-07-01", "2024-09-30")
    b = ("2024-06-30", "2024-09-28")
    with (
        patch.object(
            research,
            "_issuers",
            return_value={"AAA": "0000000001", "BBB": "0000000002"},
        ),
        patch.object(
            research,
            "_collect",
            side_effect=[{a: row(*a, 12, 10)}, {b: row(*b, 18, 10)}],
        ),
    ):
        result = research.answer(
            tmp_path,
            ["AAA", "BBB"],
            None,
            offline=False,
            user_agent="Fixture fixture@example.test",
            reasons=False,
        )
    assert (
        not result["comparable"]
        and result["period"] is None
        and len(result["rows"]) == 2
    )
