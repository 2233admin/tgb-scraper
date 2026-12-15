# 08: TGB empty→dead 单测修复

**What to build:** `test_empty_or_failed_source_still_becomes_inactive[empty]` 在 `quiet_skip` 语义下重新变绿：要么测试按“第 5 轮被静默跳过”改期望，要么 `mark` 在静默轮也计空轮；改动方与 01 号票同文件，先等 01 落地。

**Blocked by:** 01 TGB 日期兜底 hunk 拆分提交。

**Status:** ready-for-agent

- [ ] `test_news_health.py` 全过（含 error 参数化用例）
- [ ] quiet_skip 的“最多连跳 2 轮”语义不受影响

## 执行（2026-12-05）

- 改断言不变量：loop-until-dead（cap 15）+ dead 后不再抓；`a7e1dbc` 推 `tmp/test-dead-invariant`。
- 回归 7 过 0 挂（含 error 参数）。测试文件此前无人动过，无需拆分。
