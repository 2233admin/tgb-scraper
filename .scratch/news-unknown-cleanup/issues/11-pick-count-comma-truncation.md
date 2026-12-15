# 11: pick_count 逗号截断（盲评抓到的真 bug，已审定）

**What to build:** 修 `hot_crawler.py:pick_count` 的逗号截断：`"1,234"` 被 `re.match(r"([0-9.]+)\s*([万亿]?)")` 只匹配到 `"1"`，返回 1 而不是 1234（对照：同文件 `pick_number` 先做 `text.replace(",", "")`）。

**Blocked by:** None (can start immediately).

**Status:** done (2026-12-06, verified 33 passed: test_hot_crawler.py 20 + test_pick_number_write_jobs.py 12 + frozen replay 1)

- [x] `"1,234"` → 1234（与 `pick_number` 一致，先 strip 逗号再匹配）——`hot_crawler.py:164` 加 `.replace(",", "")`
- [x] 现有 `test_hot_crawler.py::test_pick_count_reads_numbers_and_written_counts` 全绿（含 `"1.2万"` → 12000）
- [x] 新增回归用例 `test_pick_count_strips_thousands_commas`（`"1,234"`、`"1,234,567"`）；大数字与现有行为锁定 covered
- [x] 冻结回归集 `eval_freeze_hotcrawler.json`：无需更新（freeze 里无 pick_count 用例；build_rows 冻结用例未走 pick_count 分支；frozen replay 1 passed）

## 不在本单范围

k/M 后缀、`5000+`、`-`、`N/A` 等输入的当前行为（截断/塌缩）保持不变，语义决策见 #12。本单只动逗号。

## 来源

2026-12-06 blind-spots 盲评 B 臂发现；pstack-review 独立审计确认逗号项属实，同时指出原 ticket 把 k/M/+ 笼统写成"塌缩成 0"是错的（实际 `1.2k`→1、`3M`→3、`5000+`→5000，只有真正非数字才回 0）——已按审计结论拆分。
