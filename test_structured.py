import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from nmd_runtime import structured


class StructuredTest(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_exact_key_raw_and_failed_refresh(self):
        day = '2026-12-10'
        raw = json.dumps({'success': True, 'code': '200', 'data': [dict(indexCode='000300', tradeDate='20261210', open=4009, high=4053, low=3993, close=4016.95)]}).encode()
        with patch('nmd_runtime.structured.download', return_value=raw), patch('nmd_runtime.structured.shanghai_today',return_value=structured.date(2026,12,11)):
            structured.sync(self.root, 'csi300')
        row = structured.get(self.root, 'csi300', '000300', day, 'close')
        self.assertEqual((row['value'], row['unit']), (4016.95,'points'))
        self.assertEqual(hashlib.sha256((self.root / row['raw_path']).read_bytes()).hexdigest(), row['sha256'])
        with self.assertRaises(ValueError):
            structured.get(self.root, 'csi300', '000300','2026-12-11','close')
        with patch('nmd_runtime.structured.download', return_value=b'{}'), self.assertRaises((KeyError,ValueError)):
            structured.sync(self.root, 'csi300')
        self.assertEqual(structured.get(self.root,'csi300','000300',day,'close'),row)

    def test_refuses_foreign_series_and_nonfinite(self):
        for code, close in [('000001', 1), ('000300', None)]:
            raw = json.dumps({'success': True,'code':'200','data':[dict(indexCode=code, tradeDate='20261210',open=1,high=1,low=1,close=close)]}).encode()
            with patch('nmd_runtime.structured.download', return_value=raw), patch('nmd_runtime.structured.shanghai_today',return_value=structured.date(2026,12,11)), self.assertRaises(ValueError):
                structured.sync(self.root, 'csi300')
