import runpy
import subprocess
import sys
from pathlib import Path

import pytest


SCRIPT = (Path(__file__).resolve().parents[1] / "social" / "dy_search.py")


def test_search_budget_stops_before_publishing_an_incomplete_batch(tmp_path, monkeypatch):
    script = tmp_path / "social" / SCRIPT.name
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_bytes(SCRIPT.read_bytes())
    (tmp_path / "scripts").mkdir(parents=True, exist_ok=True)
    (tmp_path / "scripts" / "dy_search_kaze.cjs").write_bytes(
        (Path(__file__).resolve().parents[1] / "scripts" / "dy_search_kaze.cjs").read_bytes()
    )

    def search(args, *, stdout, stderr, timeout):
        raise subprocess.TimeoutExpired(args, timeout)

    monkeypatch.setattr(sys, "argv", [str(script), "good", "slow", "never"])
    monkeypatch.setattr(subprocess, "run", search)
    with pytest.raises(SystemExit, match="batch timeout"):
        runpy.run_path(str(script), run_name="__main__")
    assert not list(tmp_path.rglob("*.parquet"))
