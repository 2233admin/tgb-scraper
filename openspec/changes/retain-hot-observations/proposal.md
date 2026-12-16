## Why
按 code 合并的热快照不能还原每次观察，缺失计数也可能变成 0。

## What Changes
从已校验的原始回执生成独立的、不可覆盖的序列，以采集时间读取。保留原始回执和现有快照。

## Capabilities
### New Capabilities
- hot-observations: Offline, typed observation history.

## Impact
仅数据接口。无界面、网络请求、调度或历史库迁移。
