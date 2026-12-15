# 06: port 死源规则设计（对标 TGB mark/quiet）

**What to build:** 给 port 定死源规则：连续多少天 0 新行判 dead、死了多久放一次探针、探针命中/不命中各回什么状态；输出阈值与状态机文字结论，不写代码。

**Blocked by:** None (can start immediately).

**Status:** ready-for-agent

- [ ] 阈值（连续空轮数、探针间隔）有数字

## 设计（2026-12-05，对标 TGB mark/quiet，已验证）

- 状态位：复用 port `data/health.json`，键扩到全源，值 `{last, empty, fail, state}`（ok/probe/dead），与 TGB 同形。
- 判死：连续 5 轮空或失败（`empty>=5`）→ `dead`；失败单计 `fail` 供展示，不单独判死。
- 探针：`dead` 且距 `last` 超 6 小时才跑一次，否则整轮跳过；`--source` 单跑显式绕过（与 TGB 一致，方便人工验证）。
- 稳态跳过：连续 3 轮零新行 → 最多连跳 2 轮（port 全量目前靠手跑，跳过阈值先与 TGB 取齐，跑出数据再调）。
- 首批落袋：marketwatch-pulse（停在 2024-10）、quantified-strategies（403），规则一上即 dead。
- 实现位置：port `news.py` main 循环入口（仿 TGB 1156-1171），`mark()` 直抄语义；`--reset` 已存在，不用动。

- [ ] 状态转换（ok/probe/dead）无歧义，可直接照着实现

## 落地核查（2026-12-05）

- port 的 `mark()`/6 小时探针/dead 跳过与 TGB 语义一致，已存在，无需新写。
- quiet skip 明确不移植：那是另一作者在 TGB 的半成品（单测还挂着），等它落地转绿再议。
- 本次只做数据层：`health.json` 落袋两条 dead 记录；回归 13 过。
