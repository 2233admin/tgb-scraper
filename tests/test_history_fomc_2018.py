from datetime import date

import httpx
import pytest

from history_fomc_2018 import allowed_url, fetch

DAY = date(2018, 12, 19)
URL = 'https://www.federalreserve.gov/newsevents/pressreleases/monetary20181219a.htm'
DOC = '''<div id="content"><h2>Press Release</h2><h3 class="title">Federal Reserve issues FOMC statement</h3>
<p class="article__time">December 19, 2018</p><p class="releaseTime">For release at 2:00 p.m. EST</p>
<div id="article"><div><p>In view of realized and expected labor market conditions and inflation, the Committee decided to raise the target range for the federal funds rate to 2-1/4 to 2‑1/2 percent.</p></div></div></div>'''


def run(doc):
    def serve(req):
        assert req.method == 'GET' and str(req.url) == URL
        return httpx.Response(200, text=doc, headers={'Content-Type':'text/html; charset=utf-8'})
    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        return fetch(client, DAY)


@pytest.mark.parametrize('action,prep,verb', [('raise','to','上调至'), ('maintain','at','维持在')])
def test_reference(action, prep, verb):
    brief = f'美联储将联邦基金利率目标区间{verb}2.25%至2.5%。'
    evidence = {'央行':'美联储'}
    row, = run(DOC.replace('to raise', 'to '+action).replace('rate to', 'rate '+prep))
    assert (row['decision'], row['target_low_pct'], row['target_high_pct']) == (action, 2.25, 2.5)
    assert row['event_brief'] == brief and row['decision_time'] == '2018-12-19T14:00:00-05:00'
    assert row['fetched_at'] != row['decision_time'] and row['url'] == URL
    assert not row['training_eligible'] and row['material'] == 'reference'
    assert (row['categories'], row['topic_evidence']) == (list(evidence), evidence)


@pytest.mark.parametrize('before,after', [('December 19','December 18'), ('Press Release','Minutes'),
    ('FOMC statement','implementation note'), ('id="article"','id="sidebar"'), ('raise','consider raising'),
    ('2‑1/2','2'), ('2:00 p.m. EST','noon')])
def test_rejects_wrong_document(before, after):
    with pytest.raises(ValueError):
        run(DOC.replace(before, after))


def test_calendar_and_guard():
    assert fetch.reviewed_dates == tuple('2018-'+d for d in '01-31 03-21 05-02 06-13 08-01 09-26 11-08 12-19'.split())
    with pytest.raises(ValueError):
        fetch(None, date(2018,12,18))
    assert allowed_url(httpx.URL(URL))
    for other in (URL+'?x', URL+'#x', URL.replace('19a','19b'), URL.replace('19a','18a'), URL.replace('www.', '')):
        assert not allowed_url(other)
