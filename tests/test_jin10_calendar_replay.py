import hashlib
import json
from urllib.parse import urlencode

import pyarrow.parquet as pq
import pytest

import jin10.calendar_replay as replay


IDENT = "20261208075049318800"
STAMP = "2026-12-08 07:50:49"


def card(actual=0):
    return dict(
        id=IDENT,
        time=STAMP,
        type=1,
        important=0,
        channel=[1],
        data=dict(
            name="名义GDP季率终值",
            country="日本",
            time_period="第三季度",
            actual=actual,
            consensus="0.40",
            previous="0.40",
            revised=None,
            unit="%",
            indicator_id=734,
            data_id=1179462,
            pub_time="2026-12-08 07:50:00",
        ),
    )


def receipt(
    data, records, *, run="a", at="2026-12-08T01:00:00+00:00", status="reconciled"
):
    folder = data / "ops" / "jin10-backfill" / ("1" * 32) / (run * 32)
    folder.mkdir(parents=True)
    page = folder / "page-1.json"
    payload = json.dumps(dict(status=200, data=records)).encode()
    page.write_bytes(payload)
    path = folder / "receipt.json"
    entry = dict(
        cursor=STAMP,
        url="https://flash-api.jin10.com/get_flash_list?"
        + urlencode(dict(channel=-8200, vip=1, max_time=STAMP)),
        http_status=200,
        file=page.relative_to(data).as_posix(),
        received_at=at,
        sha256=hashlib.sha256(payload).hexdigest(),
    )
    doc = dict(
        mode="automatic",
        status=status,
        closing="1" * 32,
        pages=[entry],
        receipt=path.relative_to(data).as_posix(),
    )
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path, doc


def test_additive_versions_and_first_page_evidence(tmp_path):
    # Lexicographically first directory is a repeat observed later.
    receipt(tmp_path, [card()], run="a", at="2026-12-08T03:00:00+00:00")
    src, first = receipt(
        tmp_path,
        [card(), dict(card(), type=0), dict(card(), vip=True)],
        run="b",
        status="incomplete",
    )
    result = replay.replay(tmp_path)
    assert (
        result["written"],
        result["calendar_observations"],
        result["repeat_observations"],
    ) == (1, 2, 1)
    folder = tmp_path / "staging" / "jin10-calendar"
    (shard,) = folder.glob("*.parquet")
    original = shard.read_bytes()
    (row,) = pq.ParquetFile(shard).read().to_pylist()
    assert (row["upstream_id"], row["created_at"], row["board"]) == (
        IDENT,
        STAMP,
        "jin10-flash",
    )
    assert json.loads(row["jin10_calendar"])["actual"] == 0
    assert row["observed_at"] == "2026-12-08T01:00:00.000000+00:00"
    assert row["raw_sha256"] == first["pages"][0]["sha256"]
    assert row["history_ref"] == first["pages"][0]["file"]
    assert row["receipt_status"] == "incomplete"
    receipt(tmp_path, [card(-0.1)], run="c", at="2026-12-08T04:00:00+00:00")
    assert replay.replay(tmp_path)["written"] == 1
    assert replay.replay(tmp_path)["written"] == 0
    rows = [
        r
        for f in folder.glob("*.parquet")
        for r in pq.ParquetFile(f).read().to_pylist()
    ]
    assert len(rows) == len({r["code"] for r in rows}) == 2
    assert next(
        r["observed_at"]
        for r in rows
        if json.loads(r["jin10_calendar"])["actual"] == -0.1
    ).startswith("2026-12-08T04:00:00")
    assert shard.read_bytes() == original and json.loads(src.read_bytes()) == first
    assert not list(tmp_path.glob("*.db"))


def test_search_by_native_id_preserves_structured_values_and_version_time(tmp_path):
    from history.local_news_search import search

    before = "2026-12-08T01:00:00+00:00"
    after = "2026-12-08T02:00:00+00:00"
    receipt(tmp_path, [card(None)], run="a", at=before)
    receipt(tmp_path, [card(0), dict(card(1), id="111")], run="b", at=after)
    replay.replay(tmp_path)
    hits = search(tmp_path, IDENT)["hits"]
    assert all(h["upstream_id"] == IDENT and h["material"] == "reference" for h in hits)
    clocks = {
        h["calendar"]["actual"]: h["observations"][0]["observed_at"] for h in hits
    }
    assert clocks == {
        None: before.replace("+00:", ".000000+00:"),
        0: after.replace("+00:", ".000000+00:"),
    }
    assert all(
        h["calendar"]["previous"] == "0.40"
        and h["observations"][0]["first_seen_at"] is None
        for h in hits
    )
    assert search(tmp_path, "名义GDP", body="full_text")["hits"] == []
    from history.local_news_search import read_version

    o = hits[0]["observations"][0]
    with pytest.raises(ValueError, match="no_retained_body"):
        read_version(tmp_path, o["locator"], o["material_version"])


def test_existing_projection_needs_exact_page_evidence(tmp_path):
    import pyarrow as pa

    receipt(tmp_path, [card()])
    replay.replay(tmp_path)
    (path,) = (tmp_path / "staging/jin10-calendar").glob("*.parquet")
    with pq.ParquetFile(path) as part:
        table = part.read()
    pos = table.schema.get_field_index("raw_sha256")
    pq.write_table(
        table.set_column(pos, table.schema.field(pos), pa.array(["0" * 64])), path
    )
    with pytest.raises(ValueError, match="receipt mismatch"):
        replay.replay(tmp_path)


@pytest.mark.parametrize(
    "change",
    [
        "digest",
        "url",
        "scope",
        "extra_param",
        "file",
        "naive",
        "http",
        "business",
        "saved",
        "private",
        "invalid_id",
    ],
)
def test_no_projection_from_unverified_evidence(tmp_path, change):
    raw = card()
    if change == "private":
        raw["data"]["lock"] = 1
    if change == "invalid_id":
        raw["id"] = True
    path, doc = receipt(tmp_path, [raw])
    entry = doc["pages"][0]
    if change == "digest":
        entry["sha256"] = "0" * 64
    if change == "url":
        entry["url"] = entry["url"].replace("flash-api.jin10.com", "example.invalid")
    if change == "scope":
        entry["url"] = entry["url"].replace("-8200", "8200")
    if change == "extra_param":
        entry["url"] += "&other=1"
    if change == "file":
        entry["file"] = "../page-1.json"
    if change == "naive":
        entry["received_at"] = "2026-12-08T01:00:00"
    if change == "http":
        entry["http_status"] = 403
    if change == "business":
        buf = json.dumps(dict(status=403, data=[raw])).encode()
        (path.parent / "page-1.json").write_bytes(buf)
        entry["sha256"] = hashlib.sha256(buf).hexdigest()
    if change == "saved":
        doc["mode"] = "saved"
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert replay.replay(tmp_path)["written"] == 0
    assert not list(tmp_path.rglob("*.parquet"))
