# 新闻数据四层架构（Decision / Extraction / QA / State Update）

状态：设计稿，2026-12-19。触发：`review_qa` 审查模板
`问题：{q} / 答案：{a} / 原文：{text}` 被指出本质是阅读理解格式，
不能作为统一训练数据规范。结论：QA 只是四种任务之一；
基本资产单位是**原始新闻 + 可追溯派生标注**，不是问答对。

## 1. 现状映射（已有资产 → 四层）

| 层 | 现有资产 | 缺口 |
|---|---|---|
| 原始新闻 | `data/hot/*.parquet`（13 板块）、清洗语料 81,046 条 | 缺采集时间、内容哈希/版本、PIT 可用时间（available_at） |
| Decision（清洗） | `news-quality.jsonl` 66,173 条（high 70.8% / medium 28.0% / low 1.2%，规则+模型双路标签，sidecar 按 id 关联） | 还不是正式候选集+概率格式；事件分类 Decision 未建 |
| Decision（事件分类） | 无 | 需 Taxonomy v1 + 候选集标注 |
| Extraction | 无（终验只做数字保真检查，不是结构化提取） | 结构化字段 + 证据 span 均未建 |
| QA | `qa-llm.jsonl`（glm-4.7-flash 生成中）+ 双审校准 `calibration-glm53/minimax.jsonl`（进行中） | 答案无证据 span；只做了蕴含判定 verdict，无 span 定位 |
| State Update | 无 | 需同事件多版本新闻链接（实体+时间窗聚类）后建更新对 |

已有的好部分保留不动：原始语料永久保留、质量分层只放行 high 进生成、
终验数字保真+污染隔离、断点续跑 sidecar 按 id 关联。

## 2. 五套规范

### 2.1 News Schema（原始新闻资产，不可变）
```
news_id, title, text, source, board,
published_at, collected_at, available_at (PIT),
content_hash, schema_version
```
现有 parquet 缺 `collected_at / available_at / content_hash`，补字段在语料导出层做，不改抓取。

### 2.2 Task Schema（四任务定义）
| task | 输入 | 输出 | 候选/字段 |
|---|---|---|---|
| `content_quality` | 新闻全文 | 类别 | 有效新闻/广告推广/内容残缺/无关内容/无法判断（现有 high/med/low 映射到此） |
| `financial_event_classification` | 新闻全文 | 类别 | 见 Taxonomy + 其他 |
| `financial_fact_extraction` | 新闻全文 | 结构化对象 | event_type, amount, currency, entities, event_status（拟实施/已完成/已终止）, effective_date，各字段必须带证据 span |
| `reading_comprehension_qa` | 新闻全文+问题 | 自然语言答案 | 答案必须能被原文 span 支持（现有 QA 层，补 span） |
| `event_update` | 旧闻+新闻闻 | 关系+字段变化 | 事实修正/金额调整/状态变更/无变化，changed_field, old_value, new_value |

### 2.3 Taxonomy（事件分类 v1 草案，待按语料分布校准）
资本支出 / 企业并购 / 股权变动 / 业绩披露 / 人事变动 / 监管处罚 /
诉讼仲裁 / 合作签约 / 产品发布 / 价格变动 / 其他。
（现有 board 是来源板块（ths-hot-rank 等），不是事件分类，不能复用。）

### 2.4 Annotation Schema（所有派生标注统一信封）
```
news_id, task, target,
evidence: [{span, char_start, char_end}],
annotator: {type: model|human|rule, model, prompt_version},
confidence, verdicts: {model_a, model_b} (双审时),
created_at
```
现有 QA 缺 `evidence span` 与 `annotator.prompt_version`；双审 verdicts 已在
calibration 两文件中，合并时装入此信封。

### 2.5 Training Adapter（按模型适配，不绑死格式）
- Decision → 候选评分格式（Nemotron 类决策范式接口另行适配，不直接拿本 JSON 训）。
- QA SFT → 只对答案算 loss：context+question 做输入并 mask，answer 做 target。
  **禁止**把审查模板（问题+答案+原文三段拼接）当训练样本：答案已暴露在输入里，
  等于教模型抄答案。审查模板只用于校准，不进训练集。
- Extraction / State Update → 结构化 JSON 输出监督，字段级校验（金额/日期可回原文 span 核对）。

