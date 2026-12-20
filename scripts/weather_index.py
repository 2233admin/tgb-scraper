"""Offline weather-topic index; one row per retained news/archive occurrence, not per weather event."""

import argparse
from collections import Counter
from datetime import date
from itertools import chain
import json
from pathlib import Path
import re

from history.local_news_search import DATA, parquet_rows
from history.local_search_archives import iter_archives
from newsroom.decision import _json_line, _publish, _sha

# Literal weather terms; grouping is for retrieval, not verification of the reported phenomenon.
TERMS = {
    "降雨洪涝": "暴雨 强降雨 特大暴雨 洪涝 城市内涝 短时强降水",
    "台风风暴": "台风 热带气旋 超强台风 强热带风暴 飓风",
    "寒潮冰雪": "寒潮 暴雪 冻雨 霜冻 雨雪冰冻 强冷空气",
    "高温干旱": "高温天气 高温预警 热浪 气象干旱 旱情",
    "强对流大风": "强对流 雷暴大风 龙卷风 冰雹 沙尘暴",
    "气候现象": "厄尔尼诺 拉尼娜",
    "天气服务": "天气预报 气象预警 中央气象台 气象灾害",
    "气象要素": "气温 降水量 降雨量 风速 气压 相对湿度",
}
LABEL = {term: group for group, words in TERMS.items() for term in words.split()}
PATTERN = re.compile("|".join(map(re.escape, sorted(LABEL, key=len, reverse=True))))


def project(source, locator, row):
    title, text = (str(row.get(k) or "") for k in ("title", "text"))
    words = sorted(set(PATTERN.findall(title + "\n" + text)))
    if not words:
        return None
    stamp = row.get("published_at")
    day = basis = None
    for field, value in (
        ("published_at", stamp),
        ("edition_date", row.get("edition_date")),
    ):
        if isinstance(value, str) and re.match(r"^\d{4}-\d{2}-\d{2}(?:[T ]|$)", value):
            try:
                day = date.fromisoformat(value[:10]).isoformat()
            except ValueError:
                continue
            basis = field
            break
    version = _sha(
        _json_line(
            [
                source,
                row.get("item_key") or row.get("url") or row.get("code") or locator,
                stamp,
                row.get("edition_date"),
                row.get("created_at"),
                title,
                text,
            ]
        )
    )
    return dict(
        source=source,
        locator=locator,
        url=row.get("url"),
        title=title[:160],
        version=version,
        day=day,
        day_basis=basis,
        published_at=stamp,
        observed_at=row.get("observed_at"),
        first_seen_at=row.get("first_seen_at"),
        terms=words,
        topics=sorted({LABEL[w] for w in words}),
        use_status=row.get("use_status"),
    )


def build(data=DATA):
    scanned = 0
    found = []
    for src, loc, row in chain(parquet_rows(data), iter_archives(data)):
        scanned += 1
        if result := project(src, loc, row):
            found.append(result)
    found.sort(key=lambda r: (r["source"], r["locator"], r["version"]))
    raw = b"".join(_json_line(r) for r in found)
    root = data / "ops/weather"
    digest = _sha(raw)
    name = "mentions-" + digest + ".jsonl"
    _publish(root / name, raw)
    days = [r["day"] for r in found if r["day_basis"] == "published_at"]
    counts = Counter(r["day_basis"] or "undated" for r in found)
    receipt = dict(
        format="weather-news-index/1",
        file=name,
        sha256=digest,
        scanned=scanned,
        rows=len(found),
        source_versions=len({r["version"] for r in found}),
        sources=len({r["source"] for r in found}),
        published_range=[min(days), max(days)] if days else [],
        day_basis=dict(counts),
        terms=TERMS,
        topic_occurrences=dict(Counter(t for r in found for t in r["topics"])),
        scope="Literal matches in local_news_search parquet_rows and iter_archives, any date. Includes references, hot lists and mentions. No weather observation, forecast cycle, warning issuance, training or PIT grant inferred.",
    )
    manifest = root / ("index-" + _sha(_json_line(receipt)) + ".json")
    _publish(manifest, _json_line(receipt))
    return manifest, receipt


def read_rows(path):
    path = Path(path)
    raw = path.read_bytes()
    meta = json.loads(raw)
    if (
        path.name != "index-" + _sha(raw) + ".json"
        or meta["format"] != "weather-news-index/1"
        or not re.fullmatch("[a-f0-9]{64}", meta["sha256"])
        or meta["file"] != "mentions-" + meta["sha256"] + ".jsonl"
    ):
        raise ValueError("invalid weather index manifest")
    raw = path.with_name(meta["file"]).read_bytes()
    if _sha(raw) != meta["sha256"] or len(raw.splitlines()) != meta["rows"]:
        raise ValueError("weather index data mismatch")
    for line in raw.splitlines():
        yield json.loads(line)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("build")
    q = sub.add_parser("query")
    q.add_argument("manifest", type=Path)
    q.add_argument("term", help="literal topic, term or title fragment")
    q.add_argument("--day", type=date.fromisoformat)
    q.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    if args.action == "build":
        path, receipt = build()
        print(path.relative_to(DATA.parent))
        print(json.dumps(receipt, ensure_ascii=False))
    else:
        if not args.term.strip() or args.limit < 1:
            parser.error("expected non-empty term and positive limit")
        hits = (
            r
            for r in read_rows(args.manifest)
            if (not args.day or r["day"] == str(args.day))
            and (
                args.term in r["title"]
                or args.term in r["terms"]
                or args.term in r["topics"]
            )
        )
        from itertools import islice

        for r in islice(hits, args.limit):
            print(json.dumps(r, ensure_ascii=False))
