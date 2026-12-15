# 03: toutiao 401 未知行处置

**What to build:** 按 02 号票的决策执行：401 行标题里无时间、回填命中率为 0，要么删行要么保留滚动；执行完当日 toutiao 不再贡献 unknown。

**Blocked by:** 02 死源写入方调查（toutiao 整点还在写新行）。

**Status:** ready-for-agent


## 调查结论（2026-12-05，已验证）

- 新行已修：`useObservedAt` 上线后，18:35 整轮 30 行全落日期分区。
- 老 401 行回填此路不通：tgb parquet schema 无 `observed_at` 列（列名：code/url/board/title/floor/uid/author/created_at/text/n_img/source），无源可抄。
- 备选（不建议）：URL 里 `hot_board_impr_id` 嵌了 `20261205001758` 式时间戳，可解析但只对老行有用、新行永远走不到，属一次性 hack。
- 建议：老行保留（诚实 unknown），或整文件删（需拍板，删是不可逆的）。
- [ ] 有 principal 的删/留签字（删是不可逆操作）

## 执行（2026-12-05，主干已批删）

- 14 个整文件全 unknown 的旧 part 文件已移入回收站（可恢复），18:35 新文件（30 行全带日期）保留。
- 复查：toutiao total=30 undated=0。
- [ ] 当日 unknown 里 toutiao 计数归零且不再新增
