"""ES (13874A) positions from the CFTC Traders in Financial Futures futures-only report."""

import json
import re
from datetime import date, datetime
from urllib.parse import urlencode

_ENDPOINT = 'https://publicreporting.cftc.gov/resource/gpe5-46if.json'
_SYMBOL = '13874A'
_GROUPS = {
    'asset_manager': ('asset_mgr_positions_long', 'asset_mgr_positions_short'),
    'leveraged_money': ('lev_money_positions_long', 'lev_money_positions_short'),
    'dealer': ('dealer_positions_long_all', 'dealer_positions_short_all'),
    'other_reportable': ('other_rept_positions_long', 'other_rept_positions_short'),
    'nonreportable': ('nonrept_positions_long_all', 'nonrept_positions_short_all'),
}


def _contracts(report, field):
    raw = report.get(field)
    if not re.fullmatch(r'[0-9]+', str(raw)):
        raise ValueError(f'Invalid CFTC contract count: {field}')
    return int(raw)


def fetch_cftc(fetch, today):
    """Select by position report date, not publication or collection date."""
    cutoff = date.fromisoformat(str(today))
    url = _ENDPOINT + '?' + urlencode({
        'cftc_contract_market_code': _SYMBOL,
        '$where': f"report_date_as_yyyy_mm_dd <= '{cutoff}T00:00:00.000'",
        '$order': 'report_date_as_yyyy_mm_dd DESC', '$limit': 1,
    })
    reports = json.loads(fetch(url))
    if reports == []:
        return []
    if not isinstance(reports, list) or len(reports) != 1 or not isinstance(reports[0], dict):
        raise ValueError('Expected one CFTC report')
    report = reports[0]
    if report.get('cftc_contract_market_code') != _SYMBOL or report.get('futonly_or_combined') != 'FutOnly':
        raise ValueError('Unexpected CFTC market or report type')
    day = datetime.fromisoformat(report['report_date_as_yyyy_mm_dd']).date()
    if day > cutoff:
        raise ValueError('CFTC report exceeds requested cutoff')
    common = dict(symbol=_SYMBOL, date=day.isoformat(), unit='contracts', source_url=url)
    rows = []
    for group, (long_key, short_key) in _GROUPS.items():
        long, short = _contracts(report, long_key), _contracts(report, short_key)
        for side, value, source in [('long', long, long_key), ('short', short, short_key),
                                    ('net', long - short, f'{long_key} - {short_key}')]:
            rows.append(dict(common, field=f'{group}_{side}', value=value, source_field=source))
    return rows
