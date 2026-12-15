"""Collect one public RSS feed: python public_rss.py rss-fed-press

Export with public_rss_sources.json beside this module. Feed descriptions are
snippets, not article text; public access implies no redistribution rights.
"""
import argparse
import json
from contextlib import closing
from http.client import HTTPException, HTTPSConnection
from itertools import islice
from pathlib import Path
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

MAX_BYTES = 1024 * 1024
REGISTRY = Path(__file__).with_name('public_rss_sources.json')


class _NoDTD(ET.TreeBuilder):
    def doctype(self, name, pubid, system):
        raise ValueError('DTD is not supported')


def parse_rss(data: bytes) -> list[dict]:
    """Read at most 20 items from a plain RSS channel, ignoring article bodies."""
    if len(data) > MAX_BYTES:
        raise ValueError('feed exceeds 1 MiB')
    root = ET.fromstring(data, parser=ET.XMLParser(target=_NoDTD()))
    channel = root.find('channel')
    if root.tag != 'rss' or channel is None:
        raise ValueError('expected an RSS channel')
    return [
        {'title': item.findtext('title', '').strip()[:300],
         'link': item.findtext('link', '').strip()[:2048],
         'published': item.findtext('pubDate', '').strip()[:100],
         'snippet': item.findtext('description', '').strip()[:280]}
        for item in islice(channel.iterfind('item'), 20)
    ]


def collect(source_id: str) -> dict:
    """Fetch a registered source once; never follow redirects or item links."""
    sources = json.loads(REGISTRY.read_text(encoding='utf-8'))
    if source_id not in sources:
        raise ValueError('unknown source ID; choose ' + ', '.join(sources))
    url = urlsplit(sources[source_id])
    if url.scheme != 'https' or not url.hostname or url.netloc != url.hostname or url.query or url.fragment:
        raise ValueError('invalid public feed URL')
    with closing(HTTPSConnection(url.hostname, timeout=10)) as conn:
        conn.request('GET', url.path, headers={'Accept': 'application/rss+xml, application/xml'})
        with conn.getresponse() as response:
            if response.status != 200:
                raise ValueError(f'feed returned HTTP {response.status}')
            items = parse_rss(response.read(MAX_BYTES + 1))
    return {'source_id': source_id, 'feed_url': sources[source_id], 'items': items,
            'rights': 'Public access does not imply redistribution rights.'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_id')
    args = parser.parse_args()
    try:
        print(json.dumps(collect(args.source_id)))
    except (OSError, HTTPException, ET.ParseError, ValueError) as exc:
        parser.exit(1, f'{parser.prog}: {exc}\n')


if __name__ == '__main__':
    main()
