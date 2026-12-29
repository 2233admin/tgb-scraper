import ael
import ael.impl
import ael.ref

# ───────────────────────────── Intent ─────────────────────────────

ael.Requirement("source_registry_sync") {
    title = "Generated source registry"
    statement = "The source catalog is generated from sources.json and crawlers.json, never hand-edited."
    description = "gen_sources.py renders the catalog; `gen_sources.py --check` fails when the committed catalog drifts from the two registries."
}

ael.Requirement("offline_hot_query") {
    title = "Offline hot-task query"
    statement = "Operators query indexed hot snapshots without starting collection, updates or logins."
    description = "`index` builds an index from local shards; `query` and `summary` only project snapshots that already exist."
}

ael.Requirement("distributable_runtime") {
    title = "Distributable runtime"
    statement = "The nmd_runtime package ships as an installable product with a command-line entry."
    description = "release_tooling builds, verifies and smoke-tests the distributable; nmd_runtime.cli and pipeline_cli are its entry points."
}

ael.Requirement("unattended_history_backfill") {
    title = "Unattended history backfill"
    statement = "Operators backfill and replay historical news and market material without supervision."
    description = "history_* and backfill_* entry scripts stage, queue and resume long downloads; *_job scripts are the schedulable wrappers."
}

ael.Requirement("governed_news_sources") {
    title = "Governed news sources"
    statement = "Each news source is registered once and collected through its declared kind and selector."
    description = "news.py routes rss/json_list/web_list/x_search/opencli/cdp sources from sources.json plus the EXTRA families it declares."
}

# Mirrored from ssot/requirements.md so one spec names the contract.
ael.Requirement("ssot_timestamp_honesty") {
    title = "Timestamp honesty"
    statement = "A publication time is generated only when the source has a proven timezone."
    description = "SSOT REQ-1: otherwise only the raw acquisition time is kept."
}

ael.Requirement("ssot_article_single_write") {
    title = "Article single write"
    statement = "At most one record is persisted per article across repeated acquisitions."
    description = "SSOT REQ-2: a duplicate arrival never creates a second record."
}

ael.Requirement("ssot_browser_endpoint") {
    title = "Registered browser endpoint"
    statement = "Browser-based collection uses the registered endpoint or fails explicitly."
    description = "SSOT REQ-3: an unregistered browser path is a capability gap, never a silent temporary browser."
}

# ─────────────────────────── Constraints ──────────────────────────

ael.Constraint("flat_script_layout") {
    title = "Flat script layout"
    statement = "Root entry scripts stay flat because several entries share scrape.py and browser_fetch.py."
    rationale = "Moving them into subdirectories would add import and startup-path configuration for every shared entry point."
    category = "platform"
    scope = [ref.component("news_collection")]
}

ael.Constraint("license_boundaries") {
    title = "License boundaries"
    statement = "Project code stays Apache-2.0 while bundled upstream material keeps its own license."
    description = "The OpenAlice feeds under .tools keep their AGPL license and are not committed; LICENSE covers this repository."
    category = "policy"
    scope = [ref.component("release_tooling"), ref.component("market_data")]
}

# ─────────────────────────── Invariants ───────────────────────────

ael.Invariant("unique_source_ids") {
    title = "Unique source ids"
    statement = "Every registered news source id is globally unique across the registry."
    category = "consistency"
    scope = [ref.component("source_registry")]
}

ael.Invariant("rows_are_dedup_keys") {
    title = "Rows are dedup keys"
    statement = "Hot task row counts remain deduplicated keys, never independent news events."
    category = "consistency"
    scope = [ref.component("hot_crawler")]
}

ael.Invariant("single_field_mapping") {
    title = "Single field mapping"
    statement = "A hot task snapshot projects only the fields its task configuration declares."
    category = "consistency"
    scope = [ref.component("hot_crawler")]
}

# ─────────────────────────── Reasoning ───────────────────────────

ael.Decision("keep_flat_entries") {
    title = "Keep entry scripts flat"
    statement = "Entry scripts remain in the repository root to avoid packaging shared modules twice."
    rationale = "scrape.py and browser_fetch.py are shared by many entries; a flat root keeps imports working without install steps."
    governs = [ref.component("news_collection")]
    rejected_alternatives = {subdirectories = "Every entry would need import-path configuration and a second copy of shared modules."}
}

ael.Decision("catalog_is_generated") {
    title = "Generate the source catalog"
    statement = "The catalog is rendered from the registries instead of being edited by hand."
    rationale = "One generator plus a --check mode keeps the catalog and registries from drifting apart."
    governs = [ref.component("source_registry")]
    rejected_alternatives = {hand_edit = "Two hand-maintained lists would drift silently."}
}

