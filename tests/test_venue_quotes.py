import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from nmd_runtime import venue_quotes as v
from nmd_runtime.us_screen import screen


def quote(symbol,market):
    exchange,currency = {'us':('NASDAQ','USD'),'a':('Shanghai Stock Exchange','CNY'),'hk':('Hong Kong Stock Exchange','HKD')}[market]
    return dict(symbol=symbol, name='Company',type='STOCK',subType='Common Stock',code=0,exchange=exchange,currencyCode=currency,last='50',volume='2,000',tendayavgvol='1K',pe='20',fpe='55',mktcapView='12B',last_time='2026-12-09T11:00:00-0500' if market=='us' else '2026-12-09T15:00:00+0800',change_pct='UNCH')


def session(day):
    return {'status':{'rCode':200},'data':{'previousInfo':' Market Close: $40','lastUpdateInfo':[f'Data last updated Dec {day}, 2026 08:00 PM ET.'],'infoTable':{'headers':{'consolidated':'After-Hours Consolidated Last Trade'},'rows':[{'consolidated':'$41 +1 (+2.50%)'}]}}}


class VenueQuotes(unittest.TestCase):
    def test_prior_post_never_becomes_current_and_venues_coexist(self):
        def response(host,path):
            if 'extended-trading' in path: data=session(8)
            elif 'coinbase' in host: data={'open':'80','last':'100','volume':'50','volume_30day':'600'}
            else: data={'FormattedQuoteResult':{'FormattedQuote':[quote('ABC','us')]}}
            return json.dumps(data).encode()
        with TemporaryDirectory() as tmp, patch.object(v,'get_current',side_effect=response):
            root=Path(tmp)
            v.refresh(root,'us',['ABC']); v.refresh(root,'crypto',['BTC-USD'])
            r=screen(root,'0 < pe < 30 and relvol_raw > 1 and last_post_pct > 2',venue='us')
            row,=r['matches']; self.assertEqual((row['pe'],row['relvol_raw'],row['last_post_pct'],row['afterhours']),(20,2,2.5,None))
            self.assertIn('2026-12-08',row['post_time'])
            self.assertEqual(screen(root,'relvol_raw > 2',venue='crypto')['matches'][0]['relvol_raw'],2.5)
            with self.assertRaisesRegex(ValueError,'not available'): screen(root,'pe > 0',venue='crypto')
            with self.assertRaises(ValueError): v.refresh(root,'hk',['ABC'])
            self.assertEqual(screen(root,'volume > 0',venue='us')['snapshot_id'],r['snapshot_id'])

    def test_equity_market_mismatch_and_bad_denominator(self):
        q=quote('700-HK','hk'); q['tendayavgvol']='0'
        self.assertIsNone(v.equity(q,'hk')['relvol_raw'])
        q['currencyCode']='USD'
        with self.assertRaises(ValueError): v.equity(q,'hk')

    def test_current_post_requires_matching_close_and_session_label(self):
        row = dict(regular_time='2026-12-09T16:00:00-05:00',price=40)
        v.post_session(session(9),row)
        self.assertEqual(row['afterhours'],2.5)
        mismatch = dict(regular_time=row['regular_time'],price=45)
        v.post_session(session(9),mismatch)
        self.assertNotIn('afterhours',mismatch)
        report=session(9); report['data']['infoTable']['headers']['consolidated']='Pre-Market Last Trade'
        with self.assertRaisesRegex(ValueError,'not a Nasdaq after-hours'): v.post_session(report,mismatch)
