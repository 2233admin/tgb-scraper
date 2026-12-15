import json
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pyarrow.parquet as pq
import pytest

import news


@pytest.fixture
def local_feed(tmp_path, monkeypatch):
    state = {"paths": ["/a"], "status": 200, "requests": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            state["requests"] += 1
            body = "<ul>" + "".join(
                f'<li><a href="{path}">News {path}</a>'
                '<time>2026-11-26 12:00</time></li>'
                for path in state["paths"]
            ) + "</ul>"
            self.send_response(state["status"])
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/"
    source = {"id": "local", "kind": "web_list", "config": {
        "url": url, "itemSelector": "li", "linkSelector": "a",
        "publishedAtSelector": "time",
    }}
    (tmp_path / "sources.json").write_text(json.dumps({"sources": [source]}), encoding="utf-8")
    monkeypatch.setattr(news, "ROOT", tmp_path)
    monkeypatch.setattr(news, "HEALTH", tmp_path / "data" / "health.json")
    monkeypatch.setattr(news, "EXTRA", [])
    monkeypatch.setattr(sys, "argv", ["news.py"])
    try:
        yield tmp_path, state, url
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def health(root):
    return json.loads((root / "data" / "health.json").read_text(encoding="utf-8"))["local"]


def stored_urls(root):
    return sorted(
        row["url"]
        for path in (root / "data" / "parquet").rglob("*.parquet")
        for row in pq.ParquetFile(path).read().to_pylist()
    )


def test_unchanged_feed_stays_active_and_later_article_is_saved(local_feed, monkeypatch):
    clock = SimpleNamespace(time=news.time.time, strftime=lambda fmt: "20261126-120000")
    monkeypatch.setattr(news, "time", clock)
    root, state, url = local_feed
    news.main()
    for _ in range(5):
        news.main()
    assert (health(root)["state"], health(root)["empty"]) == ("ok", 0)
    state["paths"].append("/b")
    news.main()
    assert stored_urls(root) == [url + "a", url + "b"]
    with sqlite3.connect(root / "data" / "state.db") as db:
        assert db.execute("SELECT COUNT(*) FROM seen").fetchone()[0] == 2


def test_zero_new_polls_update_check_time_not_publication_time(local_feed, monkeypatch):
    root, state, url = local_feed
    clock = SimpleNamespace(time=lambda: checked_at, strftime=lambda fmt: '20261126-130000')
    monkeypatch.setattr(news, 'time', clock)
    for n, outcome in enumerate(['updated', 'unchanged', 'unchanged', 'unchanged', 'unchanged', 'empty', 'empty'], 1):
        checked_at = 1_800_000_000 + n * 600
        state['paths'] = [] if outcome == 'empty' else ['/a']
        news.main()
        receipt = health(root)
        assert (state['requests'], receipt['last'], receipt['outcome']) == (n, checked_at, outcome)
        rows = [row for part in (root / 'data' / 'parquet').rglob('*.parquet')
                for row in pq.ParquetFile(part).read(columns=['url', 'created_at']).to_pylist()]
        assert rows == [{'url': url + 'a', 'created_at': '2026-11-26 12:00'}]


def test_failed_publish_leaves_ordinary_feed_available_to_retry(local_feed, monkeypatch):
    root, _, url = local_feed

    def fail_write(table, path, **kwargs):
        Path(path).write_bytes(b"partial")
        raise OSError("injected write failure")

    with monkeypatch.context() as m:
        m.setattr(pq, "write_table", fail_write)
        with pytest.raises(OSError, match="injected write failure"):
            news.main()
    assert not any(path.is_file() for path in (root / "data" / "parquet").rglob("*"))
    with sqlite3.connect(root / "data" / "state.db") as db:
        assert db.execute("SELECT COUNT(*) FROM seen").fetchone()[0] == 0
    news.main()
    assert stored_urls(root) == [url + "a"]


@pytest.mark.parametrize("evidence", [{"fail": 5}, {"retry_at": 1_021_600}])
def test_dead_source_recovers_after_probe_with_unchanged_items(local_feed, monkeypatch, evidence):
    root, state, url = local_feed
    news.main()
    last = 1_000_000
    (root / "data" / "health.json").write_text(
        json.dumps({"local": {"state": "dead", "empty": 5, "last": last, **evidence}}),
        encoding="utf-8",
    )
    with monkeypatch.context() as m:
        m.setattr(news.time, "time", lambda: last + 6 * 3600 - 1)
        news.main()
        assert state["requests"] == 1
        m.setattr(news.time, "time", lambda: last + 6 * 3600)
        news.main()
    assert state["requests"] == 2
    assert (health(root)["state"], health(root)["empty"]) == ("ok", 0)
    assert stored_urls(root) == [url + "a"]


@pytest.mark.parametrize("evidence", [{}, {"fail": 0}])
def test_legacy_empty_only_dead_is_checked(local_feed, evidence):
    root, state, url = local_feed
    news.HEALTH.parent.mkdir(exist_ok=True)
    news.HEALTH.write_text(json.dumps({"local": {"state": "dead", "last": news.time.time(), "empty": 5, **evidence}}))
    news.main()
    assert state["requests"] == 1 and stored_urls(root) == [url + "a"]
    assert health(root)["outcome"] == "updated"


def test_http_503_records_errors_and_backs_off(local_feed):
    root, state, _ = local_feed
    state["status"] = 503
    for count in range(1, 6):
        news.main()
        receipt = health(root)
        assert receipt["outcome"] == "error" and receipt["reason"] == "HTTP 503"
        assert receipt["fail"] == count and (receipt["state"] == "dead") == (count == 5)
    news.main()
    assert state["requests"] == 5


def test_interrupted_news_round_retries_same_x_batch(tmp_path, monkeypatch):
    ids = ("x-first", "x-second", "x-third")
    sources = [{"id": sid, "kind": "opencli"} for sid in ids]
    (tmp_path / "sources.json").write_text(json.dumps({"sources": sources}), encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    cursor = data / "x_offset.json"
    cursor.write_text('{"n": 0}', encoding="utf-8")
    monkeypatch.setattr(news, "ROOT", tmp_path)
    monkeypatch.setattr(news, "HEALTH", data / "health.json")
    monkeypatch.setattr(news, "EXTRA", [])
    monkeypatch.setattr(sys, "argv", ["news.py", "--x-limit", "2"])
    urls = {sid: f"https://example.test/{sid}" for sid in ids}
    interrupted = True

    def fetch(src):
        sid = src["id"]
        if interrupted and sid == "x-second":
            raise KeyboardInterrupt
        return [news.row(sid, urls[sid], sid, sid, "2026-12-01", "opencli")]

    monkeypatch.setattr(news, "parse_opencli", fetch)
    with pytest.raises(KeyboardInterrupt):
        news.main()
    assert stored_urls(tmp_path) == [urls["x-first"]]
    assert json.loads(cursor.read_text(encoding="utf-8")) == {"n": 0}

    interrupted = False
    news.main()
    assert stored_urls(tmp_path) == sorted(urls[sid] for sid in ids[:2])

    news.main()
    assert stored_urls(tmp_path) == sorted(urls.values())


def test_seen_set_lazy_point_lookup(tmp_path):
    db = sqlite3.connect(tmp_path / "s.db")
    db.execute("CREATE TABLE seen(code TEXT PRIMARY KEY, floor INT, board TEXT)")
    db.executemany(
        "INSERT INTO seen VALUES (?, ?, ?)", [("aaa", 1, "b1"), ("bbb", 1, "b2")]
    )
    db.commit()
    stmts = []
    db.set_trace_callback(stmts.append)
    seen = news.SeenSet(db)
    assert stmts == []
    assert ("aaa" in seen) is True
    assert ("zzz" in seen) is False
    assert len(stmts) == 2
    assert all("WHERE" in s for s in stmts)
    n = len(stmts)
    db.close()
    assert ("aaa" in seen) is True
    assert len(stmts) == n
