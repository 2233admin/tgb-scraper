import io
import json
import unittest
from unittest.mock import patch, Mock

from nmd_runtime import finance_dialog as dialog


class FinanceDialog(unittest.TestCase):
    def setUp(self):
        self.core = Mock()
        self.core.valid_user_agent.side_effect = lambda value: "@" in value
        self.load = self.enterContext(
            patch.object(dialog, "import_module", return_value=self.core)
        )
        self.enterContext(patch.dict("os.environ", {"SEC_USER_AGENT": ""}))
        self.out = self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.err = self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.core.answer.side_effect = self.answer

    @staticmethod
    def answer(root, symbols, quarter, *, offline, user_agent, reasons):
        year = quarter[0] if quarter else 2022
        period = dict(start=f"{year}-07-01", end=f"{year}-09-30")
        rows = [
            dict(
                symbol=s,
                **period,
                ocf=300,
                capex=100 + i,
                fcf=200 - i,
                filing_url="filing",
                evidence=[
                    dict(
                        metric="OCF",
                        tag="tag",
                        start="Jan",
                        end=end,
                        value=v,
                        url=url,
                        accession="acc",
                    )
                    for end, v, url in [
                        ("Sep", 500, "current-ytd"),
                        ("Jun", 200, "prior-ytd"),
                    ]
                ],
                discussion=dict(
                    status="verified",
                    quotes=[
                        dict(
                            text="Capital expenditures rose.",
                            url="quote-url",
                            source="10-Q",
                        )
                    ],
                ),
            )
            for i, s in enumerate(symbols)
        ]
        return dict(
            symbols=symbols,
            period=period,
            rows=rows,
            comparable=True,
            errors={},
            mode="offline",
        )

    def test_help_and_rejections_do_not_load_research(self):
        self.assertEqual(dialog.run(".", "帮助"), 0)
        for q in (
            "微软全年",
            "微软营收",
            "苹果2024",
            "谷歌Q2",
            "微软和苹果和谷歌",
            "投资建议",
            "去年同期",
            "NVDA EPS",
            "微软2024Q2到2024Q3",
        ):
            with self.subTest(q=q):
                self.assertNotEqual(dialog.run(".", q), 0)
        self.load.assert_not_called()

    def test_one_shot_missing_contact(self):
        self.assertNotEqual(dialog.run(".", "IBM FCF"), 0)
        self.assertIn("--offline", self.out.getvalue())
        self.core.answer.assert_not_called()

    def test_json_one_shot(self):
        self.assertEqual(
            dialog.run(
                ".",
                "微软和谷歌 2024年第三季度的自由现金流谁更高？",
                offline=True,
                json_output=True,
            ),
            0,
        )
        result = json.loads(self.out.getvalue())
        self.assertEqual(result["symbols"], ["MSFT", "GOOGL"])
        self.assertEqual(result["rows"][0]["fcf"], 200)
        self.core.answer.assert_called_once_with(
            ".",
            ["MSFT", "GOOGL"],
            (2024, 3),
            offline=True,
            user_agent=None,
            reasons=False,
        )

    def test_piped_session_preserves_success_and_evidence(self):
        with patch(
            "sys.stdin",
            io.StringIO(
                "微软与苹果\noffline\n不支持的指标\n去年同期呢？\n为什么？是因为数据中心吗？\n"
            ),
        ):
            self.assertEqual(dialog.run("."), 0)
        calls = self.core.answer.call_args_list
        self.assertEqual([c.args[2] for c in calls], [None, (2021, 3), (2021, 3)])
        self.assertTrue(calls[-1].kwargs["reasons"])
        for marker in (
            "current-ytd",
            "prior-ytd",
            "quote-url",
            "不能仅凭",
            "较高：MSFT",
            "USD",
        ):
            self.assertIn(marker, self.out.getvalue())

    def test_incomparable_and_unknown(self):
        result = self.answer(
            ".", ["NVDA", "AMZN"], None, offline=True, user_agent=None, reasons=True
        )
        result["comparable"] = False
        result["rows"][0].pop("discussion")
        self.core.answer.side_effect = [result]
        self.assertEqual(dialog.run(".", "英伟达和亚马逊为什么？", offline=True), 0)
        self.assertIn("不做比较", self.out.getvalue())
        self.assertIn("原因未知", self.out.getvalue())
        self.assertNotIn("较高：", self.out.getvalue())

    def test_reasons_reject_date_drift(self):
        original = self.answer(
            ".", ["META"], None, offline=True, user_agent=None, reasons=False
        )
        shifted = dict(original, period=dict(original["period"], start="2022-07-02"))
        self.core.answer.side_effect = [original, shifted]
        with patch("sys.stdin", io.StringIO("脸书\n为什么\n")):
            self.assertNotEqual(dialog.run(".", offline=True, json_output=True), 0)
        self.assertIn(
            "相同起止日期", json.loads(self.out.getvalue().splitlines()[-1])["error"]
        )

    def test_colloquial_fcf_questions_and_difference(self):
        for question in (
            "微软和谷歌最近一季谁的自由现金流更多？",
            "微软和谷歌最近一个季度，谁在买完设备后还剩更多现金？",
        ):
            with self.subTest(question=question):
                self.out.seek(0)
                self.out.truncate()
                self.assertEqual(dialog.run(".", question, offline=True), 0)
                self.assertIn("自由现金流较高：MSFT", self.out.getvalue())
                self.assertIn("FCF +1 = OCF +0 − CapEx (-1)", self.out.getvalue())
                self.assertIn("离线缓存", self.out.getvalue())

    def test_capex_ranking_persists_across_followups(self):
        with patch(
            "sys.stdin",
            io.StringIO("苹果和亚马逊资本开支谁更多？\n去年同期呢？\n为什么？\n"),
        ):
            self.assertEqual(dialog.run(".", offline=True), 0)
        self.assertEqual(self.out.getvalue().count("资本开支较高：AMZN"), 3)
        self.assertNotIn("自由现金流较高", self.out.getvalue())

    def test_sign_question_requires_year_then_uses_actual_signs(self):
        question = "为什么三季度微软的自由现金流依然为正，谷歌却出现了负值？"
        self.assertNotEqual(dialog.run(".", question, offline=True), 0)
        self.load.assert_not_called()
        self.assertIn("年份", self.out.getvalue())
        self.assertEqual(
            dialog.run(".", question.replace("三季度", "2024年三季度"), offline=True), 0
        )
        self.assertIn("GOOGL 的自由现金流为正", self.out.getvalue())
        self.assertTrue(self.core.answer.call_args.kwargs["reasons"])

    def test_empty_cache_cancel_and_retry_in_same_session(self):
        empty = dict(
            rows=[],
            errors={"IBM": "本工作区还没有保存该公司的财报，请先联网查询。"},
            period=None,
        )
        self.core.answer.side_effect = [
            empty,
            empty,
            self.answer(
                ".", ["IBM"], None, offline=False, user_agent="reader", reasons=False
            ),
        ]
        with patch(
            "sys.stdin",
            io.StringIO("IBM FCF\n\nIBM FCF\nReader user@example.invalid\n"),
        ):
            self.assertEqual(dialog.run("."), 0)
        self.assertNotIn("输入「离线」", self.err.getvalue())
        self.assertNotIn("offline", self.err.getvalue())
        self.assertIn("IBM", self.err.getvalue())
        self.assertIn("FCF 200", self.out.getvalue())
        self.assertEqual(
            [c.kwargs["offline"] for c in self.core.answer.call_args_list],
            [True, True, False],
        )

    def test_partial_cache_offer_names_available_company_and_never_ranks(self):
        partial = self.answer(
            ".", ["IBM"], (2024, 3), offline=True, user_agent=None, reasons=False
        )
        partial.update(
            symbols=["IBM", "MSFT"],
            comparable=False,
            period=None,
            errors={"MSFT": "本地没有该季度"},
        )
        self.core.answer.side_effect = [partial]
        with patch("sys.stdin", io.StringIO("IBM 与微软 2024Q3 FCF\n离线\n")):
            self.assertEqual(dialog.run("."), 1)
        self.assertIn("IBM", self.err.getvalue())
        self.assertIn("MSFT", self.err.getvalue())
        self.assertIn("离线", self.err.getvalue())
        text = self.out.getvalue()
        self.assertLess(text.index("不做比较"), text.index("申报文件："))
        self.assertNotIn("较高：", text)

    def test_answer_and_period_precede_evidence(self):
        self.assertEqual(
            dialog.run(".", "微软和谷歌最近一季谁的自由现金流更多？", offline=True), 0
        )
        text = self.out.getvalue()
        preamble = text.partition("申报文件：")[0]
        for value in (
            "自由现金流较高：MSFT",
            "2022-07-01",
            "2022-09-30",
            "离线缓存",
            "200",
            "199",
        ):
            self.assertIn(value, preamble)
        self.assertIn("prior-ytd", text)
