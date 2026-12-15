# 07: port 死源规则实现与验证

**What to build:** 按 06 号票的结论实现 dead 判定与探针跳过；marketwatch-pulse（停在 2024-10）与 quantified-strategies（403）首批落袋不再空跑。

**Blocked by:** 06 port 死源规则设计（对标 TGB mark/quiet）。

**Status:** ready-for-agent

- [ ] marketwatch-pulse、quantified-strategies 不再参与常规轮询（探针除外）
- [ ] 回归全过

## 执行（2026-12-05）

- 无需代码改动：规则引擎已存在。只在 `data/health.json` 落袋两条 dead 记录；回归 13 过。
- health.json 属运行时数据文件，不进 git。
