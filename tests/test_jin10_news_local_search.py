"""Focused regressions for offline Jin10 get_news detail search."""
import hashlib
import json
import sqlite3

import pytest

from history.local_news_search import search
from history.local_search_archives import iter_archives, jin10_news_body_class


def _pack(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    )


def _receipt(db_path, rid, ident, *, title="白银上涨",
             observed_at="2026-12-01T00:00:00+00:00",
             content="正文有实质内容。", intro="简介", time="2026-12-01 10:00:00",
             url=None, data_id=None, status=200, extra_args=None, corrupt=False):
    args = {"id": ident} | (extra_args or {})
    data = {"id": ident if data_id is None else data_id, "title": title,
            "introduction": intro, "content": content, "time": time,
            "url": url or f"https://xnews.jin10.com/details/{ident}"}
    payload = _pack({"status": status,
                     "data": data if status == 200 else None, "message": "ok"})
    sha = hashlib.sha256(payload.encode()).hexdigest()
    if corrupt:
        sha = "0" * 64
    with sqlite3.connect(db_path) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS receipts(id INTEGER PRIMARY KEY,"
            "tool TEXT NOT NULL,args TEXT NOT NULL,observed_at TEXT NOT NULL,"
            "payload TEXT NOT NULL,sha256 TEXT NOT NULL,credential_tag TEXT NOT NULL)")
        db.execute(
            "INSERT INTO receipts(id,tool,args,observed_at,payload,sha256,credential_tag)"
            " VALUES(?,?,?,?,?,?,?)",
            (rid, "get_news", _pack(args), observed_at, payload, sha, "tag"))


def _state(tmp_path):
    path = tmp_path / "ops" / "jin10-mcp" / "state.sqlite3"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_body_class_labels():
    assert jin10_news_body_class({"content": ""}) == "no_body"
    assert jin10_news_body_class({"content": "。。。…"}) == "no_body"
    assert jin10_news_body_class({"content": "<p><br/></p>"}) == "no_body"
    assert jin10_news_body_class(
        {"content": "<script>var x = 1;</script><style>p{}</style>"}) == "no_body"
    assert jin10_news_body_class({"content": "白银上涨。"}) == "substantive"
    assert jin10_news_body_class(
        {"content": "<p>白银<b>上涨</b>。</p>"}) == "substantive"
    assert jin10_news_body_class(
        {"content": "白银上涨", "title": "白银上涨"}) == "no_body"
    assert jin10_news_body_class(
        {"content": "简介正文", "introduction": "简介正文"}) == "no_body"
    assert jin10_news_body_class(
        {"content": "白银上涨。该内容仅为VIP用户提供"}) == "markers_only"
    assert jin10_news_body_class(
        {"content": "白银上涨 […] 该内容仅为VIP"}) == "markers_only"
    assert jin10_news_body_class(
        {"content": "白银上涨，continue reading"}) == "markers_only"


def test_real_shaped_versions_merge_with_prior_observed_at(tmp_path):
    path = _state(tmp_path)
    _receipt(path, 1, "1001", observed_at="2026-12-01T00:00:00+00:00")
    _receipt(path, 2, "1001", observed_at="2026-12-02T00:00:00+00:00")
    # Other tools are ignored.
    with sqlite3.connect(path) as db:
        db.execute(
            "INSERT INTO receipts(id,tool,args,observed_at,payload,sha256,credential_tag)"
            " VALUES(3,'list_flash','{}','2026-12-01T00:00:00+00:00','{}','"
            + hashlib.sha256(b"{}").hexdigest() + "','tag')")
    rows = list(iter_archives(tmp_path))
    assert rows and all(s == "news:jin10-news" for s, _, _ in rows)
    assert all(r["material"] == "reference" and r["text"] == "" for _, _, r in rows)
    for _, _, r in rows:
        assert "content" not in r["raw"]["data"]
        assert "introduction" not in r["raw"]["data"]
        assert r["url"] == "https://xnews.jin10.com/details/1001"
    result = search(tmp_path, "白银上涨")
    (hit,) = [h for h in result["hits"] if h["source"] == "news:jin10-news"]
    assert hit["material"] == "reference"
    assert hit["jin10_news_id"] == "1001"
    assert hit["jin10_body_class"] == "substantive"
    assert len(hit["observations"]) == 2
    assert [o["observed_at"] for o in hit["observations"]] == [
        "2026-12-01T00:00:00+00:00", "2026-12-02T00:00:00+00:00"]
    assert all("sha256" in o and "receipt_id" in o for o in hit["observations"])
    assert len({o["material_version"] for o in hit["observations"]}) == 1
    # Ordinary representation keeps no raw body; replay stays with the gateway.
    assert hit["read_status"] == "no_retained_body"
    assert not search(tmp_path, "白银上涨", body="full_text")["hits"]
    # Exact ID hit works even though the id is not in the title.
    by_id = search(tmp_path, "1001")
    assert any(h["source"] == "news:jin10-news"
               and h["matched_field"] == "jin10_news_id" for h in by_id["hits"])


def test_distinct_revisions_do_not_share_one_version(tmp_path):
    path = _state(tmp_path)
    _receipt(path, 1, "1001", content="正文有实质内容。",
             observed_at="2026-12-01T00:00:00+00:00")
    _receipt(path, 2, "1001", content="更新后的正文内容不同。",
             observed_at="2026-12-02T00:00:00+00:00")
    result = search(tmp_path, "白银上涨")
    hits = [h for h in result["hits"] if h["source"] == "news:jin10-news"]
    assert len(hits) == 2
    versions = {h["observations"][0]["material_version"] for h in hits}
    assert len(versions) == 2
    assert all(h["observations"][0]["sha256"] for h in hits)


def test_digest_mismatch_rejected(tmp_path):
    path = _state(tmp_path)
    _receipt(path, 1, "1001", corrupt=True)
    with pytest.raises(ValueError, match="digest mismatch"):
        list(iter_archives(tmp_path))


def test_wrong_identity_rejected(tmp_path):
    path = _state(tmp_path)
    _receipt(path, 1, "1001", data_id="9999")
    with pytest.raises(ValueError, match="identity mismatch"):
        list(iter_archives(tmp_path))


@pytest.mark.parametrize("kwargs,match", [
    ({"url": "https://example.test/news/1"}, "URL mismatch"),
    ({"extra_args": {"cursor": "x"}}, "exact id arg"),
    ({"status": 500}, "successful"),
])
def test_unverifiable_receipt_rejected(tmp_path, kwargs, match):
    path = _state(tmp_path)
    _receipt(path, 1, "1001", **kwargs)
    with pytest.raises(ValueError, match=match):
        list(iter_archives(tmp_path))


def test_non_numeric_id_rejected(tmp_path):
    path = _state(tmp_path)
    _receipt(path, 1, "abc")
    with pytest.raises(ValueError, match="numeric id"):
        list(iter_archives(tmp_path))
