"""Search local news evidence, without polling a source or opening a result URL."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
from html import unescape

FLASH_BREAK = re.compile(r"<br\s*/?>", re.I)
FLASH_STYLE = re.compile(r"</?(?:b|span)\b[^>]*>", re.I)


def _display_title(source, title):
    if source == "news:jin10-flash" and "<" in title:
        visible = FLASH_STYLE.sub("", FLASH_BREAK.sub(" ", title))
        if visible != title:
            return unescape(visible).strip()
    return title


import pyarrow.parquet as pq
from newsroom.material import Form, Material

DATA = Path(__file__).resolve().parent.parent / "data"
NEAR = 32
COLUMNS = (
    "board",
    "code",
    "url",
    "title",
    "text",
    "author",
    "created_at",
    "published_at",
    "published_at_precision",
    "published_timezone",
    "timestamp_provenance",
    "first_seen_at",
    "body_complete",
)
CALENDAR_PATTERN = "staging/jin10-calendar/part-*.parquet"
CALENDAR_COLUMNS = (
    "upstream_id",
    "jin10_calendar",
    "observed_at",
    "raw_sha256",
    "history_ref",
    "receipt_status",
    "important",
)


class Query:
    """A literal query; a four-Han-character topic also matches two nearby pairs."""

    def __init__(self, phrase):
        self.phrase = phrase.strip().casefold()
        self.terms = self.phrase.split()
        if not self.terms:
            raise ValueError("query must not be empty")
        self.near = None
        if re.fullmatch(r"[\u3400-\u9fff]{4}", self.phrase):
            a, b = self.phrase[:2], self.phrase[2:]
            gap = rf"[^。！？；\n]{{0,{NEAR}}}?"
            self.near = re.compile(f"{a}{gap}{b}|{b}{gap}{a}")

    def match(self, text):
        value = text.casefold()
        start = value.find(self.phrase)
        if start >= 0:
            return "literal", (start, start + len(self.phrase))
        if self.near and (found := self.near.search(value)):
            return "near", found.span()
        if len(self.terms) > 1:
            positions = [value.find(t) for t in self.terms]
            if min(positions) >= 0:
                return "all_terms", (
                    min(positions),
                    max(p + len(t) for p, t in zip(positions, self.terms)),
                )
        return None


def cited_urls(data, queries):
    """Follow only explicit links on a matching numbered/bulleted reader-edition item."""
    citations = {phrase: {} for phrase in queries}
    for path in sorted((data / "daily").glob("*.md")):
        if "ops" in path.stem or not path.stem.startswith(
            ("morning-news-", "news-update-")
        ):
            continue
        for number, line in enumerate(
            path.read_text(encoding="utf-8-sig").splitlines(), 1
        ):
            if not re.match(r"^(?:\d+\.|-)\s+", line):
                continue
            links = re.findall(r"\[[^\]]*\]\((https?://[^\s)]+)\)", line)
            plain = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line).replace("**", "")
            for phrase, q in queries.items():
                found = q.match(plain)
                if found:
                    for url in links:
                        citations[phrase].setdefault(url, []).append(
                            {
                                "locator": f"{path.relative_to(data).as_posix()}#line1={number}",
                                "snippet": _excerpt(plain, found[1]),
                            }
                        )
    return citations


def parquet_rows(data):
    registry = data.parent / "crawlers.json"
    hot_ids = (
        {j["board"]: j["id"] for j in json.loads(registry.read_bytes())["jobs"]}
        if registry.is_file()
        else {}
    )
    for pattern in (
        "parquet/board=news/**/*.parquet",
        "hot/*/rows.parquet",
        "staging/news-deep/**/*.parquet",
        "staging/official-2026/official-2026-clean.parquet",
        CALENDAR_PATTERN,
    ):
        for path in sorted(data.glob(pattern)):
            relative = path.relative_to(data).as_posix()
            with pq.ParquetFile(path) as part:
                fields = (
                    (*COLUMNS, *CALENDAR_COLUMNS)
                    if pattern == CALENDAR_PATTERN
                    else COLUMNS
                )
                cols = [c for c in fields if c in part.schema_arrow.names]
                if not {"title", "board"} <= set(cols):
                    raise ValueError(
                        f"{relative}: missing article identity or title column"
                    )
                offset = 0
                for batch in part.iter_batches(columns=cols):
                    for i, row in enumerate(batch.to_pylist(), offset):
                        if pattern == CALENDAR_PATTERN:
                            row.update(
                                material=Form.REFERENCE,
                                revision=row["code"],
                                item_key="id:" + row["upstream_id"],
                            )
                        board = row["board"] or "unknown"
                        source = (
                            ("hot:" + hot_ids.get(board, board))
                            if pattern.startswith("hot/")
                            else "news:" + board
                        )
                        yield source, f"{relative}#row0={i}", row
                    offset += len(batch)


def _excerpt(text, span):
    a, b = span
    left, right = max(0, a - 38), min(len(text), b + 64)
    if b - a > 130:
        return text[left : a + 45] + " … " + text[b - 45 : right]
    return text[left:right].strip()


def _time_key(hit):
    try:
        stamp = datetime.fromisoformat(hit["published_at"])
        if stamp.tzinfo is not None:
            return 0, stamp.astimezone(timezone.utc).isoformat()
    except (ValueError, TypeError):
        pass
    return (1, str(hit["published_at"])) if hit["published_at"] else (2, "")


def read_version(data, locator, version):
    """Reopen an enumerated occurrence, never a caller-selected path or URL."""
    from history.local_search_archives import iter_archives
    from itertools import chain

    for source, loc, row in chain(iter_archives(data), parquet_rows(data)):
        if loc != locator:
            continue
        m = Material.from_row(source, loc, row)
        title, text = row.get("title") or "", row.get("text") or ""
        credit = row.get("attribution") or row.get("author") or None
        if m.version(title, text, credit) != version:
            raise ValueError("material version mismatch")
        if (status := m.read_status()) != "readable_locally":
            raise ValueError(status)
        return dict(
            source=source,
            item=m.item,
            revision=m.revision,
            material=m.form,
            title=title,
            url=row.get("url"),
            text=text,
            attribution=credit,
            use_status=m.use,
            rights_url=m.rights_url,
            locator=locator,
            material_version=version,
        )
    raise ValueError("material locator not found")


def search_many(data, phrases, *, limit=None, order="relevance", body=None):
    from itertools import chain
    from history.local_search_archives import iter_archives

    queries = {p: Query(p) for p in phrases}
    if body not in (None, Form.FULL, Form.ARCHIVE):
        raise ValueError("unknown body representation")
    citations = cited_urls(data, queries) if not body else {}
    groups = {p: {} for p in queries}
    scanned = 0
    for source, locator, row in chain(parquet_rows(data), iter_archives(data)):
        scanned += 1
        title, text = str(row.get("title") or ""), str(row.get("text") or "")
        display_title = _display_title(source, title)
        for phrase, q in queries.items():
            cited_by = citations.get(phrase, {}).get(row.get("url"), [])
            fields = (
                (("text", text),)
                if body
                else (("title", display_title), ("text", text))
            )
            if not body and row.get("jin10_news_id") and q.phrase == str(
                row["jin10_news_id"]
            ).casefold():
                fields = (("jin10_news_id", str(row["jin10_news_id"])),)
            elif (
                not body
                and row.get("jin10_calendar")
                and q.phrase == row["upstream_id"]
            ):
                fields = (("upstream_id", row["upstream_id"]),)
            for field, value in fields:
                found = q.match(value)
                if body and found and found[0] != "literal":
                    found = None
                if found:
                    break
            else:
                if not cited_by:
                    continue
                field, value = "linked_reference", display_title or text
                found = "citation", (0, min(len(value), 70))
            match, span = found
            code, url = row.get("code"), row.get("url")
            m = Material.from_row(source, locator, row)
            if body and (m.form != body or m.read_status() != "readable_locally"):
                continue
            material = m.form
            pub, precision = row.get("published_at"), row.get("published_at_precision")
            credit = row.get("attribution") or row.get("author") or None
            legacy = row.get("created_at") or None
            key = (
                source,
                str(code or ""),
                url or "",
                title,
                text,
                pub,
                precision,
                row.get("edition_date"),
                material,
                credit,
                legacy,
                row.get("published_timezone"),
                row.get("timestamp_provenance"),
            )
            key += (m.revision, m.use, m.rights_url, m.basis, row.get("item_key"))
            if row.get("jin10_news_id") and row.get("sha256"):
                key += (row["sha256"],)
            if not (code or url):
                key += (locator,)
            if key not in groups[phrase]:
                groups[phrase][key] = dict(
                    source=source,
                    code=code,
                    url=url,
                    title=display_title,
                    material=material,
                    attribution=credit,
                    published_at=pub,
                    published_at_precision=precision,
                    edition_date=row.get("edition_date"),
                    legacy_created_at=legacy,
                    matched_field=field,
                    match=match,
                    snippet=_excerpt(value, span),
                    cited_by=cited_by,
                    published_timezone=row.get("published_timezone"),
                    timestamp_provenance=row.get("timestamp_provenance"),
                    use_status=row.get("use_status"),
                    rights_url=row.get("rights_url"),
                    observations=[],
                )
                if row.get("edition_month"):
                    groups[phrase][key]["edition_month"] = row["edition_month"]
                groups[phrase][key].update(
                    revision=m.revision,
                    read_status=m.read_status(),
                    evidence_basis=m.basis,
                )
                if row.get("jin10_news_id"):
                    groups[phrase][key].update(
                        jin10_news_id=row["jin10_news_id"],
                        jin10_body_class=row.get("jin10_body_class"),
                    )
                if row.get("jin10_calendar"):
                    groups[phrase][key].update(
                        upstream_id=row["upstream_id"],
                        important=row["important"],
                        calendar=json.loads(row["jin10_calendar"]),
                    )
            version = m.version(title, text, credit)
            if row.get("jin10_news_id") and row.get("sha256"):
                version = hashlib.sha256(
                    (version + row["sha256"]).encode()
                ).hexdigest()
            groups[phrase][key]["observations"].append(
                dict(
                    locator=locator,
                    item=m.item,
                    material_version=version,
                    first_seen_at=row.get("first_seen_at"),
                    observed_at=row.get("observed_at"),
                )
            )
            if row.get("jin10_news_id"):
                groups[phrase][key]["observations"][-1].update(
                    {
                        k: row[k]
                        for k in ("receipt_id", "sha256", "jin10_body_class")
                        if k in row
                    }
                )
            if row.get("jin10_calendar"):
                groups[phrase][key]["observations"][-1].update(
                    {k: row[k] for k in ("history_ref", "raw_sha256", "receipt_status")}
                )
    results = []
    for phrase, entries in groups.items():
        hits = list(entries.values())

        def sort_key(hit):
            score = (
                {
                    "upstream_id": 0,
                    "jin10_news_id": 0,
                    "title": 0,
                    "text": 1,
                    "linked_reference": 2,
                }[hit["matched_field"]],
                hit["match"] != "literal",
            )
            return (
                (_time_key(hit), score)
                if order == "published"
                else (score, _time_key(hit))
            ) + (hit["source"], str(hit["code"]), hit["title"])

        hits.sort(key=sort_key)
        results.append(
            dict(
                query=phrase,
                scanned=scanned,
                matching_rows=sum(len(h["observations"]) for h in hits),
                count=len(hits),
                by_source=dict(sorted(Counter(h["source"] for h in hits).items())),
                hits=hits[:limit],
            )
        )
    return results


def search(data, phrase, **kwargs):
    return search_many(data, [phrase], **kwargs)[0]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "topics",
        nargs="*",
        help="each argument is a topic; quote space-separated search terms",
    )
    parser.add_argument(
        "--body",
        choices=[Form.FULL, Form.ARCHIVE],
        help="match a literal phrase only in this retained representation",
    )
    parser.add_argument(
        "--read-version",
        nargs=2,
        metavar=("LOCATOR", "MATERIAL_VERSION"),
        help="reopen the exact hit for local use",
    )
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument(
        "--limit", type=int, default=10, help="display limit per topic; 0 returns all"
    )
    parser.add_argument(
        "--order", choices=["relevance", "published"], default="relevance"
    )
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--output", type=Path, help="save results as UTF-8 JSON to a new file"
    )
    args = parser.parse_args()
    if args.limit < 0 or not args.data.is_dir():
        parser.error("expected a local data directory and non-negative limit")
    if args.read_version:
        if args.topics or args.body or args.output:
            parser.error("--read-version is a separate operation")
        try:
            print(
                json.dumps(
                    read_version(args.data, *args.read_version), ensure_ascii=False
                )
            )
        except ValueError as exc:
            parser.exit(1, f"{exc}\n")
        raise SystemExit(0)
    if not args.topics:
        parser.error("provide topics or --read-version")
    result = search_many(
        args.data,
        args.topics,
        limit=args.limit or None,
        order=args.order,
        body=args.body,
    )
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(result, out, ensure_ascii=False, indent=2, default=str)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, default=str))
    else:
        for r in result:
            print(
                f"{r['query']}: {r['matching_rows']} matching rows, {r['count']} distinct source/versions"
            )
            for h in r["hits"][:3] if args.output else r["hits"]:
                o = h["observations"][0]
                print(
                    f"  {h['source']} [{h['material']}/{h['match']}] {h['published_at'] or '发布时间未知'} {h['snippet']}\n    {h['url'] or h['code']} | {o['locator']}"
                )
                print(f"    {h['read_status']} | {o['material_version']}")
