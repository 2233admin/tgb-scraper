"""Export reviewed tool source into a NEW directory outside the operational checkout."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from collector_inventory import build_inventory
from export_collectors import export as export_documents
from export_sec import export as export_sec
from public_boundary import checked_tree

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MODULES = (
    "__init__ __main__ api_setup article_news cli credentials crawler_jobs current_docs filing_docs flash_news history_evidence "
    "china_news web3 theme theme_business theme_identity theme_source article_evidence global_issuers global_articles "
    "structured struct_cffex struct_cftc struct_filing official_events "
    "key_index latest_news news_archive openalice_feeds pdf_reader policy_docs receipts research_docs "
    "history_download history_market history_official history_press "
    "finance_research finance_dialog sec_quarters sec_discussion "
    "history_search saved_dialog wire_dialog day_dialog "
    "undated_dialog undated_market undated_official undated_paper undated_broadcast "
    "local_records record_store record_press record_corpus record_market provider_sample "
    "screen_rules screen_sources sec_archive source_catalog us_screen venue_quotes"
).split()


def copy(source, target):
    if source.resolve(strict=True) != source or not source.is_file():
        raise ValueError(f"expected an ordinary file: {source.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as f:
        f.write(source.read_bytes())


def release_inventory():
    catalog = build_inventory()
    rss = json.loads((HERE / "public_rss_sources.json").read_bytes())
    for row in catalog["entries"]:
        group, key = row["group"], row["id"]
        shipped = (
            "rss"
            if group == "news" and key in rss
            else "official-history"
            if group == "python" and key in {"history_fomc_2018", "history_etf_orders"}
            else "sec"
            if group == "python" and key == "sec_filing"
            else None
        )
        row["distribution"] = (
            "collectors/" + shipped
            if shipped
            else "external script; bridge supplied"
            if group == "openalice"
            else "inventory only"
        )
        if group == "news" and key in {"cn-chinanews-finance", "cn-wallstreetcn-live"}:
            row["distribution"] = "installed CLI: news latest " + (
                "article" if key == "cn-chinanews-finance" else "flash"
            )
        if group == "news" and key in {"cn-cninfo-latest", "cn-gov-policy"}:
            row["distribution"] = "installed CLI: documents latest " + (
                "policy" if key == "cn-gov-policy" else "announcement"
            )
    return catalog


def registered_bytes(catalog):
    rows = [
        [r["group"], r["id"], r["market"], r["dependencies"]]
        for r in catalog["entries"]
        if r["distribution"] == "inventory only"
    ]
    return (json.dumps(rows, ensure_ascii=False, separators=(",", ":")) + "\n").encode(
        "utf8"
    )


def export(destination):
    target = destination.absolute()
    parent = target.parent.resolve(strict=True)
    if (
        target.name in ("", ".", "..")
        or parent == ROOT
        or ROOT in parent.parents
        or target.exists()
    ):
        raise ValueError("choose a new directory outside the operational checkout")
    with TemporaryDirectory(dir=parent, prefix="nmd-stage-") as temporary:
        stage = Path(temporary) / "source"
        stage.mkdir()
        for name in MODULES:
            copy(
                ROOT / "nmd_runtime" / (name + ".py"),
                stage / "src/news_and_market_data" / (name + ".py"),
            )
        for name in (
            "pyproject.toml",
            "README.md",
            "LICENSE",
            "NOTICE",
            "pdf-requirements.lock",
        ):
            copy(HERE / "templates" / name, stage / name)
        copy(HERE / "templates/make_demo.py", stage / "examples/make_demo.py")
        copy(HERE / "smoke_install.py", stage / "tests/smoke_install.py")
        copy(HERE / "smoke_undated.py", stage / "tests/smoke_undated.py")
        collectors = stage / "collectors"
        collectors.mkdir()
        export_documents(collectors / "official-history")
        export_sec(collectors / "sec")
        for name in ("public_rss.py", "public_rss_sources.json", "test_public_rss.py"):
            copy(HERE / name, collectors / "rss" / name)
        copy(HERE / "templates/COLLECTORS.md", collectors / "README.md")
        catalog = release_inventory()
        (stage / "collector-inventory.json").write_text(
            json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
            encoding="utf8",
            newline="\n",
        )
        registered = ROOT / "nmd_runtime/registered.json"
        if registered.read_bytes() != registered_bytes(catalog):
            raise ValueError(
                "registered.json differs from release inventory; regenerate its inventory-only projection"
            )
        copy(registered, stage / "src/news_and_market_data/registered.json")
        for _ in checked_tree(stage):
            pass
        stage.rename(parent / target.name)
    return parent / target.name


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("destination", type=Path)
    try:
        print(export(p.parse_args().destination))
    except (OSError, ValueError) as err:
        p.exit(1, f"Export failed: {err}\n")
