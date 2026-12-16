## Why
按板块打弱标签无法区分同一来源的传闻、计划披露和推广；智能清洗必须保留每次观察，不能改写原文和计数。

## What Changes
新增显式调用的批内语义标注。只发送已授权文本与临时编号，使用 FuturePPO 的 GLM 初筛和 Grok 独立判断，保留本地证据校验与分歧状态。

## Capabilities
### New Capabilities
- hot-semantics: Bounded offline-input semantic enrichment without rewriting receipts.

## Impact
仅数据接口和测试。不会自动读取数据库、写生产文件、启动后台采集、访问 OMP 的密钥存储或切换系统代理。