## 3. 规模原则
10 万新闻 × 10 问 = 100 万 QA ≠ 100 万独立事实。QA 层目标改为：
覆盖 high 层新闻每条 1-2 个高价值问题（事实型优先），不按数量扩产。
本轮 writer 生成中（约 67k 目标）跑完即停，不再扩 QA 规模；
增量投入转 Extraction 层（每条 high 新闻一份结构化提取）。

## 4. 建设顺序（复用现有资产，不推倒）
1. News Schema 补字段（hash/collected_at/available_at）——语料导出脚本加列。
2. Taxonomy v1 + 事件分类 Decision 标注（在 quality high 子集上，双模型双审复用 review_qa2 框架）。
3. Extraction 生成层：结构化字段 + 每字段证据 span，数字字段回 span 核对（复用终验规则）。
4. State linking：实体+标题相似+时间窗聚类同事件新闻，生成 update 对。
5. Training Adapter：等目标模型选型确定后按其接口写转换器；QA 侧先保证 answer-only loss mask 的样本形态。

## 5. 与当前在跑任务的关系
- QA writer 继续跑完：产物是 QA 层资产（覆盖面有价值），成本已投入过半，停跑省不回已生成部分。
- 双审校准继续：它是 QA 层 Annotation 的 verdict 来源，与训练格式无关，仍有效。
- 停止的是「无上限扩 QA 数量」这个方向，不是当前批次。

## 6. 资产条件化层（Asset-Conditioned Financial News Dataset）

核心原则：同一新闻没有绝对利多/利空标签。监督样本的单位是
`(news, asset)` 二元组，标签五元组：

```json
{
  "news_id": "example_001",
  "published_at": "2026-12-18T10:00:00Z",
  "text": "某国宣布释放战略石油储备",
  "asset": {"symbol": "CL", "type": "commodity_future"},
  "annotation": {
    "event_type": "supply_increase",
    "relevance": "high",
    "direction": "bearish",
    "impact_level": 4,
    "impact_horizon": "short_term",
    "mechanism": "原油供给增加",
    "evidence": "释放战略石油储备"
  }
}
```

同例：石油开采企业=利空（产品价格承压）、航空公司=利多（燃料成本下降）、
软件企业=中性（无直接传导）。方向由「新闻 × 资产经济关系」决定，不由新闻情绪决定。

### 6.1 三变量严格分离
- `impact_level`（1-5）：新闻对该资产的影响强度（标注判断）。
- direction confidence：标注者对方向判断的置信度（双审一致性/人工置信）。
- realized move：事后实际价格涨跌。只作 P2 Reaction 的标签源与评估指标，
  **禁止**直接当 Direction 监督标签混用（会把方向判断训成事后涨跌拟合）。

### 6.2 资产宇宙与候选生成
类型：个股（新闻实体）、行业板块、商品期货（CL 原油等）、指数。
候选资产 = ①Extraction 层抽出的实体 ②产业链手工映射表（核心商品链：
油/电/钢/粮 的上下游，如 原油供给↑ → {CL 利空， 石油开采 利空， 航空 利多， 化工分化}）
③同板块 peers。映射表是小而手工的 P0 资产，不自动扩。

### 6.3 12 任务派生表（非 12 套独立库，同一新闻资产派生）
| 数据集 | 学习能力 | 优先级 | 载体 |
|---|---|---|---|
| News-Clean | 质量清洗 | P0 | 已有 quality 层 |
| News-Event | 事件分类 | P0 | t26 Taxonomy v1 |
| News-Relevance | 新闻-资产相关性 | P0 | 本节资产条件化标注 |
| News-Direction | 条件化方向 | P0 | 同上 |
| News-Impact | 影响强度 | P0 | 同上 impact_level |
| News-Mechanism | 传导机制 | P1 | 同批生成 mechanism 字段 |
| News-Dedup | 语义去重 | P1 | State linking 聚类副产品 |
| News-Novelty | 信息增量 | P1 | State Update 层 |
| News-Revision | 修正与否定 | P1 | State Update 层 |
| News-Expectation | 结果 vs 预期差 | P1 | 需预期数据，后置 |
| News-Evolution | 事件演化 | P2 | State 演化链 |
| News-Reaction | 新闻后实际反应 | P2 | PIT available_at 对齐行情窗口 |

### 6.4 损失候选（自研目标，非 NewsLiquid 官方式）
$\mathcal L = \lambda_1\mathcal L_{direction} + \lambda_2\mathcal L_{impact} + \lambda_3\mathcal L_{relevance} + \lambda_4\mathcal L_{boundary} + \lambda_5\mathcal L_{calibration}$
依次解决：方向分类错、强度判断错、无关新闻错挂资产、普通新闻误判重大、置信度与正确率不匹配。

