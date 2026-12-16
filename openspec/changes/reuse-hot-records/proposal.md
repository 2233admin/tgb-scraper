## Why
热任务已有字段配置、批次回执、去重和分板存储，但清洗依赖整个采集进程。离线查询不能复用现有热任务分片。不含交易日参数的任务也在加载行情依赖。

## What Changes
抽出纯行映射；按任务 fields 选择内容、互动、行情、持仓字段。新增 hot 快照入口，复用已有本地搜索与过滤，按条件统计全量命中而非当前页。

## Capabilities
### New Capabilities
- hot-records: Read retained hot shards by job, offline.

## Impact
保持已有 JSON、摘要键、Parquet、HTTP 和调度行为。只在显式索引命令写私有快照。无新服务和生产依赖。
