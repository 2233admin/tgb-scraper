# 01: TGB 日期兜底 hunk 拆分提交

**What to build:** 把已验证的 4 个日期兜底改动（AM/PM、MMM-DD-YY、URL 日期三档、相对时间、GBK 编码项）独立成一个提交，里面不含他人的 `quiet_skip` 半成品；提交后回归保持 6 过、同 1 个已知挂。

**Blocked by:** None (can start immediately).

**Status:** ready-for-agent


## 落地记录

 - 已提交 `5ff9f87`（review/tgb-local-master-catchup 分支，本地，未推）：仅含 4 个日期 hunk + stockstar `encoding: gbk`；他人 `quiet_skip` 半成品留在工作区未动。
- 回归：6 过 + 同 1 个已知挂（他人部分）。
 - 已推远端侧分支 `tmp/tgb-date-fallback`（review 主线同期进了别人的 #13/#14，不直接合，自己开 PR 走评审）。


## 合入（2026-12-05）

- 4 个侧分支在隔离工作区合入 `tmp/news-merge-all`，回归 29 过 0 挂，已快进到 `review/tgb-local-master-catchup`（ef1df5c..d1ab3d6）。
- [ ] 提交 diff 里只有日期兜底 hunk + stockstar 的 `encoding` 配置
- [ ] 回归：`test_news_health.py` 6 passed，唯一失败仍是已知的 empty→dead 用例
