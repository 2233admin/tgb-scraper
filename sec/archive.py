"""Default archive of the checkout-based SEC collector."""
from pathlib import Path
from nmd_runtime.sec_archive import ACCESSION, manifest as read_manifest

ROOT = Path(__file__).resolve().parent.parent / 'data/ops/sec-filings'


def manifest(accession, root=ROOT):
    return read_manifest(accession, root)
