"""Private, explicitly prepared SQLite snapshots. Queries never open the source archive."""

from contextlib import closing
from datetime import date, datetime, timezone
import json
from pathlib import Path
import re
import sqlite3

DIRECTORY = Path("data/record-index-v1")
APP_ID = 0x4E4D4438
SCHEMA = (
    "CREATE TABLE scopes(selector TEXT PRIMARY KEY, source_root TEXT NOT NULL, indexed_at TEXT NOT NULL, rows INTEGER NOT NULL)",
    "CREATE TABLE records(selector TEXT NOT NULL,key TEXT NOT NULL,day TEXT NOT NULL,label TEXT NOT NULL,payload TEXT NOT NULL, UNIQUE(selector,key))",
    "CREATE INDEX by_key ON records(key,selector)",
    "CREATE INDEX by_day ON records(day DESC,key,selector)",
    "CREATE INDEX by_label ON records(label,day DESC,key,selector)",
    "CREATE INDEX by_scope_day ON records(selector,day DESC,key)",
    "CREATE VIRTUAL TABLE search USING fts5(terms,content='',contentless_delete=1)",
)
CJK = re.compile(r"([\u3400-\u9fff\uf900-\ufaff])")
SEARCH_FIELDS = (
    "title",
    "headline",
    "name",
    "text",
    "body",
    "summary",
    "content",
    "excerpt",
    "keywords",
    "topics",
    "terms",
    "tags",
    "description",
    "material",
    "source",
    "symbol",
)


def index_path(root, dataset):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", dataset):
        raise ValueError("invalid dataset name")
    path = root.resolve() / DIRECTORY / (dataset + ".sqlite3")
    if path.resolve() != path:
        raise ValueError("index path must not cross links")
    return path


def opened(path, write=False):
    if not write and not path.is_file():
        raise FileNotFoundError("no prepared snapshot; run data index for this dataset")
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(
        path.as_uri() + ("?mode=rwc" if write else "?mode=ro"), uri=True, timeout=30
    )
    db.row_factory = sqlite3.Row
    try:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        db.execute("PRAGMA trusted_schema=OFF")
        app = db.execute("PRAGMA application_id").fetchone()[0]
        if (
            write
            and not app
            and not db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone()
        ):
            for sql in SCHEMA:
                db.execute(sql)
            db.execute(f"PRAGMA application_id={APP_ID}")
            db.commit()
            db.execute("BEGIN IMMEDIATE")
        elif app != APP_ID:
            raise ValueError("unexpected snapshot schema")
        return db
    except BaseException:
        db.close()
        raise


def _day(value):
    if date.fromisoformat(value).isoformat() != value:
        raise ValueError("expected YYYY-MM-DD")
    return value


def _terms(key, label, data):
    values = [key, label]
    values.extend(
        doc["text"]
        for doc in data.get("documents", ())
        if isinstance(doc, dict) and isinstance(doc.get("text"), str)
    )
    for field in SEARCH_FIELDS:
        v = data.get(field)
        if isinstance(v, str):
            values.append(v)
        elif isinstance(v, list):
            values.extend(s for s in v if isinstance(s, str))
    return CJK.sub(r" \1 ", " ".join(values))


def replace(root, dataset, selector, source_root, rows):
    selector = selector or ""
    with closing(opened(index_path(root, dataset), True)) as db, db:
        db.execute(
            "DELETE FROM search WHERE rowid IN (SELECT rowid FROM records WHERE selector=?)",
            (selector,),
        )
        db.execute("DELETE FROM records WHERE selector=?", (selector,))
        count = 0
        for key, day, label, data in rows:
            if (
                not isinstance(key, str)
                or not key
                or not isinstance(label, str)
                or not isinstance(data, dict)
            ):
                raise ValueError("invalid record identity or payload")
            if day:
                _day(day)
            payload = json.dumps(
                data, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            )
            rid = db.execute(
                "INSERT INTO records VALUES(?,?,?,?,?)",
                (selector, key, day, label, payload),
            ).lastrowid
            db.execute(
                "INSERT INTO search(rowid,terms) VALUES(?,?)",
                (rid, _terms(key, label, data)),
            )
            count += 1
        when = datetime.now(timezone.utc).isoformat()
        db.execute(
            "INSERT OR REPLACE INTO scopes VALUES(?,?,?,?)",
            (selector, str(source_root), when, count),
        )
    return dict(
        dataset=dataset,
        selector=selector,
        source_root=str(source_root),
        indexed_at=when,
        rows=count,
    )


def _scopes(db, selector):
    sql = "SELECT selector,source_root,indexed_at,rows FROM scopes"
    return [
        dict(row)
        for row in db.execute(
            sql + " ORDER BY selector"
            if selector is None
            else sql + " WHERE selector=?",
            () if selector is None else (selector,),
        )
    ]


def list_scopes(root, dataset):
    path = index_path(root, dataset)
    if not path.exists():
        return []
    with closing(opened(path)) as db:
        return _scopes(db, None)


def query(
    root,
    dataset,
    *,
    selector=None,
    key=None,
    label=None,
    since=None,
    until=None,
    words=None,
    limit=10,
    offset=0,
    summary=False,
):
    if not 1 <= limit <= 100 or not 0 <= offset < 2**63:
        raise ValueError("limit must be 1..100 and offset a nonnegative SQLite integer")
    if since and until and since > until:
        raise ValueError("since must not exceed until")
    clauses, args = [], []
    for predicate, value in [
        ("selector=?", selector),
        ("key=?", key),
        ("label=?", label),
        ("day>=?", since),
        ("day<=?", until),
    ]:
        if value is not None:
            clauses.append(predicate)
            args.append(_day(value) if predicate.startswith("day") else value)
    if until and not since:
        clauses.append("day<>''")
    if words is not None:
        if not words.strip() or len(words) > 200 or not any(c.isalnum() for c in words):
            raise ValueError(
                "words must contain searchable text (maximum 200 characters)"
            )
        clauses.append("rowid IN (SELECT rowid FROM search WHERE search MATCH ?)")
        args.append('"' + CJK.sub(r" \1 ", words).replace('"', '""') + '"')
    sql = " FROM records"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    with closing(opened(index_path(root, dataset))) as db:
        scopes = _scopes(db, selector)
        if not scopes:
            raise ValueError("scope not prepared; run data index")
        if summary:
            groups = db.execute(
                "SELECT selector,label,count(*) AS rows,sum(day='') AS undated,"
                "min(nullif(day,'')) AS first_day,max(nullif(day,'')) AS last_day"
                + sql + " GROUP BY selector,label ORDER BY selector,label", args,
            )
            return dict(dataset=dataset, snapshots=scopes, groups=[dict(row) for row in groups])
        page = db.execute(
            "SELECT selector,key,day,label,payload" + sql + " ORDER BY day DESC,key,selector LIMIT ? OFFSET ?",
            (*args, limit + 1, offset),
        ).fetchall()
    return dict(
        dataset=dataset,
        snapshots=scopes,
        records=[
            dict(selector=s, key=k, day=d, label=l, data=json.loads(p))
            for s, k, d, l, p in page[:limit]
        ],
        next_offset=offset + limit if len(page) > limit else None,
    )
