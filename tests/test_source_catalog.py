from contextlib import closing
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from nmd_runtime import source_catalog as catalog, us_screen
from test_us_screen import nasdaq, stock


class SourceDiscovery(unittest.TestCase):
    def test_identity_scope_and_corrupt_receipts(self):
        with TemporaryDirectory() as t:
            root = Path(t)

            def states():
                return {
                    r["source"]: r
                    for r in catalog.query(root, "us", "snapshot")["sources"]
                }

            self.assertEqual(states()[us_screen.NQ]["evidence"], "absent")
            self.assertEqual(list(root.iterdir()), [])
            with patch.object(
                us_screen,
                "download",
                return_value=json.dumps(nasdaq(stock("DEMO"))).encode(),
            ):
                meta = us_screen.refresh(root)
            rows = states()
            self.assertEqual(rows[us_screen.NQ]["snapshot_id"], meta["snapshot_id"])
            self.assertEqual(rows[us_screen.YF]["evidence"], "other_source")
            self.assertIsNone(rows[us_screen.YF]["last_success_at"])
            with closing(sqlite3.connect(root / us_screen.PATH)) as db, db:
                db.execute("UPDATE receipt SET meta='{}'")
            self.assertEqual(states()[us_screen.NQ]["evidence"], "invalid_receipt")
            self.assertEqual(catalog.query(root, "crypto", "research")["matched"], 0)

    def test_delivery_and_rss_are_not_installed_article_readers(self):
        with TemporaryDirectory() as t:
            root = Path(t)
            news = catalog.query(root, "global", "news", include_registered=True)[
                "sources"
            ]
            self.assertTrue(
                any(
                    r["source"] == "cn-gelonghui-live"
                    and r["delivery"] == "inventory_only"
                    and r["command"] is None
                    for r in news
                )
            )
            self.assertNotIn("jin10-flash", {r["source"] for r in news})
            feeds = catalog.query(root, "crypto", "bars")["sources"]
            self.assertTrue(
                any(
                    r["source"] == "deribit"
                    and r["local_state"] == "missing_prerequisite"
                    for r in feeds
                )
            )
            news = catalog.query(root, "a", "news")["sources"]
            self.assertEqual({r["type"] for r in news}, {"article", "flash"})
