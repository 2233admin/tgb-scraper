"""Local EDGAR archive identity, shared by the writer and offline manifest reader."""
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent / 'data/ops/sec-filings'
ACCESSION = re.compile(r'[0-9]{10}-[0-9]{2}-[0-9]{6}')


def manifest(accession, root=ROOT):
    if not ACCESSION.fullmatch(accession):
        raise ValueError('invalid SEC accession')
    result = json.loads((root / accession / 'manifest.json').read_bytes())
    if result['accession'] != accession:
        raise ValueError('stored accession differs from requested accession')
    return result