ael.Decision("rust_data_separate") {
    title = "Rust data packages stay separate"
    statement = "Rust feed and data binaries live in their own cargo workspace under rust-data."
    rationale = "Python collectors can invoke them without bundling a Rust toolchain into the Python runtime."
    governs = [ref.component("rust_feed")]
}

ael.Decision("ssot_stays_authority") {
    title = "SSOT stays the contract authority"
    statement = "SSOT keeps the executable contracts while AEL maps architecture and behavior."
    rationale = "ssot/contract/*.vdmsl and ssot/behavior/*.qnt are already machine-checked; copying them into AEL would create two sources of truth."
    governs = [ref.component("news_collection")]
    rejected_alternatives = {move_all_to_ael = "Would discard SSOT's Quint checks and duplicate the same rules in two languages."}
}

# ────────────────────────── Architecture ──────────────────────────

ael.Component("news_collection") {
    title = "News collection"
    statement = "Fetches configured news sources and writes normalized parquet records."
    uses = [ael.Use(ref.component("jin10_wire")) { purpose = "Polls the Jin10 wire during collection" }]
    satisfies = [ref.requirement("governed_news_sources"), ref.requirement("ssot_timestamp_honesty"), ref.requirement("ssot_article_single_write"), ref.requirement("ssot_browser_endpoint")]
}

ael.Component("jin10_wire") {
    title = "Jin10 wire"
    statement = "Polls, backfills and reconciles the Jin10 news wire."
}

ael.Component("hot_crawler") {
    title = "Hot crawler"
    statement = "Collects hot-list tasks and indexes their interaction and market metrics."
    satisfies = [ref.requirement("offline_hot_query")]
    preserves = [ref.invariant("rows_are_dedup_keys"), ref.invariant("single_field_mapping")]
}

ael.Component("market_data") {
    title = "Market data"
    statement = "Collects market quotes, holdings and finance material from external venues."
}

ael.Component("social_media") {
    title = "Social media"
    statement = "Searches and indexes Xiaohongshu, Douyin and other social sources."
}

ael.Component("history_backfill") {
    title = "History backfill"
    statement = "Backfills and replays historical news and market material in resumable jobs."
    satisfies = [ref.requirement("unattended_history_backfill")]
}

ael.Component("filings") {
    title = "Filings"
    statement = "Archives SEC and CNINFO filings and extracts their PDF text."
}

ael.Component("training_export") {
    title = "Training export"
    statement = "Measures corpus coverage and exports training-ready datasets."
}

ael.Component("source_registry") {
    title = "Source registry"
    statement = "Owns the news and crawler registries and the generated source catalog."
    satisfies = [ref.requirement("source_registry_sync")]
    preserves = [ref.invariant("unique_source_ids")]
}

ael.Component("operator_tools") {
    title = "Operator tools"
    statement = "Provides operator setup, credentials, sampling and repair helpers."
    description = "Ad-hoc operator and maintenance scripts that do not belong to a collector."
}

ael.Component("nmd_runtime") {
    title = "nmd runtime"
    statement = "Packages the reusable collection pipeline, storage and CLI for distribution."
    uses = [
        ael.Use(ref.component("hot_crawler")) { purpose = "Reuses hot task semantics and series export" },
        ael.Use(ref.component("news_collection")) { purpose = "Reuses news organization helpers" },
    ]
    satisfies = [ref.requirement("distributable_runtime")]
}

ael.Component("rust_feed") {
    title = "Rust feed"
    statement = "Builds Rust data packages for feed parsing and hot-series export."
}

ael.Component("release_tooling") {
    title = "Release tooling"
    statement = "Bundles, verifies and smoke-tests the distributable runtime."
}

ael.Component("dev_tools") {
    title = "Developer tools"
    statement = "Records semantic freezes and replays them for review."
}

ael.Component("opencli_adapters") {
    title = "OpenCLI adapters"
    statement = "Adapts Eastmoney and Sina Finance sites to the OpenCLI registry."
}

ael.Component("news_roll_data") {
    title = "News-roll data"
    statement = "Pulls domestic news-roll material and generates its QA dataset."
}

# ───────────────────────────── Behavior ───────────────────────────

ael.Interface("hot_panel_api") {
    title = "Hot panel HTTP API"
    statement = "Serves job definitions, stored rows and health over loopback HTTP."
    mechanism = "api"
    compatibility = "v1 JSON endpoints; additive changes only"
}

ael.Operation(ref.component("hot_crawler"), "serve_panel") {
    title = "Serve hot panel"
    statement = "Serves the panel API on 127.0.0.1 until interrupted."
    description = "GET /api/v1/jobs lists definitions, GET /api/v1/rows?board=&limit= reads the store, GET /api/v1/health reports readiness, and POST /api/v1/run?id= runs one job. Unknown paths return 404; a failed run returns 502."
    interface = ref.interface("hot_panel_api")
    effects = ["io"]
    errors = {"unknown_job": "The requested job id is not in the registry.", "run_failed": "The job raised; the error is reported and the server keeps serving."}
}

