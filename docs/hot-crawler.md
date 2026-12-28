# 热爬虫：作业类型、结果和落盘

`hot/crawler.py` 读取 `crawlers.json`，执行 OpenCLI 命令并按板写 Parquet。命令和 HTTP 服务共用执行路径。`--store` 可将输出定向到隔离目录；省略时仍写 `data/hot`。

## 作业类型

- `market` 表示日行情。作业必须映射源日期与收盘价；收盘价须为有限正数。坏行不参加合并。键以板、关键词和交易日为范围；合法同日更正可以更新价格而保留已知成交量。初次未知量为 Parquet `null`，显式零会更新旧值。没有类型标记的旧零可能是历史缺失占位，不将它继承为有效零。
- `post` 表示帖子。只有映射到有效来源日期的记录才写入 `source_at`。OpenCLI 2.0.2 小红书搜索的 `published_at` 由笔记 ID 推算，只以 `date_hint` 映射到 `created_at` 并标记 `timestamp_inferred=true`，不算来源时间；经 `date_in_url` 推算的时间同样标记 `timestamp_inferred=true`。没有可核实发帖时间的内容留作采样，不进回测或本体 `as_of` 视图。
- `snapshot` 是默认类型，包括新闻、公告、股东、资金流、榜单和话题。即使有源日期也不计为社交发帖。历史 Parquet 缺 `kind` 或 `source_at` 的行不参与社交回测；回测只读，不补写旧文件。

股东观测以证券、报告期、排名为键；龙虎榜以交易日、证券代码、入榜理由为键。两者缺可验证日期或键字段时拒收。OpenCLI 2.0.2 省略龙虎榜 `--date` 时按北京时间回看 30 天、交易日倒序、最多 100 条；作业不再用回测缓存决定窗口，不承诺完整历史。遇到旧键，只替换同时符合旧哈希、证券范围和源日期的那一槽；龙虎榜还须匹配原理由。无法辨识的旧行保留；已经覆盖的历史、同槽并列股东以及同股同日同理由但上游未给独立标识的明细，不保证可区分或恢复。

## 运行结果

每个关键词有 `success`（有可用行）、`empty`（非行情作业确认返回空列表）或 `failed`。`errors` 列出失败，市场空列表报 `MissingMarketData`；坏 JSON、错误结构、上游报错和非空结果全坏也报失败。`rejected` 统计非空结果中被丢弃的记录。一条坏结果不阻断后续关键词。

`status` 为 `success`、`empty`、`partial` 或 `failed`。当有关键词完成但也有失败或拒收时返回 `partial`，并保留可用行；整个作业全失败时 CLI 退出 1、HTTP 返回 502。`--run-all` 输出每个作业状态，仅当没有作业或全部失败时退出 1。

## 文件和价格缓存

板目录下的 `rows.lock` 是稳定的跨进程锁。写入者持锁读取旧文件（自动兼容 23/28 列历史 Parquet 并补齐 29 列 `HOT_SCHEMA`）、合并行（`post` 作业保留既有非空 `source_at` 与互动计数）并原子替换 `rows.parquet`；每次落盘同时原子更新只读投影 `meta.json`（`hot-board/1`），供 `hot/crawler.py --projected`、`GET /api/v1/projected` 和 `hot/observation_catalog.py --store` 只读检索。不得清理仍可能被写入者使用的锁文件。没有可用行时不写文件。写入或发布失败时旧文件不变，其他板不共用锁。

## 配置分层与同步

公开作业以 `2233admin/hot-crawler/crawlers.json` 为单一真源，私有登录态作业（抖音、小红书）独立存放于 `config/hot_private_jobs.json`。根目录 `crawlers.json` 由 `python -B tools/sync_hot_jobs.py --sync` 合并生成，并用 `--check` 做零漂移校验。

只有 argv 含 `{last_trading_day}` 的自定义作业才读价格缓存。`load_prices(refresh=True)` 按资产和日期合并有限值；失败、空表、缺列或坏记录均不能清空已有历史。指数、股票价格等必须为正；只有利率、利差这类有符号的序列接受有限的零或负值。

离线复验：`python -B -m pytest -p no:cacheprovider -q tests/test_hot_crawler.py tests/test_market_data.py tests/test_social_backtest.py`。测试替换外部传输，实际执行 CLI、环回 HTTP、两个独立进程和临时 Parquet。
