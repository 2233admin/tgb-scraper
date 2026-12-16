import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from nmd_runtime import us_screen


def nasdaq(*rows):
    return {'status':{'rCode':200},'data':{'rows':list(rows),'headers':{'lastsale':'Last Sale','volume':'Volume','marketCap':'Market Cap','pctchange':'% Change'},'asOf':None}}


def stock(symbol, cap='11000000000.00', change='3%'):
    return dict(symbol=symbol,name=symbol+' Common Stock',marketCap=cap,lastsale='$12.30',volume='1234567',pctchange=change)


class LocalScreen(unittest.TestCase):
    def test_offline_rules_atomic_refresh_and_coverage(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(us_screen,'download',return_value=json.dumps(nasdaq(stock('B'),stock('A',change='-2%'),stock('C',cap=''))).encode()):
                receipt = us_screen.refresh(root)
            with patch.object(us_screen,'download',side_effect=AssertionError('network during read')):
                result = us_screen.screen(root,'not (mcap < 10b) and 1 < change_pct < 4',10)
                self.assertEqual([x['symbol'] for x in result['matches']],['B'])
                self.assertEqual(result['snapshot_id'],receipt['snapshot_id'])
                self.assertEqual(result['missing']['mcap'],1)
                self.assertEqual(us_screen.screen(root,'mcap > 10b or change_pct > 2',1)['matched'],3)
                self.assertEqual(us_screen.screen(root,'change_pct > 15',10)['matched'],0)
                for rule in ('pe > 1','relvol > 2','mcap.__class__','abs(volume) > 3','1+1','mcap > 1;'):
                    with self.subTest(rule=rule), self.assertRaises(ValueError): us_screen.screen(root,rule,1)
            with patch.object(us_screen,'download',return_value=json.dumps(nasdaq(stock('A'),stock('A'))).encode()), self.assertRaises(ValueError): us_screen.refresh(root)
            self.assertEqual(us_screen.screen(root,'mcap > 10b',10)['snapshot_id'],receipt['snapshot_id'])

    def test_imported_quotes_distinguish_stale_session_and_missing_pe(self):
        row = dict(symbol='DEMO',shortName='Example',market='us_market',quoteType='EQUITY',currency='USD',
                   regularMarketPrice=12,marketCap=12e9,trailingPE=16,regularMarketVolume=1000,
                   averageDailyVolume3Month=400,regularMarketTime=1796850000,postMarketTime=1796853600,
                   gmtOffSetMilliseconds=-18000000,marketState='POST',postMarketChangePercent=3)
        rows = [row,dict(row,symbol='OLD',postMarketTime=row['postMarketTime']-86400,trailingPE=None),dict(row,currency='EUR')]
        with TemporaryDirectory() as tmp:
            root = Path(tmp); file = root/'example.json'
            file.write_text(json.dumps({'finance':{'error':None,'result':[dict(canonicalName='MOST_ACTIVES',start=0,total=9,count=3,quotes=rows)]}}))
            r = us_screen.refresh(root,yahoo_file=file)
            self.assertEqual((r['source_rows'],r['provider_total'],r['securities']),(3,9,2))
            for key in ('pe','afterhours'): self.assertEqual(r['missing'][key],1)
            matched = us_screen.screen(root,'0 < pe < 25 and relvol_raw > 2 and afterhours > 2',5)['matches']
            self.assertEqual([(r['symbol'],r['relvol_raw']) for r in matched],[('DEMO',2.5)])
            with self.assertRaisesRegex(ValueError,'no stock snapshot'): us_screen.screen(root/'other','pe > 0',5)
