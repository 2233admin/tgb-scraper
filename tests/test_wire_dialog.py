import json
import unittest
from unittest.mock import patch

from nmd_runtime import latest_news, wire_dialog


PUBLISHED = "2025-03-07T14:05:00+08:00"
FETCHED = "2025-03-07T06:11:29+00:00"
ARTICLE = dict(
    kind="headline",
    source_id="cn-chinanews-finance",
    publisher="中国新闻网",
    title="测试报道标题",
    text="不应转发的报道正文",
    published_at=PUBLISHED,
    fetched_at=FETCHED,
    url="https://www.chinanews.com.cn/cj/2025/03-07/123456.shtml",
    use_status="reference_cache_only",
)
FLASH = dict(
    kind="flash",
    source_id="cn-wallstreetcn-live",
    publisher="华尔街见闻",
    title="",
    text="沪深市场测试简讯。",
    published_at=PUBLISHED,
    fetched_at=FETCHED,
    url="https://wallstreetcn.com/livenews/123456",
    use_status="reference_cache_only",
)


class WireDialogTests(unittest.TestCase):
    def test_one_current_source_item(self):
        for question, row in (
            ("看一条最新财经新闻", ARTICLE),
            ("查一条最新财经新闻", ARTICLE),
            ("看一条最新新闻", ARTICLE),
            ("换成 A 股快讯", FLASH),
            ("最新快讯", FLASH),
            ("最新快讯呢？", FLASH),
        ):
            with (
                self.subTest(question=question),
                patch.object(latest_news, "collect", return_value=row) as read,
            ):
                reply = wire_dialog.handle(question, offline=False)
                read.assert_called_once_with(row["kind"])
                self.assertEqual(json.loads(json.dumps(reply)), reply)
                self.assertEqual((reply["domain"], reply["status"]), ("news", "ok"))
                for field in (
                    "kind",
                    "publisher",
                    "source_id",
                    "published_at",
                    "fetched_at",
                    "url",
                    "use_status",
                    "title",
                ):
                    self.assertEqual(reply["item"][field], row[field])
                for detail in (
                    row["publisher"],
                    f"发布时间：{PUBLISHED}",
                    f"抓取时间：{FETCHED}",
                    row["url"],
                    row["title"] or row["text"],
                ):
                    self.assertIn(detail, reply["message"])
                if row is FLASH:
                    self.assertEqual(reply["item"]["brief"], FLASH["text"])
                else:
                    self.assertNotIn(
                        ARTICLE["text"], json.dumps(reply, ensure_ascii=False)
                    )

    def test_long_wire_text_cannot_bury_the_origin_or_dump_the_body(self):
        row = dict(
            FLASH, title="测试标题" * 500, text="沪指测试。\n" * 500 + "不应展示的尾段"
        )
        with patch.object(latest_news, "collect", return_value=row):
            reply = wire_dialog.handle("最新快讯", offline=False)
        self.assertLessEqual(len(reply["message"]), 512)
        self.assertIn(row["url"], reply["message"])
        self.assertTrue(reply["item"]["brief"].startswith("沪指测试。"))
        self.assertNotIn("不应展示的尾段", json.dumps(reply, ensure_ascii=False))

    def test_non_current_and_other_dialogues_fall_through(self):
        with patch.object(latest_news, "collect") as read:
            for question in (
                "那一季有什么财经新闻？",
                "看那一季的最新快讯",
                "查历史财经新闻",
                "以前的最新财经新闻",
                "去年同期的快讯",
                "查2024年3月的新闻",
                "在已保存的最新快讯里搜索央行",
                "微软最近一季的自由现金流呢？",
                "最新快讯是什么意思？",
                "看看新闻主持人是谁",
                "帮助",
                "",
            ):
                with self.subTest(question=question):
                    self.assertIsNone(wire_dialog.handle(question, offline=False))
            read.assert_not_called()

    def test_topic_filter_is_not_a_request_for_an_unfiltered_item(self):
        with patch.object(latest_news, "collect") as read:
            for question in (
                "查一条关于新能源的最新财经新闻",
                "英伟达最新快讯",
                "看一条最新财经新闻，只要和降息有关的",
                "换成半导体快讯",
                "有没有关于芯片的新闻？",
                "最新快讯：央行降息",
            ):
                with self.subTest(question=question):
                    reply = wire_dialog.handle(question, offline=False)
                    self.assertEqual(
                        (reply["domain"], reply["status"]), ("news", "error")
                    )
                    self.assertIn("主题", reply["message"])
                    self.assertNotIn("item", reply)
            read.assert_not_called()

    def test_offline_and_failed_read_never_reuse_a_previous_item(self):
        with patch.object(
            latest_news,
            "collect",
            side_effect=[ARTICLE, ValueError("HTTP 503"), TimeoutError("timed out")],
        ) as read:
            question = "看一条最新财经新闻"
            self.assertEqual(
                wire_dialog.handle(question, offline=False)["status"], "ok"
            )
            for offline, reason in (
                (True, "离线"),
                (False, "HTTP 503"),
                (False, "timed out"),
            ):
                with self.subTest(reason=reason):
                    reply = wire_dialog.handle(question, offline=offline)
                    self.assertEqual(
                        (reply["domain"], reply["status"]), ("news", "error")
                    )
                    self.assertIn(reason, reply["message"])
                    self.assertNotIn("item", reply)
                    self.assertNotIn(ARTICLE["title"], reply["message"])
            self.assertEqual(read.call_count, 3)
