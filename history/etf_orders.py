"""SEC approvals of US venue ETF listing rules. Register publication is not a trading debut."""
from hashlib import sha256
import re

from finance.topics import VERSION

HOST = 'www.federalregister.gov'
# Announced in the US Federal Register. Only titles establishing approval, venue and product.
ORDERS = {
    '2018-01-19': ('2018-00849','NYSE Arca','JPMorgan Long/Short ETF'),
    '2018-04-19': ('2018-08153','The Nasdaq Stock Market LLC','Horizons Russell 2000 Covered Call ETF'),
    '2018-08-14': ('2018-17392','Cboe BZX Exchange','Cboe Vest S&P 500® Buffer Protect Strategy ETF'),
    '2018-10-10': ('2018-21901','NYSE Arca','Amplify BlackSwan Growth & Treasury Core ETF'),
    '2018-12-11': ('2018-26735','Cboe BZX Exchange','FormulaFolios Sector Rotation ETF'),
}
URLS = {day: f'https://{HOST}/api/v1/documents/{entry[0]}.json' for day, entry in ORDERS.items()}


def fetch(client, day):
    date = day.isoformat()
    number, venue, fund = ORDERS[date]
    response = client.get(URLS[date], follow_redirects=False)
    response.raise_for_status()
    doc = response.json()
    title, url = doc['title'], doc['html_url']
    if not (doc['type'] == 'Notice' and doc['document_number'] == number and doc['publication_date'] == date
            and [a['slug'] for a in doc['agencies']] == ['securities-and-exchange-commission']
            and re.fullmatch(rf'https://www\.federalregister\.gov/documents/{day:%Y/%m/%d}/{number}/[a-z0-9-]+', url)
            and title.startswith('Self-Regulatory Organizations; '+venue)
            and '; Order Granting Approval of' in title and 'to list and trade' in title.lower()
            and fund in title):
        raise ValueError('not the reviewed US ETF listing-rule approval notice')
    evidence = {'海外ETF': f'{venue}: {fund}'}
    return [dict(date=date, key='federalregister:'+number, publisher='U.S. Securities and Exchange Commission',
                 title=title, url=url, material='regulatory_notice_reference', native_section='Notice', venue=venue,
                 fund=fund, event_kind='listing_rule_approval', event_brief=f'美国《联邦公报》刊登涉及{fund}的上市交易规则批准令，交易场所为{venue}。',
                 published_at=date, published_at_precision='day', timestamp_provenance='Federal Register publication_date',
                 topic_evidence=evidence, taxonomy=VERSION, body_complete=False, use_status='reference_only',
                 response_sha256=sha256(response.content).hexdigest(), index_url=URLS[date])]


fetch.reviewed_dates = tuple(ORDERS)
