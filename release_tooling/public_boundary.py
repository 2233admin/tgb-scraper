"""Maintenance-only release policy. Match identifiers, never credential values."""

import re

PRIVATE = re.compile(
    rb"ai-tool\.indevs\.in|mcp\.jin10\.com|jin10[-_ ]mcp|relay[-_ ]news|"
    rb"(?:tiingo|tushare)(?:[-_ ]news)?[-_ ](?:relay|replay)|coinglass[-_ ](?:relay|replay)[-_ ](?:key|token)|"
    rb"cn-corpus-kit/|operator[-_](?:keys|setup|sample)",
    re.I,
)


def check_member(name, data=b""):
    if PRIVATE.search(name.encode("utf-8", "surrogatepass")):
        raise ValueError("private identifier in public member path")
    # Offline compatibility: this exact relative filename is an archive, not a provider.
    if PRIVATE.search(
        data.replace(b"'data/ops/jin10-mcp/state.sqlite3'", b"''").replace(
            b'"data/ops/jin10-mcp/state.sqlite3"', b'""'
        )
    ):
        raise ValueError(f"private identifier in public member bytes: {name}")


def checked_tree(root):
    for path in root.rglob("*"):
        name = path.relative_to(root).as_posix()
        check_member(name)
        if path.is_symlink():
            raise ValueError("unexpected symbolic link in public source")
        if path.is_file():
            data = path.read_bytes()
            check_member(name, data)
            yield name, data
