"""Date-scoped, public history downloads and local-only verified readback."""

from contextlib import closing
from datetime import date, datetime, timezone
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from . import history_market, history_official, history_press

FAMILIES = (history_market, history_official, history_press)
SOURCES = {key: spec for family in FAMILIES for key, spec in family.SOURCES.items()}
ALLOWED = {key: family.HOSTS for family in FAMILIES for key in family.SOURCES}
LIMIT = 4 * 1024 * 1024


def _target(url, hosts):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in hosts or parts.fragment:
        raise ValueError("unexpected history endpoint")
    return parts


def _get(url, hosts):
    parts = _target(url, hosts)
    try:
        with closing(HTTPSConnection(parts.netloc, timeout=12)) as conn:
            conn.request(
                "GET",
                parts.path + ("?" + parts.query if parts.query else ""),
                headers={
                    "User-Agent": "news-and-market-data/0.1 (public history)",
                    "Accept-Encoding": "identity",
                },
            )
            with conn.getresponse() as response:
                if response.status != 200:
                    raise ValueError(f"{parts.netloc}: HTTP {response.status}")
                size = response.length
                data = response.read(LIMIT + 1)
                if len(data) > LIMIT or (size is not None and size != len(data)):
                    raise ValueError(
                        f"{parts.netloc}: incomplete or oversized response"
                    )
                return data
    except HTTPException as exc:
        raise ValueError(f"{parts.netloc}: incomplete HTTP response") from exc


def _location(root, source, day):
    if source not in SOURCES:
        raise ValueError("unknown history source; use history list")
    if (
        date.fromisoformat(day).isoformat() != day
        or date.fromisoformat(day) >= date.today()
    ):
        raise ValueError("choose a past calendar date YYYY-MM-DD")
    path = root.resolve() / "data" / "history-v1" / source / (day + ".json")
    if path.resolve() != path:
        raise ValueError("history path must not cross links")
    return path


def _encode(obj):
    return json.dumps(
        obj, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode("utf8")


def download(root, source, day):
    path = _location(root, source, day)
    _, _, fetch = SOURCES[source]
    result = fetch(date.fromisoformat(day), lambda url: _get(url, ALLOWED[source]))
    _target(result["url"], ALLOWED[source])
    records = result["records"]
    if (
        not isinstance(records, list)
        or not records
        or not all(isinstance(row, dict) and row.get("date") == day for row in records)
    ):
        raise ValueError(
            f"{source}: no verified records for {day}; previous download unchanged"
        )
    if not result["scope"] or type(result["complete"]) is not bool:
        raise ValueError("missing source scope")
    doc = dict(
        result,
        version=1,
        source=source,
        date=day,
        count=len(records),
        fetched_at=datetime.now(timezone.utc).isoformat(),
        use_status="reference_only",
    )
    doc["sha256"] = sha256(_encode(doc)).hexdigest()
    data = _encode(doc)
    if len(data) > LIMIT:
        raise ValueError("oversized history receipt")
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
    try:
        temp.write_bytes(data)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return {k: v for k, v in doc.items() if k != "records"} | {
        "path": path.relative_to(root.resolve()).as_posix()
    }


def read_day(root, source, day):
    path = _location(root, source, day)
    if not path.is_file():
        raise ValueError(f"no local download for {source} {day}")
    with path.open("rb") as f:
        raw = f.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("oversized history receipt")
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise ValueError("invalid history receipt")
    digest = doc.pop("sha256", None)
    if (
        doc.get("source") != source
        or doc.get("date") != day
        or sha256(_encode(doc)).hexdigest() != digest
    ):
        raise ValueError("invalid history receipt identity or digest")
    return doc | {"sha256": digest}


def catalog():
    fixed = {
        "history_fomc_2018": history_official.FOMC,
        "history_etf_orders": history_official.ORDERS,
    }
    return [
        dict(
            id=k,
            name=v[0],
            example_date=v[1],
            **({"available_dates": sorted(fixed[k])} if k in fixed else {}),
        )
        for k, v in SOURCES.items()
    ]


def guide(root):
    items = catalog()
    for n, item in enumerate(items, 1):
        print(f"{n}. {item['name']} ({item['id']})，示例 {item['example_date']}")
    pick = input("选择历史来源（输入编号，回车取消）：").strip()
    if not pick:
        return {"cancelled": True}
    if not pick.isascii() or not pick.isdigit() or not 1 <= int(pick) <= len(items):
        raise ValueError("请输入列表中的编号")
    item = items[int(pick) - 1]
    if "available_dates" in item:
        print("可选日期：" + ", ".join(item["available_dates"]))
    day = input("输入过去日期 YYYY-MM-DD（回车取消）：").strip()
    if not day:
        return {"cancelled": True}
    if input(f"下载 {item['name']} {day} 到 {root}？[y/N] ").strip().lower() != "y":
        return {"cancelled": True}
    return download(root, item["id"], day)


def arguments(groups):
    p = groups.add_parser(
        "history", help="下载历史数据：交互选来源和日期，或 list/download/read"
    )
    actions = p.add_subparsers(dest="action")
    actions.add_parser("list", help="offline source IDs and example dates")
    for action, desc in [
        ("download", "fetch and save one selected day"),
        ("read", "read a saved day without network"),
    ]:
        cmd = actions.add_parser(action, help=desc)
        cmd.add_argument("source", choices=SOURCES)
        cmd.add_argument("day", metavar="YYYY-MM-DD")


def run(root, args):
    if args.action == "list":
        return catalog()
    if args.action is None:
        return guide(root)
    return (download if args.action == "download" else read_day)(
        root, args.source, args.day
    )
