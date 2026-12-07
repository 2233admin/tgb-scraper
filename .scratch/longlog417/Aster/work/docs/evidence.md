# 证据索引：这些检查究竟看得见什么？

矩阵各行的字母指向下表；路径从本文件出发，行号指所给历史版本，不指当前主干。读一个 `audit.*` 项时先看声明、量的对象，再看失败夹具，不要只搜到名字就算通过。

| 代号 | 去哪里复核 | 能支持的判断 / 不能支持的判断 |
|---|---|---|
| A | [执行器](../../../input/repo/skill/scripts/interaction-audit.cjs) 65–126、165–205、407–1803；[逐项判定表](../../../input/repo/skill/references/ui-craft-sources.md) 37–63 | 在声明的视口量真实几何、样式或命中。25 个代码中有需声明的范围；`not-declared` 不是通过，`not-applicable` 没有样本，`indeterminate` 不是合格。`state-contrast` 的 `notMeasured` 也不是证实达标。 |
| AF | [探针定义](../../../input/repo/tests/fixtures/ui-audit/probes.json)、[违规页](../../../input/repo/tests/fixtures/ui-audit/violating.html)、[对照页](../../../input/repo/tests/fixtures/ui-audit/clean.html)、[反馈入口样本](../../../input/repo/tests/fixtures/ui-audit/feedback-entry.html)、[断言](../../../input/repo/tests/interaction-audit.test.cjs) | 有可重放输入及断言，不等于本次运行了浏览器。可从 `state-room`、`feedback-entry`、`not-declared` 三个名字定位。 |
| M | [五个纯函数](../../../input/repo/skill/tools/room-model/room-model.cjs) 13–85、[性质与变异体](../../../input/repo/tests/room-model.test.cjs)、[适用域](../../../input/repo/skill/references/math-first-rules.md) 19–94 | `reserve`、`digitRoom`、`insidePolygon`、`overshoot`、`innerRadius` 有数学模型；测试使用固定 seed 和反例。没有传入产品真实尺寸、弹簧初速或指针轨迹时不证明产品行为。 |
| X | [长内容压力](../../../input/repo/skill/scripts/interaction-stress.cjs) 29–43、156–174、221–298 | 放大实际文本、加不可断词和大数；比对四项溢出/裁切，处理可恢复省略，并记被重绘的样本；不覆盖短串、空串，也不改 shadow root、输入框/占位符、伪元素和 SVG 文字。 |
| J | [交互采样与旅程](../../../input/repo/skill/scripts/interaction-core.cjs) 13–63、102–130；[采集器](../../../input/repo/skill/scripts/interaction-capture-core.cjs)；[滚动采样](../../../input/repo/skill/scripts/interaction-scroll.cjs) 4–22 | 前/中/后逐帧运动样本支持指定目标响应、收敛、回位、形态；键盘旅程能核对 focused / visible / text / attribute；滚动探针查是否启动、是否静止。只有写进旅程的目标和步骤被检，不能推出全站键盘可达或每帧都在预算内。 |
| S | [适用状态与证据门槛](../../../input/repo/skill/scripts/gate-core.cjs) 6、42–81 | 默认态、13 种状态的适用性、证据指针或不适用原因，以及输入/视口声明。检查记录齐不齐，不替代业务状态机、故障注入或屏幕走查。 |
| U | [人工清单与优先级](../../../input/repo/skill/references/ui-craft-sources.md) 120–165、181–201；[规则映射](../../../input/repo/skill/references/ui-rule-coverage.json) 3–15 | UC 行是审查问题；映射表是维护索引，不是另一个 gate。密度、触点建议和平台排版不应直接升格成硬阈值。 |
| T | [过渡审查](../../../input/repo/skill/references/ui-transition-rules.md)，尤其 TR-02、TR-08、TR-09 | 同一逻辑项的连续性、焦点、减弱动效的终态有人审契约，并非逐帧门禁。 |
| F | [反馈函数](../../../input/repo/skill/tools/product-feedback/product-feedback.cjs) 9–60、146–185、189–260；[落盘](../../../input/repo/skill/scripts/record-feedback.cjs)；[契约](../../../input/repo/skill/references/feedback-loop.md) 98–195、221–230；[函数用例](../../../input/repo/tests/product-feedback.test.cjs)、[落盘用例](../../../input/repo/tests/record-feedback.test.cjs) | 边界是收到事件→构造、限流、脱敏→本地草稿。没有自动监听所有产品、发通知、自动建远端票。 |
| W | [网页证据适配器表](../../../input/repo/skill/references/web-evidence-adapter.md) 35–36 | 依适配器可取得 trace / Web Vitals；有通道不等于有本页面的值，也不等于帧率过关。 |

## 既有票去重表

来源：[原题](../../../input/original.json)、[立票前邻票正文](../../../input/before-neighbors.json)。身份按任务指定的提交 `ffe50e1f10d82f9068f51d96485c05ece2631eb1`；取证对象是给定的 `input/repo/` 文件树，不是上线产品。

| 票 | 本矩阵如何使用 |
|---|---|
| #406 | 五项性质和状态占位的实现有 M、A、AF 支撑。[任务记录](../../../input/repo/openspec/changes/math-first-checks/tasks.md) 20–37 保留完整套件与视觉报告的边界。其它仓的草稿不是这里的检查。 |
| #407 | 只把第 1、2 期作为当前实现依据，并用 F 校正票面：落盘指纹不含版本；检查器不点击入口；产品负责传输与监听。第 3、4 期是未来的回告和分诊。[任务记录](../../../input/repo/openspec/changes/feedback-loop/tasks.md) 10–42。 |
| #409 | 展开表面、锚点、邻居位移、反向打断的正反例由此票追踪；已有 motion probe 只查声明目标。原帖和阈值未从外部补证，不把候选项写成已实现。 |
| #410 | 认领格式往返、文案、排版上限、强调色与确认策略等候选；先对照既有映射与产品例外，不等同已落地。各市场涨跌含义不靠强调色个数决定。 |
| #414 | 记载该时点 main 有 17 项预存失败，只说明整套测试不能背书，不是任何体验类的守卫，也不是本次重跑结果。 |
| #415 | state-room、反馈入口的真实浏览器截图，ErrorInfo 人读、grouping 默认值复核仍待验；不把 #406/#407 的性质/实测扩大为视觉认可。 |
