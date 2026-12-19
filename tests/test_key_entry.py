import io
import os
import unittest
from unittest.mock import patch

import operator_config.keys as operator_keys
from nmd_runtime import credentials as c


class KeyEntry(unittest.TestCase):
    def test_blank_cancel_and_replace(self):
        for old, answer, value, writes in [
            ("prior", "", "ignored", 0),
            ("prior", "y", "", 0),
            ("prior", "y", "new-demo", 1),
            (None, "", "new-demo", 1),
        ]:
            with (
                self.subTest(old=bool(old), answer=answer, blank=not value),
                patch.object(c, "read_saved", return_value=old),
                patch.object(c, "write_saved") as store,
                patch.object(c, "terminal", return_value=True),
                patch("builtins.input", return_value=answer),
                patch("getpass.getpass", return_value=value),
                patch.dict(os.environ, {}, clear=True),
                patch("sys.stdout", new_callable=io.StringIO) as out,
            ):
                c.enter("fmp")
                self.assertEqual(store.call_count, writes)
                self.assertNotIn("new-demo", out.getvalue())

    def test_no_terminal_and_env_precedence(self):
        with (
            patch.object(c, "terminal", return_value=False),
            patch.object(c, "read_saved", side_effect=AssertionError("vault accessed")),
        ):
            with self.assertRaisesRegex(ValueError, "terminal"):
                c.enter("fmp")
            with patch.dict(
                os.environ,
                {"TUSHARE_TOKEN": "official", "TUSHARE_REPLAY_KEY": "relay"},
                clear=True,
            ):
                self.assertEqual(
                    (c.resolve("tushare-pro"), operator_keys.resolve("tushare-replay")),
                    ("official", "relay"),
                )

    def test_hidden_input_failure_never_saves(self):
        import getpass
        import warnings

        for error in (EOFError, KeyboardInterrupt, getpass.GetPassWarning):

            def failed(*args):
                if error is getpass.GetPassWarning:
                    warnings.warn("cannot disable echo", error)
                    return "unsafe"
                raise error

            with (
                self.subTest(error=error),
                patch.object(c, "terminal", return_value=True),
                patch.object(c, "read_saved", return_value=None),
                patch("getpass.getpass", side_effect=failed),
                patch.object(c, "write_saved") as store,
            ):
                try:
                    c.enter("fmp")
                except ValueError:
                    pass
                store.assert_not_called()
