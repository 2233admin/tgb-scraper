"""Fetch 2018 market text into separate reference caches; inspect or read locally without a network client."""
import argparse
from collections import Counter
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

from nmd_runtime.news_archive import NAMES, inspect as inspect_archive

ROOT = Path(__file__).resolve().parent.parent/'data/ops'
PERIOD = tuple(map(date.fromisoformat, ('2018-01-01','2018-12-31','2018-12-31')))


def directory(name):
    if name not in NAMES:
        raise ValueError('unknown market source')
    return ROOT / ('body-cache-2018-'+name)


def collect(name, max_units=None, retry_gaps=False):
    from history.job import run, report
    from history.sources import client_for_job
    from newsroom.decision import _json_line, _publish, _sha

    base = directory(name)
    with client_for_job() as client:
        if name == 'safe-qa':
            import history.safe_qa as source
            frozen = base/'catalog.json'
            if not frozen.exists():
                entries = source.discover(client)
                _publish(frozen,_json_line(dict(entries=entries,sha256=_sha(_json_line(entries)))))
            packet = json.loads(frozen.read_bytes()); entries = packet['entries']
            if packet['sha256'] != _sha(_json_line(entries)):
                raise ValueError('changed SAFE catalog')
            def fetch(client, day):
                return [source.fetch_article(client, day, entry) for entry in entries[str(day)]]
            fetch.reviewed_dates = tuple(entries)
        else:
            from history.voa_markets import fetch
        run(base/'job.sqlite3', PERIOD, {name:fetch}, client, max_units=max_units, retry_gaps=retry_gaps)
    return report(base/'job.sqlite3')


def inspect(name, key=None):
    return inspect_archive(name, key, ops=ROOT)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['run','status','read']); parser.add_argument('source',choices=NAMES)
    parser.add_argument('key',nargs='?'); parser.add_argument('--max-units',type=int)
    parser.add_argument('--retry-gaps',action='store_true',help='retry unresolved units after correcting the cause')
    parser.add_argument('--verify-only',action='store_true',help='read and verify full text but print only metadata')
    a = parser.parse_args()
    if (a.action=='read') != bool(a.key): parser.error('only read takes a required article key')
    if a.action == 'run':
        result = collect(a.source, a.max_units, a.retry_gaps)
    else:
        result = inspect(a.source, a.key)
        if a.verify_only and 'text' in result:
            text = result.pop('text'); result.update(characters=len(text),paragraphs=len(text.split('\n\n')))
    print(json.dumps(result,ensure_ascii=False))
    if a.action=='run' and result['lanes'][a.source]['states'].get('error'): raise SystemExit(1)