### 6.5 资产条件对比实验（专项）
同一新闻更换目标资产，方向应按经济关系翻转（如石油例 CL 利空 vs 航空利多）。
消融设计：基线=只看新闻文本的情绪/方向模型；实验组=资产条件化模型。
在反事实换资产集上比方向准确率，判据预注册（差 >10pp 才宣称对比学习有效）。
同新闻的正负资产对同时构成对比学习训练对。

### 6.6 与既有层关系
Extraction 层产出 entities/event_type 供候选资产生成；State Update 供
Novelty/Revision/Evolution；Reaction 需 PIT `available_at` 对齐行情。
资产条件化标注复用双审（review_qa2 框架换资产条件 prompt）。

## 7. HMC 训练单位：现实处境（2026-12-19 转向）

训练单位不是新闻，也不是 (新闻, 资产)，而是**一个正在形成和变化的现实处境**；
新闻只是进入处境的观测入口之一（其余：行情、资金流、公告、库存等结构化观测）。
例：白银价格下跌是已观测现象，它背后的处境包含工业需求、金融流动性、矿产供给、
库存与市场预期——训练样本围绕这个处境组织，不围绕某一篇报道组织。

### 7.1 四类数据（替代几十种 QA 的分类）
| 数据类型 | 学习内容 | 现有载体 |
|---|---|---|
| 处境还原 | 从有限观测还原事件形成条件 | Extraction 层 + State linking（t27–t30） |
| 现实关系 | 主体、物质条件与社会关系 | 资产宇宙与产业链映射（t31） |
| 影响传导 | 条件变化如何影响其他条件 | §6 五元组降级为此类样本（t32） |
| 可能性 | 未来推演、竞争解释与反证 | 全新类，依赖前三类先行 |

### 7.2 与 §6 的关系
§6 的 (news, asset) 五元组不再是训练单位，只保留为「影响传导」类样本的字段规范：
direction/impact_level/horizon/mechanism 不变，evidence 由单条新闻改为该处境的
观测集合（多条新闻 + 结构化观测的引用列表）。§6.5 对比实验直接改述为：
同一处境条件变化对两个关系不同的目标，方向应可分离。

### 7.3 未定点（前置定义义务）
处境的身份与时间切片边界未定义：处境何时开始/结束、多条报道同指一处境的判据、
处境的稳定标识（situation_id）。t29 State linking 动工前必须先定此定义，
否则处境还原与可能性数据没有稳定载体。PIT 字段（t25）是处境时间轴的前置条件。

### 7.4 统一训练样本：处境化影响数据（SCID，2026-12-19 补充）

HMC 不单独成集、NewsLiquid 不单独成集：直接生产处境化影响训练数据。
NewsLiquid 是要模型具备的判断能力，HMC 是这种判断立足的认识方法。
样本围绕同一研究对象，六段：

| 段 | 内容 | 约束 |
|---|---|---|
| situation_snapshot | situation_id、as_of（PIT）、当时可获材料引用（新闻+结构化观测）、现实关系图快照引用 | 只含事件发生时可获材料，不回填事后信息 |
| event | 类型、描述、证据引用 | 事件是处境中的新介入，不是样本本身 |
| intervention | 事件如何改变处境（传导机制文本） | 处境由此滚动：事件改变处境，新处境改变后续事件影响 |
| target | 资产与关系路径（现实关系数据的边） | 可多目标，一处境一事件可拆多样本 |
| judgment | direction / impact_level / horizon / mechanism / grounds（依据文本） | 监督信号；grounds 不压缩成固定标签向量 |
| outcome | 后续真实结果（价格反应等） | 独立保存，默认不进输入防泄漏；供可能性类评估 |

同一「A 国削减原油出口」事件在四种处境下 judgment 不同（供给压力 / 被需求抵消 /
财政政策连锁 / 已被预期而影响有限）——事件不变，变的是 situation_snapshot。
7.1 四类数据是这个样本的四个侧面：还原=快照构建，关系=边，传导=judgment，
可能性=outcome 与竞争解释（附在 judgment 旁，不另起数据集）。
后续讨论点：开放处境研究如何变成可学上下文（材料选取与截断规则）与监督信号，
而不在快照上压一组固定背景标签。