# ──────────────────────────── Bindings ────────────────────────────

impl.Bind(ref.component("news_collection")) {
    owns = [
        impl.glob("news.py"),
        impl.glob("newsroom/news_*.py"),
        impl.glob("news_*.py"),
        impl.glob("scrape.py"),
        impl.glob("browser_fetch.py"),
        impl.glob("relay_news.py"),
        impl.glob("prepare.py"),
        impl.glob("split.py"),
        impl.glob("dedup.py"),
        impl.glob("span.py"),
        impl.glob("cursor.py"),
        impl.glob("worker.py"),
        impl.glob("run4.py"),
        impl.glob("label_news.py"),
        impl.glob("flash_followup.py"),
        impl.glob("flash_source_lookup.py"),
        impl.glob("opencli_run.py"),
    ]
}

impl.Bind(ref.component("jin10_wire")) {
    owns = [impl.glob("jin10_*.py"), impl.glob("wait_first_jin10_filing.py")]
}

impl.Bind(ref.component("hot_crawler")) {
    owns = [
        impl.glob("hot_*.py"),
        impl.glob("heat.py"),
        impl.glob("export_worldmonitor_hot.py"),
        impl.glob("rotation_report.py"),
    ]
}

impl.Bind(ref.component("market_data")) {
    owns = [
        impl.glob("market_*.py"),
        impl.glob("finance_*.py"),
        impl.glob("holdings_clean.py"),
        impl.glob("weather_index.py"),
        impl.glob("openalice_feeds.py"),
        impl.glob("openalice_hot_bars.py"),
    ]
}

impl.Bind(ref.component("social_media")) {
    owns = [
        impl.glob("social_*.py"),
        impl.glob("xhs_*.py"),
        impl.glob("dy_*.py"),
        impl.glob("scripts/dy_search_kaze.cjs"),
        impl.glob("inventory_douyin.py"),
        impl.glob("compare_douyin_cli.py"),
    ]
}

impl.Bind(ref.component("history_backfill")) {
    owns = [
        impl.glob("history_*.py"),
        impl.glob("backfill_*.py"),
        impl.glob("gelonghui_backfill.py"),
        impl.glob("wikinews_archive.py"),
        impl.glob("cn_news_history.py"),
        impl.glob("cn_news_status.py"),
        impl.glob("cctv_news.py"),
        impl.glob("feed_pit.py"),
    ]
}

impl.Bind(ref.component("filings")) {
    owns = [
        impl.glob("sec_archive.py"),
        impl.glob("sec_filing.py"),
        impl.glob("cninfo_*.py"),
        impl.glob("pdf_text.py"),
        impl.glob("pdf_urls.py"),
        impl.glob("flash_filing.py"),
    ]
}

impl.Bind(ref.component("training_export")) {
    owns = [impl.glob("training_*.py"), impl.glob("corpus_report.py"), impl.glob("export_hf.py")]
}

impl.Bind(ref.component("source_registry")) {
    owns = [
        impl.glob("gen_sources.py"),
        impl.glob("source_maintenance.py"),
        impl.glob("purge_dead.py"),
        impl.glob("purge_empty.py"),
    ]
}

impl.Bind(ref.component("operator_tools")) {
    owns = [
        impl.glob("acquisition_cache.py"),
        impl.glob("balance.py"),
        impl.glob("cookie_pump.py"),
        impl.glob("crawler_jobs.py"),
        impl.glob("dead.py"),
        impl.glob("expand.py"),
        impl.glob("find_future.py"),
        impl.glob("hunt.py"),
        impl.glob("local_news_search.py"),
        impl.glob("local_search_archives.py"),
        impl.glob("names.py"),
        impl.glob("operator_*.py"),
        impl.glob("product_check.py"),
        impl.glob("requirement_ledger.py"),
        impl.glob("sample.py"),
        impl.glob("selftest.py"),
        impl.glob("status.py"),
        impl.glob("national_team.py"),
        impl.glob("tdx_news_*.py"),
        impl.glob("verify.py"),
    ]
}

impl.Bind(ref.component("nmd_runtime")) {
    owns = [impl.glob("nmd_runtime/**")]
}

impl.Bind(ref.component("rust_feed")) {
    owns = [impl.glob("rust-data/**")]
}

impl.Bind(ref.component("release_tooling")) {
    owns = [impl.glob("release_tooling/**")]
}

impl.Bind(ref.component("dev_tools")) {
    owns = [impl.glob("tools/**")]
}

impl.Bind(ref.component("opencli_adapters")) {
    owns = [impl.glob("opencli-adapters/**")]
}

impl.Bind(ref.component("news_roll_data")) {
    owns = [impl.glob("data/news-roll/**")]
}
