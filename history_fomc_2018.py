"""Reference facts from the regular statements linked by /monetarypolicy/fomchistorical2018.htm.
Board disclaimer.htm: Board material is public domain unless otherwise indicated; cite the Board.
"""
from datetime import datetime, timezone
from hashlib import sha256
from fractions import Fraction
import re

from lxml import html

DATES = ('2018-01-31', '2018-03-21', '2018-05-02', '2018-06-13',
         '2018-08-01', '2018-09-26', '2018-11-08', '2018-12-19')
URLS = {d: 'https://www.federalreserve.gov/newsevents/pressreleases/monetary'
        + d.replace('-', '') + 'a.htm' for d in DATES}
RATE = r'([0-9]+(?:-(?:1/4|1/2|3/4))?)'
DECISION = re.compile(r'\bthe Committee decided to (maintain|raise) the target range for the '
                      rf'federal funds rate (at|to) {RATE} to {RATE} percent\.')


def allowed_url(url):
    return str(url) in URLS.values()


def _field(root, xpath):
    nodes = root.xpath('//*[@id="content"]' + xpath)
    if len(nodes) != 1:
        raise ValueError('missing or ambiguous statement field: ' + xpath)
    return nodes[0].text_content().strip()


def fetch(client, day):
    date = day.isoformat()
    if date not in URLS:
        raise ValueError('outside reviewed FOMC statement calendar')
    url = URLS[date]
    response = client.get(url, follow_redirects=False)
    response.raise_for_status()
    if str(response.url) != url or response.headers.get('content-type', '').split(';')[0] != 'text/html':
        raise ValueError('unexpected FOMC response')
    root = html.fromstring(response.text)
    section = _field(root, '//h2')
    title = _field(root, '//h3[@class="title"]')
    if section != 'Press Release' or title != 'Federal Reserve issues FOMC statement':
        raise ValueError('not a regular FOMC statement')
    original_date = _field(root, '//p[@class="article__time"]')
    if datetime.strptime(original_date, '%B %d, %Y').date() != day:
        raise ValueError('statement date mismatch')
    release = _field(root, '//p[@class="releaseTime"]')
    clock = re.fullmatch(r'For release at 2:00 p\.m\. (EST|EDT)', release)
    if not clock:
        raise ValueError('unknown announcement time')
    paragraphs = root.xpath('//*[@id="content"]//*[@id="article"]/div/p')
    body = '\n'.join(' '.join(p.text_content().split()) for p in paragraphs).replace('‑', '-')
    matches = DECISION.findall(body)
    if len(matches) != 1 or body.count('Committee decided to') != 1:
        raise ValueError('missing or ambiguous policy decision')
    action, prep, low, high = matches[0]
    low, high = (float(sum(map(Fraction, value.split('-')))) for value in (low, high))
    if low >= high or (action == 'maintain') != (prep == 'at'):
        raise ValueError('invalid policy range')
    verb = '维持在' if action == 'maintain' else '上调至'
    brief = f'美联储将联邦基金利率目标区间{verb}{low:g}%至{high:g}%。'
    from finance_topics import VERSION, classify
    evidence = classify(brief)
    offset = '-05:00' if clock[1] == 'EST' else '-04:00'
    return [dict(date=date, key='fomc:'+date, title=title, url=url, material='reference',
                 source='Board of Governors of the Federal Reserve System', native_section=section,
                 publisher='Board of Governors of the Federal Reserve System',
                 use_status='reference_only', response_sha256=sha256(response.content).hexdigest(),
                 published_at=date+'T14:00:00'+offset, published_at_precision='minute',
                 timestamp_provenance='official FOMC release time',
                 original_date=original_date, decision_time=date+'T14:00:00'+offset,
                 fetched_at=datetime.now(timezone.utc).isoformat(), decision=action,
                 target_low_pct=low, target_high_pct=high, event_brief=brief, training_eligible=False,
                 categories=list(evidence), topic_evidence=evidence, taxonomy=VERSION)]


fetch.reviewed_dates = DATES
