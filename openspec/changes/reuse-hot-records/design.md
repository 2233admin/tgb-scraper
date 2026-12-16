## Reuse inventory
TGB 32d61842bb1d：现有 16 项任务均可用字段表映射。按已经声明的字段组合，不要求用户再维护包名或第二份注册表。

| 环节 | 复用与解耦 |
|---|---|
| 任务与获取 | crawler_jobs.load_jobs 和 Registry.reload 读配置；opencli_run 负责会话，_acquire_records 先留 acquisition_cache 批次。不得拿一行去重结果冒充原始批次。 |
| 清洗 | 将 extract_records、pick 系列、normalize_date、build_rows 从热服务移到独立映射模块。news_temporal.publication 仅按有依据的时区执行；scope 在去重键内，与上游身份分开。 |
| 保存 | 延用 observe_rows、save_rows。按 board、scope 与任务指定键产生的 code 在分片内去重。原始回执及首次发现日志不变。 |
| 查询 | record_market.parquet_rows 仅投影选定分片，record_store.replace 原子替换同一任务，query 复用 SQLite/FTS 和时间过滤。数据根目录由调用者指定，不运行其中的代码或命令。 |
| 分析 | 按已过滤的快照统计数量和日期覆盖。requirement_ledger.hot_rows 负责批次覆盖，不代表内容数；openalice_hot_bars 只对具备原生契约的 OHLC 生效，不从收盘价补造开高低。 |
| 不适合直接搬入 | news_alignment 是候选对齐；weather_index 是主题投影；news_decision 是时点冻结。它们不能替代热任务身份判断。SSoT 用于前置条件和轨迹设计，不在运行时导入。 |

运行环境只有 TGB 和 tdxcli 源码；后者提供行情与日历，不应成为纯文本清洗依赖。不复制外部独立项目的浏览器、交易或问答模块。
