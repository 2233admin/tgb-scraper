"""Select one public mainland-market brief from the current Wallstreetcn wire page."""
from datetime import datetime, timezone, timedelta
import json
import re

FLASH_LIST = 'https://api-one-wscn.awtmt.com/apiv1/content/lives?channel=a-stock-channel&limit=20'
# The A-share channel also carries overseas markets. Require an explicit mainland market reference.
MAINLAND = re.compile(r'A股|内盘期货|沪深|沪指|深成指|北交所|上交所|深交所|上期所|郑商所|大商所|中金所|广期所|中国央行|中国人民银行|科创板|创业板指')


def parse_flash(data):
    doc = json.loads(data)
    page = doc.get('data') if isinstance(doc, dict) and doc.get('code') == 20000 else None
    if not isinstance(page, dict) or not isinstance(page.get('items'), list):
        raise ValueError('expected a current Wallstreetcn wire page')
    for row in page['items'][:20]:
        if not isinstance(row, dict) or row.get('is_priced') is not False or row.get('content_more') != '':
            continue
        channels, stamp = row.get('channels'), row.get('display_time')
        if not isinstance(channels, list) or 'a-stock-channel' not in channels or type(stamp) is not int or not 0 < stamp < 4102444800:
            continue
        text, title = row.get('content_text'), row.get('title')
        if not isinstance(text, str) or not text.strip() or not isinstance(title, str) or not MAINLAND.search(title+' '+text):
            continue
        url = row.get('uri')
        if type(row.get('id')) is not int or row['id'] <= 0 or url != f"https://wallstreetcn.com/livenews/{row['id']}":
            continue
        return dict(source_id='cn-wallstreetcn-live', publisher='华尔街见闻', title=title.strip(),
                    text=text.strip(), published_at=datetime.fromtimestamp(stamp, timezone(timedelta(hours=8))).isoformat(),
                    url=url, item_id=str(row['id']))
    raise ValueError('no eligible mainland-market flash on current page')
