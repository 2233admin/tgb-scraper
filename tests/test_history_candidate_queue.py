import pytest


def test_header_batches_resume_without_repeating_and_coverage_is_not_rights(tmp_path):
    from history.candidate_queue import resolve_batch

    urls = {"a": "A", "b": "B", "c": "C", "d": "D"}
    calls = []

    def fetch(_, u):
        calls.append(u)
        return dict(
            source_commit="pin",
            day={"A": "2022-01-01", "B": None, "C": "2022-02-01", "D": "2022-03-01"}[u],
            state="unknown" if u == "B" else "dated",
            prefix_sha256="1" * 64,
        )

    db = tmp_path / "dates.sqlite3"
    gaps = {"2022-02"}

    def run():
        return resolve_batch(db, None, urls, gaps, "pin", fetch=fetch, budget=2)

    one = run()
    two = run()
    three = run()
    assert one["remaining"] == 2 and two["remaining"] == three["remaining"] == 0
    assert calls == list("ABCD") and three["by_missing_month"] == {"2022-02": ["c"]}
    assert three["unknown"] == 1 and three["dated"] == 3
    from unittest.mock import patch
    import history.candidate_queue as queue

    with patch.dict(
        queue.EXCLUDED, {"pin": {"c": "invitation"}, "other": {"a": "promotion"}}
    ):
        report = run()
        assert report["by_missing_month"] == {} and report["excluded"] == {
            "c": "invitation"
        }
        assert report["dated"] == three["dated"]


def test_failed_header_lookup_keeps_committed_prefix(tmp_path):
    from history.candidate_queue import resolve_batch

    urls = {"a": "A", "b": "B"}
    calls = []

    def fetch(_, u):
        calls.append(u)
        if u == "B" and len(calls) == 2:
            raise PermissionError("denied")
        return dict(source_commit="rev", day=None, state="unknown")

    args = (tmp_path / "d.sqlite3", None, urls, set(), "rev")
    with pytest.raises(PermissionError):
        resolve_batch(*args, fetch=fetch)
    resume = resolve_batch(*args, fetch=fetch)
    assert calls == ["A", "B", "B"] and resume["remaining"] == 0


def test_gap_summary_distinguishes_missing_evidence_from_exclusions(
    tmp_path, monkeypatch
):
    import history.candidate_queue as q

    def fetch(_, key):
        day = {"a": "2020-01-03", "b": "2020-02-04"}.get(key)
        return dict(
            source_commit="rev",
            day=day,
            state="dated" if day else "unknown",
            prefix_sha256=None if key == "d" else "a" * 64,
        )

    monkeypatch.setitem(q.EXCLUDED, "rev", {"b": "invitation"})
    args = (
        tmp_path / "dates.sqlite3",
        None,
        {k: k for k in "abcd"},
        {"2020-01", "2020-02", "2020-03"},
        "rev",
    )
    q.resolve_batch(*args, fetch=fetch, budget=2)
    r = q.resolve_batch(*args, fetch=fetch, budget=2)
    assert r["by_missing_month"] == {"2020-01": ["a"]}
    assert r["only_excluded_months"] == ["2020-02"] and r[
        "no_dated_candidate_months"
    ] == ["2020-03"]
    assert (
        r["unknown_with_prefix"] == 1
        and r["unknown_without_prefix"] == 1
        and r["remaining"] == 0
    )
