"""Export the standalone, optional SEC collector into a new directory."""
import argparse
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def reviewed(name, digest):
    source = (ROOT / name).read_text(encoding='utf-8')
    if sha256(source.encode()).hexdigest() != digest:
        raise ValueError(f'{name} changed; review before updating the export fingerprint')
    return source


CLI = '''

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__, epilog='Set SEC_USER_AGENT to your organization and contact email.')
    parser.add_argument('--workspace', required=True, type=Path)
    parser.add_argument('cik', help='numeric issuer CIK')
    args = parser.parse_args()
    try:
        print(run(args.cik, args.workspace / 'data/ops/sec-filings'))
    except (ImportError, OSError, ValueError, httpx.HTTPError, RuntimeError) as exc:
        parser.exit(1, f'{parser.prog}: {exc}\\n')
'''


def export(destination: Path):
    collector = reviewed('sec/filing.py', '3061700e2e61204481b264621dba4591da73d1e01dc7dd6217e160c69c1545df')
    pdf = reviewed('cninfo/pdf.py', '163820e01723f2f648cace25809b9ef2797397ed0ab4c31955d7ded03072f6ab')
    collector = collector.replace('from sec.archive import ROOT, ACCESSION',
                                  "ACCESSION = re.compile(r'[0-9]{10}-[0-9]{2}-[0-9]{6}')")
    collector = collector.replace('def run(cik):', 'def run(cik, root):').replace('capture(cik, ROOT, get)', 'capture(cik, root, get)')
    collector = collector.replace(" or 'cn-corpus-kit/1.0 (single-filing research reader)'", " or ''\n"
        "    if not agent.isascii() or not agent.isprintable() or not re.search(r'[^\\s@]+@[^\\s@]+\\.[^\\s@]+', agent):\n"
        "        raise ValueError('set SEC_USER_AGENT to your organization and contact email')")
    collector = collector.replace('follow_redirects=False', 'follow_redirects=False, trust_env=False')
    destination.mkdir(parents=True, exist_ok=False)
    (destination / 'sec_filing.py').write_text(collector + CLI, encoding='utf-8')
    (destination / 'cninfo_pdf.py').write_text(pdf, encoding='utf-8')
    (destination / 'requirements.txt').write_text('httpx\nlxml\nPyMuPDF\n# Optional for scanned PDFs: pagesift with its OCR runtime\n', encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    try:
        export(parser.parse_args().destination)
    except (OSError, ValueError) as exc:
        parser.exit(1, f'{parser.prog}: {exc}\n')
