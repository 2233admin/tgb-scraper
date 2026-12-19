import sqlite3
from contextlib import closing

import pytest


def test_persistent_worker_does_not_run_twice_for_unchanged_review(tmp_path):
    from history.domestic_watch import supervise

    clock = [0]
    key = ["approved-a"]
    calls = []
    ticks = []

    def collect():
        calls.append(key[0])
        return 0

    def pause(_):
        ticks.append(clock[0])
        clock[0] += 60
        if len(ticks) == 2:
            key[0] = "approved-b"
        if len(ticks) == 4:
            (tmp_path / "stop").touch()

    supervise(tmp_path, lambda: key[0], collect, lambda: clock[0], pause)
    assert calls == ["approved-a", "approved-b"]
    assert (tmp_path / "stop").exists()


def test_waiting_worker_rechecks_on_openeuler_review_change(tmp_path, monkeypatch):
    import history.domestic_watch as w

    monkeypatch.setattr(w, "ROOT", tmp_path)
    catalog = tmp_path / "history" / "openeuler.py"
    for name in {*w.INPUTS, catalog.name}:
        fixture = tmp_path / name
        fixture.parent.mkdir(parents=True, exist_ok=True)
        fixture.write_bytes(b"old")
    ran = []
    state = tmp_path / "state"

    def pause(_):
        if catalog.read_bytes() == b"old":
            catalog.write_bytes(b"new")
        else:
            (state / "stop").touch()

    w.supervise(
        state,
        w.fingerprint,
        lambda: ran.append(catalog.read_bytes()) or 0,
        lambda: 1,
        pause,
    )
    assert ran == [b"old", b"new"]


def test_worker_consumes_next_header_batch_without_new_inputs(tmp_path):
    from history.domestic_watch import supervise

    clock = [0]
    runs = []

    def batch():
        runs.append(clock[0])
        return 3 if len(runs) == 1 else 0

    def pause(_):
        clock[0] += 30
        if clock[0] >= 90:
            (tmp_path / "stop").touch()

    supervise(tmp_path, lambda: "unchanged", batch, lambda: clock[0], pause)
    assert runs == [0, 30]


def test_another_watcher_fails_without_waiting_or_starting_a_child(tmp_path):
    from history.domestic_watch import supervise

    with closing(sqlite3.connect(tmp_path / "watch.lock")) as owner:
        owner.execute("BEGIN IMMEDIATE")
        with pytest.raises(RuntimeError, match="already running"):
            supervise(tmp_path, lambda: "a", lambda: pytest.fail("unexpected download"))


def test_approval_input_cannot_supply_a_url_or_skip_the_digest():
    import history.qiuwen as q

    record = dict(
        month="2019-05",
        title="示例",
        index_title="4月29日：示例",
        revision="2",
        sha256="a" * 64,
        credit="【《求闻》北京4月18日讯】",
    )
    ((_, story),) = q.approved_dispatches([record])
    assert story.url == q.ARCHIVE + "/" + q.quote(record["title"])
    for change in (
        {"title": "../private"},
        {"sha256": ""},
        {"url": "https://example.org"},
        {"credit": "转载"},
    ):
        with pytest.raises(ValueError):
            list(q.approved_dispatches([record | change]))
