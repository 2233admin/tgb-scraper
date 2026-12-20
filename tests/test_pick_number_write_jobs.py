"""Regression tests for hot_rows.pick_number and crawler_jobs.write_jobs."""

from pathlib import Path

from nmd_runtime.crawler_jobs import Job, load_jobs, write_jobs
from hot.rows import pick_number


def test_pick_number_empty_source_returns_zero():
    assert pick_number({"v": "12"}, None) == 0.0
    assert pick_number({"v": "12"}, "") == 0.0


def test_pick_number_missing_or_none_returns_zero():
    assert pick_number({}, "v") == 0.0
    assert pick_number({"v": None}, "v") == 0.0


def test_pick_number_numeric_values():
    assert pick_number({"v": 42}, "v") == 42.0
    assert pick_number({"v": 3.14}, "v") == 3.14


def test_pick_number_comma_thousands():
    assert pick_number({"v": "1,234"}, "v") == 1234.0


def test_pick_number_negative_decimal_with_unit():
    assert pick_number({"v": "-12.5%"}, "v") == -12.5


def test_pick_number_embedded_number():
    assert pick_number({"v": "abc 3.14 xyz"}, "v") == 3.14


def test_pick_number_no_digits_returns_zero():
    assert pick_number({"v": "N/A"}, "v") == 0.0


def test_pick_number_dotted_path():
    assert pick_number({"a": {"b": "7"}}, "a.b") == 7.0
    # non-dict intermediate cannot be traversed
    assert pick_number({"a": 5}, "a.b") == 0.0


def _sample_job(**overrides):
    base = dict(
        id="j1",
        argv=["cmd", "arg"],
        board="b1",
        market="m1",
        records="data",
        fields={"title": "t"},
        key="title",
        date="now",
        timeout=180,
        keywords=["k1"],
        date_in_url=True,
    )
    base.update(overrides)
    return Job(**base)


def test_write_jobs_roundtrip(tmp_path: Path):
    path = tmp_path / "jobs.json"
    jobs = [_sample_job()]
    write_jobs(jobs, path)
    assert load_jobs(path) == jobs


def test_write_jobs_empty_list(tmp_path: Path):
    path = tmp_path / "jobs.json"
    write_jobs([], path)
    assert load_jobs(path) == []


def test_write_jobs_creates_parent_dirs(tmp_path: Path):
    path = tmp_path / "sub" / "dir" / "jobs.json"
    write_jobs([_sample_job(id="x")], path)
    assert path.exists()
    assert load_jobs(path)[0].id == "x"


def test_write_jobs_overwrites_existing(tmp_path: Path):
    path = tmp_path / "jobs.json"
    write_jobs([_sample_job(id="old")], path)
    write_jobs([_sample_job(id="new")], path)
    loaded = load_jobs(path)
    assert [j.id for j in loaded] == ["new"]
