"""Offline integration checks for the public collector inventory."""

import json
import re

import pytest

from release_tooling.collector_inventory import ROOT, build_inventory, main


def test_checkout_registry_ids_match_published_catalog():
    rows = build_inventory()["entries"]
    expected = re.findall(
        r"^\| `([^`]+)` \|", (ROOT / "docs" / "SOURCES.md").read_text(encoding="utf-8"), re.M
    )
    # The maintenance catalog includes this live adapter; the public catalog must not.
    expected.remove("jin10-flash")
    assert not {
        "jin10-flash",
        "jin10_mcp",
        "jin10_mcp_poll",
        "jin10_mcp_history",
        "relay_news",
    } & {r["id"] for r in rows}
    assert sorted(expected) == sorted(
        r["id"] for r in rows if r["group"] in {"news", "hot"}
    )
    assert all(
        r["status"] == "not-cleared" for r in rows if r["adapter_kind"] == "x_search"
    )
    assert {"rust", "history", "python", "scheduler", "standalone"} <= {
        r["group"] for r in rows
    }
    assert {
        "openalice_feeds",
        "sec_filing",
        "backfill_cninfo",
        "start_history_job",
    } <= {r["id"] for r in rows}
    assert not re.search(r"https?://|\bargv\b", json.dumps(rows))


def test_check_detects_drift_without_rewriting(tmp_path):
    output = tmp_path / "catalog.json"
    args = ["--output", str(output)]
    main(args)
    main([*args, "--check"])
    output.write_bytes(b"stale")
    with pytest.raises(SystemExit) as failure:
        main([*args, "--check"])
    assert failure.value.code == 1
    assert output.read_bytes() == b"stale"
