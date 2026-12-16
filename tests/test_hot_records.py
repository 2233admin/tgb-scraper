import json
import shutil

import pytest

import hot_crawler as hot
from nmd_runtime import cli


def test_news_jobs_need_no_calendar(monkeypatch):
    def missing():
        raise AssertionError("unexpected market dependency")

    monkeypatch.setattr(hot, "last_trading_day", missing)
    job = hot.Job("news", ["portal", "{keyword}"], "feed")
    assert hot.render_argv(job, "降准") == ["portal", "降准"]
    monkeypatch.setattr(hot, "last_trading_day", lambda: "2026-12-15")
    dated = hot.Job("bars", ["prices", "{last_trading_day}"], "prices")
    assert hot.render_argv(dated) == ["prices", "2026-12-15"]


def test_hot_scope_rejects_ambiguous_or_unsafe_board(tmp_path):
    from nmd_runtime.record_corpus import rows

    config = tmp_path / "crawlers.json"
    job = dict(id="feed", argv=["reader"], board="board")
    for jobs in ([job, dict(job, id="other", board="BOARD")], [dict(job, board="../outside")], [job, job]):
        config.write_text(json.dumps({"jobs": jobs}), encoding="utf-8")
        with pytest.raises(ValueError):
            list(rows("hot", tmp_path, "feed"))


@pytest.mark.skipif(not shutil.which("duckdb"), reason="Parquet projection requires DuckDB CLI")
def test_hot_replay_index_and_offline_summary(tmp_path, monkeypatch, capsys):
    source = tmp_path / "archive"
    source.mkdir()
    store = source / "data" / "hot"
    job = hot.Job("feed", ["portal", "{keyword}"], "cn-test", key="id", date="source",
                  keywords=["A", "B"], fields={"title": "name", "text": "body.text",
                  "date": "time", "likes": "likes"})
    hot.write_jobs([job], source / "crawlers.json")
    raw = [{"id": 1, "name": "旧稿"}, {"id": 1, "name": "修订",
           "body": {"text": "降准消息"}, "time": "2026/12/15", "likes": "1.2万"},
           {"id": 2, "name": "降准观察"}, {"id": 3}]
    monkeypatch.setattr(hot, "run_opencli", lambda argv, timeout: {"data": raw})
    for _ in range(2):
        assert hot.run_job(job, store)["errors"] == {}

    def call(*args):
        assert cli.main(["--workspace", str(tmp_path), "data", *args]) == 0
        return json.loads(capsys.readouterr().out)

    build = ("index", "hot", "--selector", "feed", "--source-root", str(source))
    assert call(*build)["rows"] == 4
    assert call(*build)["rows"] == 4
    hot.save_rows([dict(hot.load_rows(job.board, store)[0], board="wrong", code="bad")], job.board, store)
    with pytest.raises(SystemExit) as failed:
        call(*build)
    assert failed.value.code == 1
    assert "board" in capsys.readouterr().err
    source.rename(tmp_path / "offline")
    hits = call("query", "hot", "--words", "降准", "--since", "2026-12-15")["records"]
    assert {r["data"]["uid"] for r in hits} == {"A", "B"}
    assert all(r["data"]["likes"] == 12000 and "close" not in r["data"] for r in hits)
    assert call("query", "hot", "--words", "旧稿")["records"] == []
    summary = call("summary", "hot", "--words", "降准")
    assert summary["groups"] == [{"selector": "feed", "label": "cn-test", "rows": 4,
                                   "undated": 2, "first_day": "2026-12-15", "last_day": "2026-12-15"}]
    assert call("summary", "hot", "--until", "2026-12-14")["groups"] == []


def test_summary_counts_all_matches_across_independent_scopes(tmp_path):
    from nmd_runtime import record_store

    def records(n):
        for i in range(n):
            yield str(i), "2026-12-15", "board", {"title": "policy"}

    for scope, count in [("first", 13), ("second", 2)]:
        record_store.replace(tmp_path, "hot", scope, tmp_path, records(count))
    page = record_store.query(tmp_path, "hot", words="policy")
    assert page["next_offset"] == 10
    summary = record_store.query(tmp_path, "hot", words="policy", summary=True)
    assert {g["selector"]: g["rows"] for g in summary["groups"]} == {"first": 13, "second": 2}
