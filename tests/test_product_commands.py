import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
ENTRY = 'newsroom.and_market_data'


class ProductCommands(unittest.TestCase):
    def invoke(self, cwd, *args):
        env = {**os.environ, 'PYTHONPATH': str(ROOT)}
        return subprocess.run([sys.executable, '-B', '-X', 'utf8', '-m', ENTRY, *args],
                              cwd=cwd, capture_output=True, encoding='utf8', timeout=10, env=env)

    def test_market_filter_outside_checkout(self):
        with tempfile.TemporaryDirectory() as cwd:
            result = self.invoke(cwd, 'jobs', '--market', 'global')
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = json.loads(result.stdout)
            expected = [r['id'] for r in json.loads((ROOT/'crawlers.json').read_bytes())['jobs'] if r.get('market') == 'global']
            self.assertTrue(expected)
            self.assertEqual([r['id'] for r in rows], expected)
            self.assertEqual({r['market'] for r in rows}, {'global'})

    def test_unknown_article_and_invalid_accession_fail_closed(self):
        with tempfile.TemporaryDirectory() as cwd:
            for args in [('news', 'read', 'unconfigured', 'abc'), ('filings', 'manifest', '../escape')]:
                with self.subTest(args=args):
                    result = self.invoke(cwd, *args)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, '')
                    self.assertNotIn('Traceback', result.stderr)
