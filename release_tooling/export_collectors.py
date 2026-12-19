"""Export reviewed local collector sources; never import a collector."""
import argparse
import hashlib
from pathlib import Path
import re

TOOLING = Path(__file__).resolve().parent
ROOT = TOOLING.parent
NOTES = '''# Local collector source review

Activate a clean Python virtual environment and run `python -m pip install -r requirements.txt`.
`python collect.py --help` is offline. After review, `python collect.py fomc 2018-01-31`
or `python collect.py etf 2018-01-19` makes one official HTTPS request and prints JSON.
The Federal Reserve adapter covers eight regular 2018 statements. The Federal
Register adapter covers five SEC ETF listing-rule approvals, not trading debuts.
Both expose `fetch(client, day)`; supply an httpx-compatible client and a
`datetime.date` from `fetch.reviewed_dates` (ISO strings). No configuration
file or authenticated client is required. This snapshot is for local review,
not publication or permission to redistribute retrieved documents.

Rust datasets cn-nbs-release, rss-cnbc-top and cn-tencent-724 are omitted: both
market binaries share a transport that advertises Chrome and forwards registry
headers verbatim. The operational registry and ingestion fixtures are not included.
No issuer filing acquisition, browser adapters or proprietary news wires are included.
'''

RUNNER = '''import argparse
from datetime import date
import json


def main():
    parser = argparse.ArgumentParser(description="Fetch one reviewed official document")
    parser.add_argument("family", choices=("fomc", "etf"))
    parser.add_argument("day", type=date.fromisoformat)
    args = parser.parse_args()
    import httpx
    import history_etf_orders
    import history_fomc_2018
    fetch = {"fomc": history_fomc_2018.fetch, "etf": history_etf_orders.fetch}[args.family]
    if args.day.isoformat() not in fetch.reviewed_dates:
        parser.error("choose one of: " + ", ".join(fetch.reviewed_dates))
    with httpx.Client(timeout=25, trust_env=False) as client:
        print(json.dumps(fetch(client, args.day), ensure_ascii=True))


if __name__ == "__main__":
    main()
'''


def export(destination):
    parent = destination.parent.resolve(strict=True)
    if parent == ROOT or ROOT in parent.parents or destination.name in ('', '.', '..'):
        raise ValueError('choose a new directory outside the repository')
    files = {}
    for line in (TOOLING / 'collectors.sha256').read_text('ascii').splitlines():
        match = re.fullmatch(r'([a-f0-9]{64})  ([a-z][a-z0-9_]*\.py)', line)
        if not match:
            raise ValueError('invalid collector allowlist')
        digest, name = match.groups()
        source = ROOT / 'history' / name[len('history_'):] if name.startswith('history_') else ROOT / name
        if source.resolve(strict=True) != source or not source.is_file() or name in files:
            raise ValueError(f'invalid reviewed source: {name}')
        payload = source.read_bytes()
        if hashlib.sha256(payload).hexdigest() != digest:
            raise ValueError(f'source changed; review before exporting: {name}')
        files[name] = payload
    if not files:
        raise ValueError('empty collector allowlist')
    files['README.md'] = NOTES.encode('utf-8')
    files['collect.py'] = RUNNER.encode('utf-8')
    files['requirements.txt'] = b'httpx\nlxml\n'
    destination.mkdir(mode=0o700)
    for name, payload in files.items():
        with (destination / name).open('xb') as output:
            output.write(payload)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path, help='new directory in an existing private local parent')
    try:
        export(parser.parse_args().destination)
    except (OSError, ValueError) as error:
        parser.exit(1, f'Export failed: {error}\n')
