import sqlite3
import sys
from contextlib import closing

import httpx
import pyarrow.parquet as pq
import pytest

import nmd_runtime.worker as worker


@pytest.mark.parametrize("status", [200, 404, 503, 302])
def test_inconclusive_listing_is_retried_before_advancing(tmp_path, monkeypatch, status):
    requests = []
    recovered = False
    client = httpx.Client
    post = '<div class="comment-data" id="reply_1_0"><div class="comment-data-text">Forum post</div></div>'

    def respond(request):
        path = request.url.path
        requests.append(path)
        if path == "/bbs/" and not recovered:
            if status == 302:
                return httpx.Response(302, headers={"Location": "/CertPage"})
            return httpx.Response(status, text="<html><p>No post listing</p></html>")
        if path == "/CertPage":
            return httpx.Response(200, text="<html><p>Challenge</p></html>")
        if path in ("/bbs/", "/bbs/2/0"):
            return httpx.Response(200, text='<a href="/a/123">Post</a>')
        if path == "/a/123":
            return httpx.Response(200, text=post)
        return httpx.Response(200, text="<html><p>No post listing</p></html>")

    monkeypatch.setattr(
        httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw)
    )
    monkeypatch.setattr(worker, "ROOT", tmp_path)
    args = ["worker.py", "--board", "bbs", "--anon", "--interval", "0"]
    monkeypatch.setattr(sys, "argv", [*args, "--max-pages", "6"])
    result = worker.main()
    assert requests == (["/bbs/", "/CertPage"] if status == 302 else ["/bbs/"])
    assert result == 1
    with closing(sqlite3.connect(tmp_path / "data" / "state.db")) as db:
        assert db.execute("SELECT next_page FROM cursor").fetchone() == (2,)
        assert db.execute("SELECT page FROM page_claims").fetchall() == [(1,)]

        recovered = True
        requests.clear()
        monkeypatch.setattr(sys, "argv", [*args, "--max-pages", "2"])
        assert worker.main() == 0
        assert requests == ["/bbs/", "/a/123", "/bbs/2/0"]
        assert db.execute("SELECT next_page FROM cursor").fetchone() == (3,)
        assert db.execute("SELECT page FROM page_claims").fetchall() == []
        assert db.execute("SELECT code, floor FROM seen").fetchall() == [("123", 0)]
    files = list((tmp_path / "data" / "parquet").rglob("*.parquet"))
    assert [row["text"] for file in files for row in pq.ParquetFile(file).read().to_pylist()] == ["Forum post"]


def test_expired_owner_cannot_release_reclaimed_page(tmp_path, monkeypatch):
    dbpath = tmp_path / "data" / "state.db"
    monkeypatch.setattr(worker.time, "time", lambda: 1)
    with closing(worker.open_state(dbpath)) as first, closing(worker.open_state(dbpath)) as second:
        expired = worker.claim(first, "bbs")
        monkeypatch.setattr(worker.time, "time", lambda: worker.LEASE_SECONDS + 2)
        replacement = worker.claim(second, "bbs")
        assert replacement.page == expired.page == 1
        worker.give_back(first, "bbs", expired)
        assert worker.claim(first, "bbs").page == 2
