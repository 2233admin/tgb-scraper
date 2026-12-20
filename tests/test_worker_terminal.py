import sqlite3
import sys
from contextlib import closing

import httpx

import nmd_runtime.worker as worker


TERMINAL_JINGHUA_PAGE = """
<html>
  <div class="middle-items-list">
    <a class="pageDisabled" data-page-no="778">末页</a>
    <a class="pageDisabled next-page" data-page-no="782">下一页</a>
  </div>
</html>
"""


def test_jinghua_terminal_page_completes_board_without_retry(tmp_path, monkeypatch):
    db_path = tmp_path / "data" / "state.db"
    with closing(worker.open_state(db_path)) as db:
        db.execute("CREATE TABLE cursor(board TEXT PRIMARY KEY, next_page INT)")
        db.execute("CREATE TABLE page_claims(board TEXT, page INT, token TEXT, retry_after REAL, PRIMARY KEY(board, page))")
        db.execute("INSERT INTO cursor VALUES ('jinghua', 782)")
        db.execute("INSERT INTO page_claims VALUES ('jinghua', 781, 'expired', 0)")
        db.commit()

    requests = []
    real_client = httpx.Client

    def respond(request):
        requests.append(request.url.path)
        return httpx.Response(200, text=TERMINAL_JINGHUA_PAGE, request=request)

    monkeypatch.setattr(worker, "ROOT", tmp_path)
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs),
    )
    monkeypatch.setattr(
        sys,
        "argv",
        ["worker.py", "--board", "jinghua", "--anon", "--interval", "0"],
    )

    assert worker.main() == 0
    assert requests == ["/jinghua/781-0"]
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("SELECT next_page FROM cursor WHERE board='jinghua'").fetchone() == (0,)
        assert db.execute("SELECT page FROM page_claims WHERE board='jinghua'").fetchall() == []

    assert worker.main() == 0
    assert requests == ["/jinghua/781-0"]


def test_terminal_page_does_not_complete_while_earlier_claim_is_pending(tmp_path):
    db_path = tmp_path / "data" / "state.db"
    with closing(worker.open_state(db_path)) as db:
        db.execute("CREATE TABLE cursor(board TEXT PRIMARY KEY, next_page INT)")
        db.execute("CREATE TABLE page_claims(board TEXT, page INT, token TEXT, retry_after REAL, PRIMARY KEY(board, page))")
        db.execute("INSERT INTO cursor VALUES ('jinghua', 782)")
        db.executemany(
            "INSERT INTO page_claims VALUES ('jinghua', ?, ?, ?)",
            [(777, "active", 10**12), (781, "expired", 0)],
        )
        db.commit()
        reserved = worker.claim(db, "jinghua")
        assert reserved.page == 781

        assert not worker.mark_board_complete(db, "jinghua", reserved)

        assert db.execute("SELECT next_page FROM cursor WHERE board='jinghua'").fetchone() == (782,)
        assert db.execute("SELECT page FROM page_claims WHERE board='jinghua'").fetchall() == [(777,)]
