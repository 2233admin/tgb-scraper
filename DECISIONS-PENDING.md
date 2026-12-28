# DECISIONS-PENDING

需要人拍板的事项。已拍板并落地的事项在此保留决策记录；未拍板事项继续保持冻结，不擅自变更口径或重跑历史数据。

## D1 重复 RSS 订阅（已解决：选项 B + 实查核正）

- 实查现状：`sources.json` 中 `rss-cnbc-markets` (`id=102`) 与 `rss-cnbc-economy` (`id=20910258`) 当前字面 `feedUrl` 已不同；而 `cn-nbs-release` 与 `cn-zgtj` 共享同一 `feedUrl` (`https://www.stats.gov.cn/sj/zxfb/rss.xml`)。
- 落地实现：保留全部现有 `source id` 与 `seen` 归属不变，在 `news.py` 中新增单轮线程安全的 `RssFeedCache`（single-flight 按 `feedUrl` 去重抓取，失败不污染缓存），共享同一 `feedUrl` 的源每轮只发一次 HTTP GET。

## D2 原始新闻月份分区与行内日期不一致（已解决：仅修新数据，历史按 D6 冻结）

- 落地实现：在 `news.py` 中新增 `news_month_bucket()` 与 `partition_rows_by_month()`，严格按行内 `created_at` 字面前缀 `YYYY-MM`（校验 `01..12`，绝不对无时区字符串发明时区）拆桶落盘，覆盖：
  - `news.py`（版本化 `publish_versioned_news` 逐桶崩溃安全落盘、`recover_versioned_news` 补读 `created_at`、普通非版本化落盘路径）
  - `jin10/backfill.py`（`ingest` 按行分月写桶并返回 `parts`）
  - `jin10/mcp_poll.py`（`publish` 按行分月写桶并按桶绑定 `flash_followup.enqueue` 的 `part` 路径）
- 历史处理：遵照 D6，不重分区历史生产档案。

## D3 行情窗口 `market_data.END = "2026-11-29"` 冻结（已解决：动态滚动截止 + 可复现覆盖）

- 落地实现：`finance/market_data.py` 改为 `END: str | None = None`，新增 `resolve_end(end)`（优先级：显式参数 > 模块覆盖 `END` > 环境变量 `MARKET_DATA_END` > 北京时间 UTC+8 今日），移除 `_fred_frame`/`futures`/`etf`/`fx` 内的硬编码 `20261129`/`20261231` 截断，`load_prices` 采用非破坏性缓存上限合并，并在 `social/index.py`、`social/backtest.py`、`finance/market_links.py`、`scripts/rotation_report.py` 透传 `--end`/`--refresh`。
- 历史回填脚本（`backfill/news_deep.py`、`backfill/official_2026.py`）保持不动。

## D4 公告正文不在预处理管线里（已解决）

- 落地实现：
  - `pdfx/text.py` 保留原始 `created_at` 与 `uid` 并按行内月份分桶，新增 `cn-cninfo-latest` 至 `BOARDS`，继续落盘至 `data/parquet/board=news`。
  - `backfill/cninfo.py` 明确使用北京时间（UTC+8）换算 `announcementTime`。
  - `nmd_runtime/prepare.py` 纳入 `cn-cninfo-latest`、识别 `board=news` 下的 `source == "pdf"` 正文行、以规范化公告 ID（`canonical_cninfo_id`）去重并优先保留全文 PDF 行、保留 `url`、将 `uid` 证券代码写入 `assets`、计算 `content_sha256`，并加入 `root.is_dir()` 与确定性排序保护。

## D5 覆盖统计口径（待拍板）

本轮只核了具体站点的可达性与解析契约，没有统计"全站正文覆盖率"这类总量指标。
是否需要一份可复算的覆盖率统计（分母怎么定义），仍待拍板。

## D6 历史回填与生产上线（待拍板）

均未做。本轮只交付代码与分支，不部署、不重写历史数据。

## D7 推算时间戳标记与 PIT 隔离（已解决）

- 落地实现：
  - `hot/crawler.py` 与 `2233admin/hot-crawler` 同步升级为 29 列 `HOT_SCHEMA`，新增 `timestamp_inferred: bool`；由 `date_hint`（如小红书 OpenCLI `published_at`）或 `date_in_url` 推算的 `created_at` 一律标记 `timestamp_inferred=True`，而 `source_at` 保持 `None`（并兼容读取 23/28 列历史 Parquet）。
  - `ontology/contract.sql` 在 `observation` 表新增 `timestamp_inferred INTEGER NOT NULL DEFAULT 0 CHECK (timestamp_inferred IN (0, 1))`；`ontology/as_of.sql` 与 `nmd_runtime/knowledge.py` 过滤 `AND o.timestamp_inferred = 0`（并自动迁移旧库），确保推算时间戳观测绝不进入时点（PIT）查询视图。

## D8 `cn-ccporg` 候选 id 冲突与分类表重复键（已解决：保留已登记源，重命名候选）

- 落地实现：
  - 保留 `sources.json` 中已登记的 `cn-ccporg`（中国注册会计师协会，`https://www.cicpa.org.cn/`）以维持历史连续性。
  - 将 `config/candidates/candidates_thinktank.json` 中阻塞候选（`https://ccporg.org/`）重命名为 `cn-ccporg-officials`。
  - 删除 `catalog/classification.json` 中被覆盖的重复键 `"统计发布"`。
