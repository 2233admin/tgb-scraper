import json
from datetime import date

import pytest

from sec_filing import capture

ACC = '0001108524-26-000258'
BASE = 'https://www.sec.gov/Archives/edgar/data/1108524/000110852426000258/'
INDEX = BASE + ACC + '-index.htm'
SUB = 'https://data.sec.gov/submissions/CIK0001108524.json'

def responses():
    recent = dict(form=['8-K/A','8-K'], filingDate=['2026-12-03','2026-12-02'],
                  accessionNumber=['0001108524-26-000259', ACC], primaryDocument=['amend.htm','main.htm'])
    def row(kind, name, href):
        return f'<tr><td>1</td><td>description</td><td><a href="{href}">{name}</a></td><td>{kind}</td><td>100</td></tr>'
    table = ''.join([row('8-K','main.htm','/ix?doc=' + BASE.split('.gov')[1] + 'main.htm'),
                     row('EX-99.1','release.htm',BASE+'release.htm'), row('EX-101.SCH','a.xsd',BASE+'a.xsd')])
    return {SUB:json.dumps(dict(cik='1108524',name='Company',filings=dict(recent=recent))).encode(),
            INDEX:f'<title>EDGAR Filing Documents for {ACC}</title><table class="tableFile" summary="Document Format Files">{table}</table>'.encode(),
            BASE+'main.htm': b'<html><body>Item 2.02. Current report. SIGNATURES</body></html>',
            BASE+'release.htm': b'<DOCUMENT>\n<TYPE>EX-99.1\n<SEQUENCE>2\n<FILENAME>release.htm\n<TEXT>\n<html><body><ix:header>SECRET HIDDEN TAG</ix:header><p>Quarterly revenue rose.</p></body></html>\n</TEXT>\n</DOCUMENT>'}


def test_same_filing_primary_and_exhibit(tmp_path):
    src = responses()
    dest = capture('1108524', tmp_path, src.__getitem__, today=date(2026,12,9))
    manifest = json.loads((dest/'manifest.json').read_bytes())
    assert manifest['accession'] == ACC
    main, ex, xbrl = manifest['documents']
    assert 'SIGNATURES' in (dest/main['text_file']).read_text()
    assert (dest/ex['text_file']).read_text().strip() == 'Quarterly revenue rose.'
    assert ex['url'] == BASE+'release.htm' and xbrl['status'] == 'listed_only'


def test_bad_index_or_missing_exhibit_never_publishes(tmp_path):
    for bad in ['offsite', 'missing', 'old']:
        src = responses()
        if bad == 'offsite': src[INDEX] = src[INDEX].replace((BASE+'release.htm').encode(),b'https://other.invalid/release.htm')
        if bad == 'missing': del src[BASE+'release.htm']
        with pytest.raises((ValueError, KeyError)):
            capture('1108524',tmp_path,src.__getitem__,today=date(2026,12,9) if bad!='old' else date(2027,2,1))
        assert not (tmp_path/ACC).exists()
