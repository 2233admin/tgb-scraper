"""Delegate one Stdio JSON v1 invocation to a pinned OpenAlice script, unmodified."""

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

from . import credentials

ROOT = Path(__file__).resolve().parent / ".tools/openalice-01919e97"
FMP_KEY = credentials.ENV["fmp"][0]
BLOBS = {
    "deribit": "80471e085f377ad7ac8e04861a93625deb237af0",
    "eastmoney": "97d1bf77e7be09c5587738739465cf623eaa1b73",
    "fmp": "5e3f54c6736ca7a0537cded0333fb94c0f7eb168",
    "twse": "790b2fcc2a861d6db8f949ddddaf429278108429",
    "yfinance": "b7baccc285ff9348b3d0648cd4f253543843a53f",
}


def entry(name, *, root=ROOT):
    if name not in BLOBS:
        raise ValueError("unknown OpenAlice feed")
    path = root / "default/datafeeds" / (name + ".ts")
    if not path.is_file():
        raise ValueError(
            "OpenAlice feed not installed; see README for the pinned revision and workspace layout"
        )
    raw = path.read_bytes()
    if hashlib.sha1(b"blob %d\0" % len(raw) + raw).hexdigest() != BLOBS[name]:
        raise ValueError("installed feed differs from pinned OpenAlice version")
    return path


def bridge_needs(name, *, root):
    needs = []
    try:
        entry(name, root=root)
    except (OSError, ValueError) as exc:
        needs.append(str(exc))
    if not shutil.which("node"):
        needs.append("Node 22.19+")
    return needs


def run(name, *, root=ROOT):
    """Inherit CLI stdin/stdout; the upstream script owns methods, responses and errors."""
    path = entry(name, root=root)
    node = shutil.which("node")
    if not node:
        raise ValueError("Node 22.19+ required for OpenAlice feeds")
    # Only the selected feed receives its credential. Do not inherit preloads or other provider tokens.
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "TMP", "TEMP", "LANG", "TZ"}
    }
    if name == "fmp" and (key := credentials.resolve("fmp")):
        env[FMP_KEY] = key
    return subprocess.run(
        [node, str(path)], env=env, timeout=120, check=False
    ).returncode
