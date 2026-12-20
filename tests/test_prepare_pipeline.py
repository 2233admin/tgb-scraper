import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

import nmd_runtime.prepare as prepare


def test_prepare_force_does_not_repeat_observation(tmp_path, monkeypatch, capsys):
    data = tmp_path / "data"
    raw = data / "parquet" / "board=news" / "2026-12"
    raw.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist([{
        "code": "doc-a", "floor": 1, "board": "news", "source": "rss",
        "title": "Quarterly report", "text": "Quarterly revenue increased this year.",
        "created_at": "2026-12-01 10:20:00",
    }]), raw / "raw.parquet")
    monkeypatch.setattr(prepare, "SRC", data / "parquet")
    monkeypatch.setattr(prepare, "CNINFO", data / "parquet" / "board=cninfo", raising=False)
    monkeypatch.setattr(prepare, "DST", data / "prepared")
    monkeypatch.setattr(prepare, "STATE", data / "prep_state.db")
    monkeypatch.setattr(sys, "argv", ["prepare.py", "--force"])

    prepare.main()
    capsys.readouterr()
    prepare.main()
    output = capsys.readouterr().out

    part, = prepare.DST.rglob("*.parquet")
    with pq.ParquetFile(part) as parquet:
        assert parquet.read().num_rows == 1
    assert "没有新数据" in output
    with closing(sqlite3.connect(prepare.STATE)) as db:
        assert db.execute("SELECT code FROM seen WHERE code GLOB 'news:*'").fetchall() and (
            db.execute("SELECT COUNT(*) FROM seen").fetchone()[0] == 1
        )


def test_split_prints_null_source(tmp_path):
    script = tmp_path / "newsroom" / "split.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(__file__).parents[1] / "newsroom" / "split.py", script)
    raw = tmp_path / "data" / "parquet" / "board=news" / "2026-12"
    raw.mkdir(parents=True)
    pq.write_table(pa.Table.from_pylist([{"board": "news", "source": None}]), raw / "raw.parquet")

    result = subprocess.run(
        [sys.executable, "-B", str(script)], cwd=tmp_path,
        capture_output=True, text=True, encoding="utf-8", timeout=30,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )

    assert result.returncode == 0, (result.stdout, result.stderr)
    assert result.stdout.splitlines()[0] == "总行 1  文件 1"
    assert result.stdout.splitlines()[1].split() == ["news", "-", "1"]
