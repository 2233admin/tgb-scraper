import json
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired

import pyarrow.parquet as pq
import pytest

import social.dy_search as dy_search
from social.index import load_posts

STOCK = {"rank": 1, "desc": "A股盘后复盘", "author": "示例", "url": "https://www.douyin.com/video/100", "likes": 2300}
GOLD = {"rank": 1, "desc": "黄金涨跌", "author": "示例", "url": "https://www.douyin.com/video/200", "likes": 0}


@pytest.fixture
def root(monkeypatch, tmp_path):
    monkeypatch.setattr(dy_search, "OUT", tmp_path / "data/index/douyin-search")
    monkeypatch.setattr(dy_search, "STAGING", tmp_path / "data/staging/douyin-search")
    return tmp_path


def fake_browser(monkeypatch, outcomes, *, timed_out=False, code=None):
    def run(args, *, stdout, stderr, timeout):
        for outcome in outcomes:
            stdout.write(json.dumps(outcome).encode() + b"\n")
        if timed_out:
            stdout.write(b'{"keyword":')
            raise TimeoutExpired(args, timeout)
        if code is None:
            return CompletedProcess(args, int(any(r["state"] in {"failed", "blocked"} for r in outcomes)))
        return CompletedProcess(args, code)

    monkeypatch.setattr(dy_search.subprocess, "run", run)


def receipt(root):
    path, = (root / "data/staging/douyin-search").glob("*.json")
    return json.loads(path.read_text(encoding="utf-8"))


def test_missing_keyword_keeps_partial_out_of_daily_input(monkeypatch, root):
    fake_browser(monkeypatch, [
        {"keyword": "股市", "state": "results", "rows": [STOCK]},
        {"keyword": "黄金", "state": "failed", "reason": "page did not render"},
    ])
    with pytest.raises(SystemExit):
        dy_search.main(["股市", "黄金"])
    assert load_posts(root)["douyin_search"] == []
    part, = (root / "data/staging/douyin-search").glob("*.parquet")
    assert pq.read_table(part).column("keyword").to_pylist() == ["股市"]
    assert receipt(root)["keywords"]["黄金"]["state"] == "failed"


def test_links_without_consumer_fields_are_not_results(monkeypatch, root):
    fake_browser(monkeypatch, [{"keyword": "股市", "state": "results", "rows": [{"url": STOCK["url"]}]}])
    with pytest.raises(SystemExit):
        dy_search.main(["股市"])
    assert not list(dy_search.OUT.rglob("*.parquet"))


def test_explicit_empty_keyword_does_not_discard_complete_batch(monkeypatch, root):
    fake_browser(monkeypatch, [
        {"keyword": "股市", "state": "results", "rows": [STOCK]},
        {"keyword": "黄金", "state": "empty"},
    ])
    dy_search.main(["股市", "黄金"])
    only, = load_posts(root)["douyin_search"]
    assert (only["post_id"], only["text"], only["engagement"]) == (STOCK["url"], "A股盘后复盘", 2300)
    assert receipt(root)["keywords"]["黄金"]["state"] == "empty"


def test_confirmed_uncaptioned_card_is_counted_without_renumbering(monkeypatch, root):
    fake_browser(monkeypatch, [{
        "keyword": "股市", "state": "results", "without_caption": [2],
        "rows": [STOCK, {**GOLD, "rank": 3}],
    }])
    dy_search.main(["股市"])
    snapshot, = dy_search.OUT.rglob("*.parquet")
    assert pq.ParquetFile(snapshot).read().column("rank").to_pylist() == [1, 3]
    assert receipt(root)["keywords"]["股市"]["without_caption"] == [2]


def test_truncated_timeout_keeps_valid_prefix_out_of_daily_input(monkeypatch, root):
    fake_browser(monkeypatch, [{"keyword": "股市", "state": "results", "rows": [STOCK]}], timed_out=True)
    with pytest.raises(SystemExit):
        dy_search.main(["股市", "黄金"])
    assert load_posts(root)["douyin_search"] == []
    part, = (root / "data/staging/douyin-search").glob("*.parquet")
    assert pq.read_table(part).column("url").to_pylist() == [STOCK["url"]]
    assert receipt(root)["keywords"]["黄金"]["state"] == "failed"


def test_nonzero_exit_prevents_publication_even_with_all_words(monkeypatch, root):
    fake_browser(monkeypatch, [{"keyword": "股市", "state": "results", "rows": [STOCK]}], code=1)
    with pytest.raises(SystemExit):
        dy_search.main(["股市"])
    assert load_posts(root)["douyin_search"] == []
    assert receipt(root)["status"] == "partial"


def test_failed_write_leaves_previous_snapshot_readable(monkeypatch, root):
    previous = dy_search.OUT / "2026-11-29" / "part-093000.parquet"
    previous.parent.mkdir(parents=True)
    row = dict(GOLD, keyword="黄金", taken_at="2026-11-29 09:30", comments=0, shares=0)
    pq.write_table(dy_search.pa.Table.from_pylist([row], schema=dy_search.SCHEMA), previous)
    fake_browser(monkeypatch, [{"keyword": "股市", "state": "results", "rows": [STOCK]}])

    def broken_write(_, output, **kwargs):
        Path(output).write_bytes(b"interrupted")
        raise OSError("simulated disk error")

    monkeypatch.setattr(dy_search.pq, "write_table", broken_write)
    with pytest.raises((OSError, SystemExit)):
        dy_search.main(["股市"])
    assert list(dy_search.OUT.rglob("*.parquet")) == [previous]
    only, = load_posts(root)["douyin_search"]
    assert (only["post_id"], only["engagement"]) == (GOLD["url"], 0)
