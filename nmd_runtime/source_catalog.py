"""Discover shipped data capabilities; never execute the advertised commands."""

from collections import Counter
from contextlib import closing
from datetime import datetime
from importlib.metadata import PackageNotFoundError, version
import json
from pathlib import Path
import re
import sqlite3

from . import openalice_feeds
from .news_archive import NAMES
from .screen_sources import FIELDS, NQ, YF
from .us_screen import PATH, VENUE_FIELDS, watch_path
from .venue_quotes import PROVIDERS

MARKETS = ("a", "us", "jp", "kr", "hk", "crypto", "tw", "china", "global", "unknown", "unscoped")
TYPES = (
    "snapshot",
    "article",
    "flash",
    "announcement",
    "research",
    "policy",
    "bars",
    "options",
    "archive",
    "manifest",
    "rss",
    "news",
    "registration",
)


def capability(
    source, markets, kind, command, scope, *, fields=(), delivery="installed", **extra
):
    return dict(
        source=source,
        markets=markets.split(),
        type=kind,
        command=command,
        scope=scope,
        fields=list(fields),
        delivery=delivery,
        local_state="installed_entry",
        evidence="not_recorded",
        last_success_at=None,
        **extra,
    )


def capabilities():
    for venue, provider in PROVIDERS.items():
        yield capability(
            provider,
            venue,
            "snapshot",
            f"market refresh {venue} SYMBOL ...",
            "1–8 specified symbols",
            fields=VENUE_FIELDS[venue],
            read_command=f"market screen {venue} EXPRESSION",
            receipt_path=watch_path(venue).as_posix(),
            mode="download",
        )
    for source, command, scope, mode in [
        (NQ, "market refresh-us", "Nasdaq US-listed screener download", "download"),
        (
            YF,
            "market refresh-us --yahoo-file FILE",
            "authorized saved US Most Actives first page",
            "local_import",
        ),
    ]:
        yield capability(
            source,
            "us",
            "snapshot",
            command,
            scope,
            fields=FIELDS[source],
            receipt_path=PATH.as_posix(),
            mode=mode,
            read_command="market screen-us EXPRESSION",
        )
    for source, kind, selection in [
        ("cn-chinanews-finance", "article", "article"),
        ("cn-wallstreetcn-live", "flash", "flash"),
        ("cn-cninfo-latest", "announcement", "announcement"),
        ("eastmoney-industry", "research", "industry"),
        ("eastmoney-strategy", "research", "strategy"),
        ("cn-gov-policy", "policy", "policy"),
    ]:
        is_news = kind in ("article", "flash")
        command = (
            "news latest " + selection
            if is_news
            else "documents latest " + selection + " --text"
        )
        yield capability(
            source,
            "a china",
            kind,
            command,
            "one current mainland " + selection + " (not ticker-specific)",
            fields=("text", "published_at")
            if is_news
            else ("text", "status", "published_at"),
        )
    yield capability('cninfo-official-risk-events','a china','announcement',
                     'documents scan-risk --since YYYY-MM-DD --until YYYY-MM-DD',
                     'Bounded headline-index discovery and targeted risk/penalty/trading-status originals; no automatic full-market coverage',
                     fields=('source_id','code','source_date','published_at','published_precision','observed_at','raw_sha256','text','events'),
                     read_command='data query official-events --label CODE',targeted_command='documents sync-risk CODE --since YYYY-MM-DD --until YYYY-MM-DD')
    yield capability('gov-cn-meeting-statements','a china','policy',
                     'documents scan-policy','Meeting article links currently present on official gov.cn homepage',
                     fields=('source_id','published_at','published_precision','observed_at','text','events'),
                     read_command='data query official-events --label policy',targeted_command='documents sync-policy URL')
    for source,market,scope in [('jiuyangong','a china','Public article pages'),('apple-newsroom','us','Official Apple US articles'),('toyota-newsroom','jp','Official Toyota Japan articles'),('samsung-newsroom','kr','Official Samsung Korea articles')]:
        yield capability(source,market,'article','theme URL --model LOCAL_MODEL',scope,
                         fields=('article_id','body_sha256','issuer_registry','semantic','operating_statements','author_comparisons','business_expectations'),
                         prerequisites=['theme --refresh-issuers --market '+({'a china':'CN','us':'US','jp':'JP','kr':'KR'}[market]),'installed local Ollama model'],
                         read_command='theme URL --offline --model LOCAL_MODEL',raw_query='data query theme-articles')
    yield capability('web3-protocol-references', 'global crypto', 'registration', 'web3 sync',
                     'Independent Web3 references, publisher feeds and software releases; filter by kind/region',
                     fields=('kind', 'source', 'title', 'url', 'source_time', 'observed_at'), read_command='web3 search TERM')
    for topic, markets in [('finance', 'china'), ('crypto', 'china crypto')]:
        yield capability('cn-chinanews-headlines-' + topic, markets, 'news', 'news sync-china',
                         'mainland-related titles on bounded China News listings',
                         fields=('title', 'url', 'source_time', 'observed_at'),
                         read_command='news search-china ' + topic + ' [KEYWORD]')
    for source in NAMES:
        yield capability(
            source,
            "china" if source == "safe-qa" else "global",
            "archive",
            f"news read {source} KEY",
            "cached reference records by exact key",
            fields=("text", "locator", "captured_at"),
        )
    yield capability(
        "sec-archive",
        "us",
        "manifest",
        "filings manifest ACCESSION",
        "stored SEC filing manifest only",
        fields=("accession", "documents"),
    )
    for feed, market in [
        ("eastmoney", "a"),
        ("yfinance", "us"),
        ("twse", "tw"),
        ("deribit", "crypto"),
        ("fmp", "us"),
    ]:
        for kind in (
            ("bars", "options") if feed in ("deribit", "yfinance") else ("bars",)
        ):
            yield capability(
                feed,
                market,
                kind,
                "market feed " + feed,
                "OpenAlice Stdio JSON v1 "
                + ("getBars" if kind == "bars" else "getOptionChain"),
                delivery="external_bridge",
            )
    for source, markets, kind, command, scope in (
        (
            "sec_filing",
            "us",
            "announcement",
            "python collectors/sec/sec_filing.py --workspace DIR CIK",
            "one current 8-K and exhibits; requires SEC_USER_AGENT",
        ),
        (
            "history_fomc_2018",
            "us",
            "policy",
            "python collectors/official-history/collect.py fomc DATE",
            "reviewed 2018 statement dates only",
        ),
        (
            "history_etf_orders",
            "us",
            "policy",
            "python collectors/official-history/collect.py etf DATE",
            "reviewed ETF approval dates only",
        ),
        *(
            (
                src,
                m,
                "rss",
                "python collectors/rss/public_rss.py " + src,
                "one RSS list; no article body",
            )
            for src, m in [
                ("rss-fed-press", "us"),
                ("cn-nbs-release", "china"),
                ("cn-nbs-interpretation", "china"),
            ]
        ),
    ):
        yield capability(
            source, markets, kind, command, scope, delivery="source_distribution"
        )


