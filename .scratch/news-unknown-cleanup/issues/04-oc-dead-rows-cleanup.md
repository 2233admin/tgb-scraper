# 04: coingecko 等 oc 死源行与 health 残留清理

**What to build:** 注册表已无但 health.json 还在跟踪的 oc 源（coingecko 三件套、ths-hotrank、hackernews-top 等）不再参与探针轮询；已有未知行按“删/留”处置，与 toutiao 同口径。

**Blocked by:** None (can start immediately).

**Status:** ready-for-agent


## 执行（2026-12-05，主干已批 A 方案）

- 3 个 coingecko 快照源开 `useObservedAt`（`f6e2a16`，推 `tmp/coingecko-observed-at`）；单跑新行全落日期。
- 老 28 行：14+1+8 个整文件全 unknown，已移入回收站（可恢复），新文件保留。
- hackernews-top/ths-hotrank 未动（另案）。
- [ ] 探针轮询不再命中已删注册表 ID（health 残留不同时复活它们）
- [ ] oc 死源未知行清零或明确保留理由
