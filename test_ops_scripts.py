"""Operational CLI regressions; all data, cookies, and process fixtures are temporary.

Publication must preserve prior files on failure; checkpoints follow publication.
External browser/OpenCLI/pagesift calls are replaced at their transport boundaries.
"""
import io
import json
import os
import runpy
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import browser_fetch
import cookie_pump
import opencli_run

ROOT = Path(__file__).parent


def copy_script(tmp_path, name):
    script = tmp_path / name
    shutil.copyfile(ROOT / name, script)
    return script


def cli(script, *args):
    return subprocess.run(
        [sys.executable, "-B", str(script), *args], cwd=script.parent,
        capture_output=True, text=True, encoding="utf-8", timeout=30,
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


def write_rows(tmp_path, name, rows):
    target = tmp_path / "data" / "parquet" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows), target)
    return target


@pytest.mark.parametrize("bad_field,bad_value", [
    ("code", ""), ("floor", "one"), ("author", ""), ("created_at", ""),
])
def test_verify_checks_earlier_files(tmp_path, bad_field, bad_value):
    script = copy_script(tmp_path, "verify.py")
    valid = dict(code="post", floor=1, author="author", created_at="2026-12-01",
                 text="body", n_img=0, source="html")
    write_rows(tmp_path, "a.parquet", [{**valid, bad_field: bad_value}])
    write_rows(tmp_path, "z.parquet", [valid])
    result = cli(script, "--check")
    assert result.returncode != 0, result.stdout
    assert "check ok" not in result.stdout


def test_run4_reports_failed_workers(tmp_path):
    script = copy_script(tmp_path, "run4.py")
    (tmp_path / "worker.py").write_text("raise SystemExit(7)\n", encoding="utf-8")
    result = cli(script, "2")
    assert result.returncode != 0, result.stdout
    assert "全部结束" not in result.stdout


def test_status_surfaces_corrupt_health(tmp_path):
    script = copy_script(tmp_path, "status.py")
    data = tmp_path / "data"
    data.mkdir()
    with sqlite3.connect(data / "state.db") as db:
        db.executescript("CREATE TABLE cursor(board TEXT, next_page INTEGER);"
                         "CREATE TABLE seen(code TEXT); CREATE TABLE dead(code TEXT);")
    (data / "health.json").write_text("{broken", encoding="utf-8")
    result = cli(script)
    assert result.returncode != 0, result.stdout
    assert not (data / "status.json").exists()


def test_pdf_checkpoint_follows_successful_publication(tmp_path, monkeypatch):
    script = copy_script(tmp_path, "pdf_text.py")
    write_rows(tmp_path, "input.parquet", [dict(
        code="pdf-one", board="cn-sse-announcements", title="Report",
        url="https://example.test/report.pdf",
    )])
    monkeypatch.setattr(sys, "argv", [str(script)])
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 0, b"extracted report " * 30, b""))
    original_write = pq.write_table

    def fail_write(table, path, **kwargs):
        Path(path).write_bytes(b"interrupted parquet")
        raise OSError("disk full")

    monkeypatch.setattr(pq, "write_table", fail_write)
    with pytest.raises(OSError, match="disk full"):
        runpy.run_path(str(script), run_name="__main__")
    state = tmp_path / "data" / "pdf_state.db"
    with sqlite3.connect(state) as db:
        assert db.execute("SELECT code FROM done").fetchall() == []
    assert list((tmp_path / "data" / "parquet").rglob("*.parquet")) == [
        tmp_path / "data" / "parquet" / "input.parquet"]

    monkeypatch.setattr(pq, "write_table", original_write)
    runpy.run_path(str(script), run_name="__main__")
    with sqlite3.connect(state) as db:
        assert db.execute("SELECT code FROM done").fetchall() == [("pdf-one",)]
    parts = list((tmp_path / "data" / "parquet").rglob("*pdf.parquet"))
    assert len(parts) == 1
    assert pq.ParquetFile(parts[0]).read().to_pydict()["text"] == [
        "extracted report " * 30]


@pytest.mark.parametrize("retry_code", [9, 0])
def test_opencli_streams_match_returned_attempt(monkeypatch, retry_code):
    stdout, stderr = io.BytesIO(), io.BytesIO()
    attempts = iter([(7, b"first output", b"daemon root cause"),
                     (retry_code, b"retry output", b"retry diagnostic")])

    def invoke(command, **kwargs):
        code, out, err = next(attempts)
        if kwargs.get("capture_output"):
            return subprocess.CompletedProcess(command, code, out, err)
        kwargs["stdout"].write(out)
        kwargs["stderr"].write(err)
        return subprocess.CompletedProcess(command, code)

    monkeypatch.setattr(opencli_run.subprocess, "run", invoke)
    monkeypatch.setattr(opencli_run, "is_bridge_failure", lambda output: True)
    monkeypatch.setattr(opencli_run, "ensure_cdp", lambda: "http://127.0.0.1:1")
    result = opencli_run.run(["test"], stdout=stdout, stderr=stderr)
    assert result.returncode == (7 if retry_code else 0)
    assert stdout.getvalue() == (b"first output" if retry_code else b"retry output")
    assert stderr.getvalue() == (b"daemon root cause" if retry_code else b"retry diagnostic")


