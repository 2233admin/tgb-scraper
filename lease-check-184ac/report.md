# 过期领取归还验证
在 B 已接手同一页且尚未到期时，当前 worker 的 `give_back` 没有释放 B 的领取。`worker.py:76–82` 换发 token；`:86–92` 归还时按 board、page 和原 token 更新。失效 token 不匹配。

TLC 2.19 使用 Lease.cfg 对两个输入作单 worker 广度优先搜索，各生成 5 个不同状态。Lease.log 无错误。Mutant.log 报 `Invariant Protected is violated`。最短反例（4 次转换，括号内为 owner、eligible）：start(none,T) → ClaimA(A,F) → Expire(A,T) → ReclaimB(B,F) → ReturnA(B,T)。只有末状态能违反 Protected，前面四步不可跳过。状态图见同目录 DOT。

SQLite 用独立新库运行从项目源码抽取的 Claim、claim 和 give_back；对照只在归还 SQL 中去掉 token 条件。A 在 1000 领取，B 在 1900 接手，归还前后时钟均为 1900。元组依次为 token 是否属于 B、retry_after、是否可重领。原始日志 sqlite.log：
```
Lease page 1 before (1, 2800.0, 0) after (1, 2800.0, 0) rows 0
Mutant page 1 before (1, 2800.0, 0) after (1, 0.0, 1) rows 1
```
仅验证该次归还的领取资格，不覆盖抓取、发布或整个 worker 调度。未连接正式数据库。

XAR-243 原始记录 `F:/projects/tgb-scraper/.git/pstack/tgb-listing-recovery-XAR-243.tsv:8` 指出失败日志不能承诺「已退回」：过期令牌不能释放另一个进程重领的页。本次在新库中观测到的 0 行更新解释了这一限制。
