# 01: 稳态源限速复访

**What to build:** 连续零新行但抓取成功的源，列表照常每轮抓（新鲜度不丢），整轮耗时降到只剩列表抓取；版本链源永不跳过。

**Blocked by:** None (can start immediately).

**Status:** ready-for-agent

- [ ] 最大延迟上限有文档并有测试锁住（突发新闻最多漏几轮说得清）
- [ ] MICROSOFT 这类版本链源永不跳过，有测试证明
- [ ] 稳态轮整轮时间有前后数字，记 decision.tsv 一行
