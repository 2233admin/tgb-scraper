"""Checkout location of the optional, separately installed OpenAlice scripts."""
from pathlib import Path
from nmd_runtime import openalice_feeds as feeds

BLOBS = feeds.BLOBS
ROOT = Path(__file__).resolve().parent.parent / '.tools/openalice-01919e97'


def entry(name, *, root=ROOT):
    return feeds.entry(name, root=root)


def run(name):
    return feeds.run(name, root=ROOT)
