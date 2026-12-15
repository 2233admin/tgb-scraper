"""Single-quarter, as-filed US-GAAP cash flows from EDGAR's JSON APIs."""
import json
import re
from collections import defaultdict
from datetime import date, timedelta


_TAGS = {'ocf': 'NetCashProvidedByUsedInOperatingActivities',
         'capex': 'PaymentsToAcquirePropertyPlantAndEquipment'}
_DAY = timedelta(days=1)


def _date(text):
    try:
        day = date.fromisoformat(text)
        return day if day.isoformat() == text else None
    except (ValueError, TypeError):
        return None


def _filings(recent, cik):
    columns = [recent[k] for k in ('reportDate', 'form', 'accessionNumber', 'primaryDocument')]
    if not all(isinstance(c, list) and len(c) == len(columns[0]) for c in columns):
        raise ValueError('invalid SEC submissions columns')
    periods = defaultdict(list)
    for end, form, acc, doc in zip(*columns):
        if form in ('10-Q', '10-K', '10-Q/A', '10-K/A') and _date(end):
            periods[end].append((form, acc, doc))
    refs = {}
    for end, rows in periods.items():
        if len(rows) != 1:
            continue
        form, acc, doc = rows[0]
        if (form.endswith('/A') or not re.fullmatch(r'[0-9]{10}-[0-9]{2}-[0-9]{6}', acc)
                or not re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_.-]*\.html?', doc, re.I)):
            continue
        url = f'https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace("-", "")}/{doc}'
        refs[acc] = end, form, url
    return periods, refs


def _metric(rows, metric, tag, refs, previous):
    if not isinstance(rows, list):
        raise ValueError('invalid SEC USD facts')
    values = defaultdict(set)
    current = {}
    for f in rows:
        if not isinstance(f, dict) or type(f.get('val')) is not int:
            continue
        start, end = _date(f.get('start')), _date(f.get('end'))
        if not start or not end or f.get('form') not in ('10-K', '10-Q', '10-K/A', '10-Q/A'):
            continue
        key = start, end
        values[key].add(f['val'])  # Later comparative disclosures can expose a restatement.
        acc = f.get('accn')
        if acc not in refs or refs[acc][:2] != (f['end'], f['form']):
            continue
        q = {'Q1': 1, 'Q2': 2, 'Q3': 3, 'FY': 4}.get(f.get('fp'))
        if not q or (q == 4) != (f['form'] == '10-K') or type(f.get('fy')) is not int:
            continue
        evidence = dict(metric=metric, tag=tag, start=f['start'], end=f['end'], value=f['val'],
                        url=refs[acc][2], accession=acc)
        current[key] = q, f['fy'], evidence

    candidates = defaultdict(list)
    for (start, end), (q, fy, evidence) in current.items():
        prev = previous[end]
        days = (end - start).days + 1
        if 84 <= days <= 98 and (prev is None or start == prev + _DAY):
            candidates[start, end].append((evidence['value'], [evidence], len(values[start, end]) == 1))
        if q == 1 or not prev or not 84 <= (end - prev).days <= 98:
            continue
        prior = current.get((start, prev))
        if prior and prior[:2] == (q - 1, fy) and abs(days - 91 * q) <= 10:
            old = prior[2]
            candidates[prev + _DAY, end].append((evidence['value'] - old['value'], [evidence, old],
                len(values[start, end]) == len(values[start, prev]) == 1))
    result = {}
    for key, choices in candidates.items():
        if all(ok for _, _, ok in choices) and len({v for v, _, _ in choices}) == 1:
            value, evidence, _ = min(choices, key=lambda c: len(c[1]))
            if metric != 'capex' or value > 0:
                result[key] = value, evidence
    return result


def collect(cik: str, get):
    """Return complete, unambiguous (start ISO, end ISO) quarters; HTTP belongs to get."""
    if not isinstance(cik, str) or not re.fullmatch('[0-9]{10}', cik):
        raise ValueError('CIK must be ten ASCII digits')
    root = 'https://data.sec.gov'
    sub = json.loads(get(f'{root}/submissions/CIK{cik}.json'))
    if str(sub['cik']).zfill(10) != cik:
        raise ValueError('SEC submissions CIK mismatch')
    recent = sub['filings']['recent']
    periods, refs = _filings(recent, cik)
    ends = sorted(map(date.fromisoformat, periods))
    previous = dict(zip(ends, [None] + ends))
    metrics = {}
    for metric, tag in _TAGS.items():
        concept = json.loads(get(f'{root}/api/xbrl/companyconcept/CIK{cik}/us-gaap/{tag}.json'))
        if (str(concept['cik']).zfill(10), concept['taxonomy'], concept['tag']) != (cik, 'us-gaap', tag):
            raise ValueError('SEC concept identity mismatch')
        metrics[metric] = _metric(concept['units'].get('USD', []), metric, tag, refs, previous)
    result = {}
    for period in sorted(metrics['ocf'].keys() & metrics['capex'].keys()):
        start, end = map(date.isoformat, period)
        ocf, sources = metrics['ocf'][period]
        capex, purchases = metrics['capex'][period]
        result[start, end] = dict(start=start, end=end, ocf=ocf, capex=capex,
                                  evidence=sources + purchases, filing_url=sources[0]['url'])
    return result
