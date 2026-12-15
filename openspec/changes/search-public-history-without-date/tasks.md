- [x] Audit all eleven IDs: see `installed-evidence.json` for each prompt, source URL, scope, sample record, date, observation time and request count.
- [x] Route verified no-date queries without a workspace archive; retain explicit offline, local search, prior-quarter and exact-day acquisition behavior. Empty workspace stayed empty after the online canary.
- [x] Clean a17 wheel: opt-in `tests/smoke_undated.py --live` returned `cold-start evidence: 11/11`. Actual interactive stock-name question also succeeded. Full suite: 1189 passed, 2 skipped, 215 subtests passed. Distribution boundary: 71 source files, 73 sdist, 55 wheel; wheel SHA-256 `b79ec7d46d1ed76b33eeb313ee9f253dfafca38a02da795ecc795ba1d040106d`.

The report endpoints ignored keyword parameters: title filtering is explicitly first page only. Native publisher searches, bounded rolling windows, and reviewed collections are not interchangeable; a valid scoped zero is not an archive-wide negative.

### a19 数据解析体检
- [x] `test_parser_health.py`: 8 个无日期入口 × 命中、合法无匹配、异常响应。只替换 HTTP，断言公开问答的结果字段、标识、日期、计数、出处与工作区无写入。另测 GLD 限显和新闻联播同页整期链接集合。修前两条新增缺陷用例均失败。
- [x] 在空环境安装 a19。`tests/smoke_undated.py --live` 返回 `cold-start evidence: 11/11`；见 `installed-evidence-a19.json`。GLD 匹配 21 条，显示 20 条；CCTV 返回栏目页所列的 1 期整期。两期节目漏链是在 HTML 回放中复现，非线上漏采结论。
- [x] `python -B -X utf8 -m pytest -q`：1216 passed, 2 skipped, 215 subtests passed。`verify_dist.py` 核对 71/73/55 个导出、sdist、wheel 文件。wheel SHA-256 `131d214e9596e02eb76f2432b2d9747e5d159f94caa627987e5422757f963743`。仅本地构建，未发布。

维护说明：本机没有 `_standards/repo-standard.md`、`_standards/kit/` 或项目级 `AGENTS.md`；本次扩展既有变更，未声明符合缺失模板。
