import pytest


def test_pending_rights_do_not_block_an_approved_gap_or_authorize_an_ambiguous_issue():
    from history.domestic_cycle import issue_tasks

    index = {
        "editions": {
            "jan": {
                "edition_month": "2019-01",
                "candidates": [{"id": "p", "approved_key": None}],
            },
            "feb": {
                "edition_month": "2019-02",
                "candidates": [
                    {"id": "a", "approved_key": "A"},
                    {"id": "b", "approved_key": "B"},
                ],
            },
            "mar": {
                "edition_month": "2019-03",
                "candidates": [{"id": "c", "approved_key": "C"}],
            },
            "combined": {
                "edition_month": None,
                "candidates": [{"id": "d", "approved_key": None}],
            },
        }
    }
    plan = issue_tasks(
        index,
        {"2019-02": {"A", "B"}, "2019-03": {"C"}},
        {"A"},
        {"2019-02"},
        "2018-01",
        "2026-12",
    )
    assert plan["work"] == [("2019-03", ["C"]), ("2019-02", ["B"])]
    assert plan["pending_review"] == {"2019-01": ["p"], "combined": ["d"]}
    with pytest.raises(ValueError, match="catalog"):
        issue_tasks(
            index,
            {"2019-02": {"A", "B"}, "2019-03": {"C", "unlisted"}},
            {"A"},
            set(),
            "2018-01",
            "2026-12",
        )


def test_resolved_candidates_do_not_hide_new_or_changed_sources(tmp_path):
    import json
    from history.domestic_cycle import save, review_queue

    original = dict(
        index="index", source_commit="old", by_missing_month={"2018-05": ["known"]}
    )
    packet = save(tmp_path, "date-candidates", original)
    decision = dict(
        format="domestic-review-dispositions/1",
        index_sha256="index",
        source_commit="old",
        packet=packet,
        rows=[dict(month="2018-05", id="known", status="held")],
    )
    review = tmp_path / "review-dispositions-example.json"
    review.write_text(json.dumps(decision))
    headers = dict(source_commit="old", by_missing_month={"2018-05": ["known", "new"]})
    checked = review_queue(tmp_path, headers, "index")
    assert checked["next_by_month"] == {"2018-05": ["new"]} and checked[
        "prior_decisions"
    ] == {"known": "held"}
    for source, idx in [("new", "index"), ("old", "changed")]:
        assert (
            review_queue(tmp_path, headers | {"source_commit": source}, idx)[
                "next_by_month"
            ]
            == headers["by_missing_month"]
        )
    decision["rows"][0]["id"] = "new"
    review.write_text(json.dumps(decision))
    with pytest.raises(ValueError, match="decision"):
        review_queue(tmp_path, headers, "index")


def test_unreviewed_gap_precedes_sparse_month_and_never_reoffers_held_id(tmp_path):
    import json
    from history.domestic_cycle import save, review_queue

    original = dict(
        index="index", source_commit="pin", by_missing_month={"2018-01": ["held"]}
    )
    packet = save(tmp_path, "date-candidates", original)
    (tmp_path / "review-dispositions-known.json").write_text(
        json.dumps(
            dict(
                format="domestic-review-dispositions/1",
                index_sha256="index",
                source_commit="pin",
                packet=packet,
                rows=[dict(month="2018-01", id="held", status="held")],
            )
        )
    )
    current = dict(
        source_commit="pin",
        by_missing_month={"2020-02": ["gap"]},
        by_sparse_train_month={"2018-01": ["held", "thin"]},
    )
    ranked = review_queue(tmp_path, current, "index")
    assert ranked["next_by_month"] == {"2020-02": ["gap"]}
    assert ranked["next_sparse_train_month"] == {"2018-01": ["thin"]}
    assert [r["id"] for r in ranked["next_batch"]] == ["gap", "thin"]


def test_ranked_train_depth_continues_after_singletons_without_reopening_old_reviews(
    tmp_path,
):
    import json
    from history.candidate_queue import resolve_batch
    from history.domestic_cycle import review_queue, save

    dates = {
        "gap": "2018-01-01",
        "thin": "2022-02-03",
        "old": "2020-01-07",
        "fresh": "2020-01-08",
        "newer": "2022-04-02",
        "deep": "2019-01-06",
        "holdout": "2025-01-01",
    }
    depth = {"2022-02": 1, "2020-01": 2, "2022-04": 2, "2019-01": 3}

    def fetch(_, key):
        return dict(
            state="dated", day=dates[key], prefix_sha256="a" * 64, source_commit="pin"
        )

    headers = resolve_batch(
        tmp_path / "dates.db",
        None,
        {k: k for k in dates},
        {"2018-01"},
        "pin",
        fetch=fetch,
        train_depth=depth,
    )
    old_packet = save(
        tmp_path,
        "date-candidates",
        dict(
            index="idx",
            source_commit="pin",
            by_missing_month={},
            by_sparse_train_month={"2020-01": ["old"]},
        ),
    )
    (tmp_path / "review-dispositions-old.json").write_text(
        json.dumps(
            dict(
                format="domestic-review-dispositions/1",
                source_commit="pin",
                index_sha256="idx",
                packet=old_packet,
                rows=[dict(month="2020-01", id="old", status="held")],
            )
        )
    )
    result = review_queue(tmp_path, headers, "idx")
    assert [r["id"] for r in result["next_batch"]] == [
        "gap",
        "thin",
        "fresh",
        "newer",
        "deep",
    ]
    assert result["next_sparse_train_month"] == {"2022-02": ["thin"]}
    assert result["next_batch"][-1]["tier"] == "train_depth"
    packet = save(tmp_path, "date-candidates", dict(headers, index="idx"))
    (tmp_path / "review-dispositions-new.json").write_text(
        json.dumps(
            dict(
                format="domestic-review-dispositions/1",
                source_commit="pin",
                index_sha256="idx",
                packet=packet,
                rows=[dict(month="2020-01", id="fresh", status="excluded")],
            )
        )
    )
    assert [r["id"] for r in review_queue(tmp_path, headers, "idx")["next_batch"]] == [
        "gap",
        "thin",
        "newer",
        "deep",
    ]
