## Design
按任务及批次定位，行序号保留同批重复值。复用 receipts.replay、hot_rows 字段路径与 news_temporal.publication；历史映射由调用方提供并留指纹。用 Arrow IPC 在 Python 和 Rust 之间传递带空值的列，避免逐行 JSON 再解析。复用锁文件内的 arrow-ipc 版本和 feed-core 的原子 Parquet 写入，不替换已有服务。

空批次和失败批次只有回执，不伪造帖子。另一个批次即使内容摘要相同也保留。指标缺失、无效、真实零分开。观测窗口不是交易可用时间；当前只接受有时区的采集时刻。旧数据仅有合并快照时不可反推缺失点。