def test_browser_rejects_navigation_error(monkeypatch):
    tab = browser_fetch.Tab.__new__(browser_fetch.Tab)
    calls = []

    def call(method, params=None):
        calls.append(method)
        if method == "Page.navigate":
            return {"errorText": "net::ERR_NAME_NOT_RESOLVED"}
        return {"result": {"value": "old page"}}

    monkeypatch.setattr(tab, "call", call)
    with pytest.raises(RuntimeError, match="ERR_NAME_NOT_RESOLVED"):
        tab.html("https://missing.test", wait=0)
    assert "Runtime.evaluate" not in calls


@pytest.mark.parametrize("fail_serialization", [True, False])
def test_cookie_publication_preserves_existing_store(tmp_path, monkeypatch, fail_serialization):
    cookies = [{"domain": ".tgb.cn", "name": "session", "value": "new"}]
    target = tmp_path / "cookies.json"
    old = '[{"name":"session","value":"old"}]'
    target.write_text(old, encoding="utf-8")

    class Socket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def send(self, message):
            pass

        def recv(self):
            return json.dumps({"id": 1, "result": {"cookies": cookies}})

    monkeypatch.setattr(cookie_pump, "find_page", lambda domain: "ws://fixture")
    monkeypatch.setattr(cookie_pump, "connect", lambda *a, **k: Socket())
    original_dump = json.dump

    def dump(value, stream, **kwargs):
        assert target.read_text(encoding="utf-8") == old
        if fail_serialization:
            stream.write("partial")
            raise OSError("serialization interrupted")
        original_dump(value, stream, **kwargs)

    monkeypatch.setattr(cookie_pump.json, "dump", dump)
    if fail_serialization:
        with pytest.raises(OSError, match="serialization interrupted"):
            cookie_pump.main(out=str(target))
        assert target.read_text(encoding="utf-8") == old
    else:
        cookie_pump.main(out=str(target))
        assert json.loads(target.read_text(encoding="utf-8")) == cookies
    assert list(tmp_path.iterdir()) == [target]


@pytest.fixture
def index_transport(monkeypatch):
    real_strftime = time.strftime
    monkeypatch.setattr(time, "strftime", lambda fmt, *args: real_strftime(
        fmt, time.struct_time((2026, 12, 3, 10, 11, 12, 3, 337, -1))))
    monkeypatch.setattr(time, "sleep", lambda seconds: None)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 0, json.dumps({"data": [{"id": "tag", "name": "market", "desc": "video"}]}).encode(), b""))
    monkeypatch.setattr(browser_fetch, "fetch", lambda *a, **k:
                        '<a href="/explore/abc123">Market <span class="like">10</span></a>')


@pytest.mark.parametrize("name", ["dy_index.py", "dy_search.py", "xhs_index.py"])
def test_index_runs_same_second_keep_both_parts(tmp_path, monkeypatch, index_transport, name):
    script = copy_script(tmp_path, name)
    monkeypatch.setattr(sys, "argv", [str(script), "market"])
    for _ in range(2):
        runpy.run_path(str(script), run_name="__main__")
    parts = list((tmp_path / "data" / "index").rglob("*.parquet"))
    assert len(parts) == 2
    assert all(pq.ParquetFile(part).read().num_rows == 1 for part in parts)


@pytest.mark.parametrize("name", ["dy_index.py", "dy_search.py", "xhs_index.py"])
def test_index_failed_write_is_not_published(tmp_path, monkeypatch, index_transport, name):
    script = copy_script(tmp_path, name)
    monkeypatch.setattr(sys, "argv", [str(script), "market"])
    runpy.run_path(str(script), run_name="__main__")
    parts = list((tmp_path / "data" / "index").rglob("*.parquet"))
    original = parts[0].read_bytes()

    def fail_write(table, path, **kwargs):
        Path(path).write_bytes(b"partial parquet")
        raise OSError("write interrupted")

    monkeypatch.setattr(pq, "write_table", fail_write)
    with pytest.raises(OSError, match="write interrupted"):
        runpy.run_path(str(script), run_name="__main__")
    assert list((tmp_path / "data" / "index").rglob("*.parquet")) == parts
    assert parts[0].read_bytes() == original
    assert list(parts[0].parent.iterdir()) == parts


def test_dy_search_exits_nonzero_for_partial_collection(tmp_path, monkeypatch, index_transport):
    script = copy_script(tmp_path, "dy_search.py")
    monkeypatch.setattr(sys, "argv", [str(script), "good", "bad"])

    def invoke(command, **kwargs):
        if "bad" in command:
            return subprocess.CompletedProcess(command, 2, b"", b"keyword failed")
        return subprocess.CompletedProcess(command, 0, b'{"data":[{"desc":"video"}]}', b"")

    monkeypatch.setattr(subprocess, "run", invoke)
    with pytest.raises(SystemExit) as exited:
        runpy.run_path(str(script), run_name="__main__")
    assert exited.value.code != 0
    parts = list((tmp_path / "data" / "index").rglob("*.parquet"))
    assert len(parts) == 1
    assert pq.ParquetFile(parts[0]).read().to_pydict()["keyword"] == ["good"]


def test_find_future_uses_execution_date(tmp_path):
    script = copy_script(tmp_path, "find_future.py")
    today = date.today()
    write_rows(tmp_path, "dates.parquet", [dict(
        code=label, board="news", title=label, created_at=day.isoformat(),
    ) for label, day in [("yesterday", today - timedelta(days=1)),
                         ("today", today), ("tomorrow", today + timedelta(days=1))]])
    result = cli(script)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == "1 条未来日期"
    assert "tomorrow" in result.stdout
    assert "yesterday" not in result.stdout
