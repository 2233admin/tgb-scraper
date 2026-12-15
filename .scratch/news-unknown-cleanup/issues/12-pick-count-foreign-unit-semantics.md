# 12: pick_count 外文单位语义决策（k/M/+/-/N/A）

**What to build:** 定 `hot_crawler.py:pick_count` 对非万/亿后缀输入的语义，再实现。现状（已核对代码）：`1.2k`→1、`3M`→3、`5000+`→5000（截断，非 0）；真正非数字（`-`、`N/A`、空）→0。k/M 在中文语料里罕见，万/亿才是正道。

**Blocked by:** None (can start immediately). 需先拍板下面二选一。

**Status:** ready-for-agent（一旦决策落定）

- [ ] 二选一并写进注释：(A) 不支持 k/M：显式拒绝（返回 0 并计数一次 `unparseable_counter` 供监控），(B) 支持：k=1000、M=1e6（大小写不敏感？`w` 别名？需定）、组合 case（`1,234万`、空格、`+/-` 前缀）一并定
- [ ] 无论选 A/B：`5000+` 这类当前碰巧正确的解析在变更前后保持一致（回归锁死）
- [ ] 现有 `test_hot_crawler.py` 相关用例全绿

## 来源

从 #11 拆出（pstack-review 审计结论：原 ticket 把"要么支持要么拒绝"写成二选一却没拍板，verifier 无法判定 pass/fail）。
