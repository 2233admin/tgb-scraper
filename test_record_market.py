import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from nmd_runtime.record_market import rows


class MarketRowsTest(unittest.TestCase):
    def test_rejects_paths(self):
        for selector in ('../outside', 'https://host/file', '*', 'C:secret', None):
            with self.subTest(selector=selector), self.assertRaises(ValueError):
                next(rows('commodities', '.', selector))
        for root in ('https://host/file', '//host/share', r'\\host\share'):
            with self.assertRaises(ValueError):
                next(rows('coinglass_replay', root))

    def test_manifest_must_match_pin(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'data/crypto/_manifest/coinglass-replay-20261208'
            folder.mkdir(parents=True)
            (folder / 'receipt.json').write_bytes(b'{}')
            with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                next(rows('coinglass_replay', tmp, 'price-BTC'))

    @unittest.skipUnless(shutil.which('duckdb'), 'local duckdb CLI required')
    def test_parquet_preserves_source_times(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / 'data/commodities/pit/daily_bar_pit/source=yahoo_chart/symbol=GLD'
            folder.mkdir(parents=True)
            sql = "COPY (SELECT 'GLD' AS symbol, DATE '2024-01-02' AS event_time, NULL AS available_at) TO 'part-example.parquet' (FORMAT PARQUET)"
            subprocess.run(['duckdb', '-init', os.devnull, '-c', sql], cwd=folder, check=True)
            [(key, day, label, data)] = rows('commodities', tmp, 'GLD')
            self.assertEqual((day, label), ('2024-01-02', 'GLD'))
            self.assertIsNone(data['available_at'])
            self.assertNotIn('source_updated_at', data)
            self.assertEqual(key, data['origin'] + ':0')
            self.assertFalse(Path(data['origin']).is_absolute())

    @unittest.skipUnless(os.environ.get('KATANA_RECORD_TEST_ROOT'), 'explicit checkout required')
    def test_frozen_revision(self):
        result = list(rows('coinglass_replay', os.environ['KATANA_RECORD_TEST_ROOT'], 'liq-BTC'))
        key, day, tag, revision = result[-1]
        self.assertEqual((day, tag, revision['state']), ('2026-12-08', 'liq-BTC', 'unresolved_revision'))
        self.assertEqual(revision['long_liquidation_usd'], '391948.42')
        self.assertEqual(result[-2][3]['long_liquidation_usd'], '391948.43')
        self.assertNotEqual(result[-2][0], key)
