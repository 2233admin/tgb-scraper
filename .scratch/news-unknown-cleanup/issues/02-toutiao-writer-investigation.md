# 02: 死源写入方调查（toutiao 整点还在写新行）

**What to build:** 查清注册表外 toutiao 源是谁在整点写入 parquet（定时任务、另一个工作区、残留脚本三选一），留决策记录：删写入、补注册、还是断掉。

**Blocked by:** None (can start immediately).

**Status:** ready-for-agent

- [ ] 明确写入方的进程/任务/配置证据
- [ ] 给出删/补/断三选一的决策建议
