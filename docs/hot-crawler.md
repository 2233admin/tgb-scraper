# 热爬虫：作业类型、结果和落盘

`hot_crawler.py` 读取 `crawlers.json`，执行 OpenCLI 命令并按板写 Parquet。命令和 HTTP 服务共用执行路径。`--store` 可将输出定向到隔离目录；省略时仍写 `data/hot`。

## 作业类型

- `market` 表示日行情。作业必须映射源日期与收盘价；收盘价须为有限正数。成交量可以为零或缺失（Parquet `null`）；有值时须是有限非负数。坏行不参加合并。键以板、关键词和交易日为范围，同日的合法更正覆盖前值。
- `post` 表示帖子。只有映射到有效源日期的记录才写入 `source_at`；`created_at` 仍按作业配置生成，不能用来证明发帖时间。小红书搜索映射 `published_at`；未提供来源日期的小红书推荐流和抖音搜索只能留作采样，不能进入社交回测。
- `snapshot` 是默认类型，包括新闻、公告、股东、资金流、榜单和话题。即使有源日期也不计为社交发帖。历史 Parquet 缺 `kind` 或 `source_at` 的行不参与社交回测；回测只读，不补写旧文件。

## 运行结果

每个关键词有 `success`（有可用行）、`empty`（非行情作业确认返回空列表）或 `failed`。`errors` 列出失败，市场空列表报 `MissingMarketData`；坏 JSON、错误结构、上游报错和非空结果全坏也报失败。`rejected` 统计非空结果中被丢弃的记录。一条坏结果不阻断后续关键词。

`status` 为 `success`、`empty`、`partial` 或 `failed`。当有关键词完成但也有失败或拒收时返回 `partial`，并保留可用行；整个作业全失败时 CLI 退出 1、HTTP 返回 502。`--run-all` 输出每个作业状态，仅当没有作业或全部失败时退出 1。

## 文件和价格缓存

板目录下的 `rows.lock` 是稳定的跨进程锁。写入者持锁读取旧文件、合并行并原子替换 `rows.parquet`；不得清理仍可能被写入者使用的锁文件。没有可用行时不写文件。写入或发布失败时旧文件不变，其他板不共用锁。

只有 argv 含 `{last_trading_day}` 的作业读价格缓存。`load_prices(refresh=True)` 按资产和日期合并有限值；失败、空表、缺列或坏记录均不能清空已有历史。利率和利差允许零及负值，与股票日行情的收盘价约束不同。

离线复验：`python -B -m pytest -p no:cacheprovider -q test_hot_crawler.py test_market_data.py test_social_backtest.py`。测试替换外部传输，实际执行 CLI、环回 HTTP、两个独立进程和临时 Parquet。