def snapshot(root, row):
    path = root / row["receipt_path"]
    if not path.is_file():
        row["evidence"] = "absent"
        return
    try:
        # These databases are closed before atomic replacement; no WAL or sidecar writes.
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        ) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 65536)
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='receipt' AND type='table'"
            ).fetchone():
                raise ValueError("missing receipt")
            ((header,),) = db.execute("SELECT meta FROM receipt LIMIT 2").fetchall()
        meta = json.loads(header)
        source = meta["source"]
        broad = row["receipt_path"] == PATH.as_posix()
        if (broad and source not in (NQ, YF)) or meta.get("market") != (
            None if broad else row["markets"][0]
        ):
            raise ValueError("wrong scope")
        if source != row["source"]:
            if broad:
                row["evidence"] = "other_source"
                return
            raise ValueError("wrong provider")
        n, missing, stamp = meta["securities"], meta["missing"], meta["observed_at"]
        if (
            meta["acquisition"] != row["mode"]
            or meta["path"] != row["receipt_path"]
            or not re.fullmatch("[0-9a-f]{64}", meta["snapshot_id"])
            or type(n) is not int
            or n < 1
            or datetime.fromisoformat(stamp).utcoffset() is None
            or set(missing) != set(row["fields"])
            or any(type(k) is not int or not 0 <= k <= n for k in missing.values())
        ):
            raise ValueError("invalid snapshot receipt")
        row.update(
            evidence="local_receipt",
            snapshot_id=meta["snapshot_id"],
            last_success_at=stamp,
            securities=n,
            field_nonnull={f: n - missing[f] for f in row["fields"]},
        )
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, RecursionError):
        row["evidence"] = "invalid_receipt"


def inspect_local(root, row):
    if row["type"] == "snapshot":
        snapshot(root, row)
        if row["mode"] == "local_import":
            row["local_state"] = "requires_input_file"
    elif row["delivery"] == "source_distribution":
        row["local_state"] = "requires_unpacked_source"
    elif row["delivery"] == "external_bridge":
        needs = openalice_feeds.bridge_needs(
            row["source"], root=root / ".tools/openalice-01919e97"
        )
        if row["source"] == "fmp":
            row["credential_check"] = (
                "environment or saved credential required; vault not inspected"
            )
        row.update(
            local_state="missing_prerequisite"
            if needs
            else "bridge_present_version_unchecked",
            requires=needs,
        )
    elif row["type"] in ("announcement", "research"):
        try:
            installed = version("pypdf")
        except PackageNotFoundError:
            installed = None
        if installed != "7.3.1":
            row.update(
                local_state="missing_prerequisite",
                requires=["pypdf==7.3.1 for PDF full text"],
            )
    elif row["type"] in ("archive", "manifest"):
        target = root / "data/ops"
        present = (
            (target / "sec-filings").is_dir()
            if row["type"] == "manifest"
            else (target / f"body-cache-2018-{row['source']}" / "job.sqlite3").is_file()
        )
        row["local_state"] = "path_present_unverified" if present else "missing_archive"


def query(root, market=None, kind=None, *, include_registered=False):
    def matches(row):
        type_match = (
            kind is None
            or kind == row["type"]
            or (kind == "news" and row["type"] in ("article", "flash", "rss"))
        )
        return (market is None or market in row["markets"]) and type_match

    rows = []
    for row in capabilities():
        if matches(row):
            inspect_local(root, row)
            rows.append(row)
    if include_registered:
        records = json.loads(Path(__file__).with_name("registered.json").read_bytes())
        for group, source, region, deps in records:
            typ = "news" if group == "news" else "registration"
            row = capability(
                source,
                region,
                typ,
                None,
                "coarse inventory classification",
                delivery="inventory_only",
                group=group,
                requires=deps,
            )
            if matches(row):
                row["local_state"] = "not_shipped"
                rows.append(row)
    return dict(
        market=market,
        type=kind,
        live_checked=False,
        matched=len(rows),
        by_delivery=dict(Counter(r["delivery"] for r in rows)),
        sources=rows,
    )
