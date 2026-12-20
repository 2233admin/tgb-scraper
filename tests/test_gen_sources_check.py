"""Exercise inventory generation in isolation and smoke-test the real CLI."""
import subprocess
import sys
from pathlib import Path

import pytest

import newsroom.gen_sources as gen_sources

ROOT = Path(__file__).parent.parent


@pytest.fixture
def inventory(tmp_path, monkeypatch):
    (tmp_path / "docs").mkdir()
    (tmp_path / "catalog").mkdir()
    for name in ("sources.json", "crawlers.json"):
        (tmp_path / name).write_bytes((ROOT / name).read_bytes())
    (tmp_path / "docs" / "SOURCES.md").write_bytes(
        (ROOT / "docs" / "SOURCES.md").read_bytes()
    )
    (tmp_path / "catalog" / "classification.json").write_bytes(
        (ROOT / "catalog" / "classification.json").read_bytes()
    )
    monkeypatch.setattr(gen_sources, "ROOT", tmp_path)
    return tmp_path / "docs" / "SOURCES.md"


def test_default_run_preserves_inventory_bytes(inventory):
    original = inventory.read_bytes()
    assert gen_sources.main([]) == 0
    assert inventory.read_bytes() == original
    assert b"\r" not in inventory.read_bytes()


def test_check_clean_inventory_does_not_write(inventory):
    original = inventory.read_bytes()
    assert gen_sources.main(["--check"]) == 0
    assert inventory.read_bytes() == original


def test_check_detects_drift_without_writing(inventory, capsys):
    tampered = inventory.read_bytes() + b"\nappended junk\n"
    inventory.write_bytes(tampered)
    assert gen_sources.main(["--check"]) == 1
    message = capsys.readouterr().out
    assert "SOURCES.md" in message
    assert "去掉 --check 重跑 python gen_sources.py" in message
    assert inventory.read_bytes() == tampered


def test_real_cli_check_leaves_inventory_untouched():
    inventory = ROOT / "docs" / "SOURCES.md"
    original = inventory.read_bytes()
    result = subprocess.run(
        [sys.executable, "-B", "newsroom/gen_sources.py", "--check"],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert inventory.read_bytes() == original
