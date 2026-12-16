# 六域本体：怎么判断一条说法当时能不能用

[统一词汇](../GLOSSARY.md)定义对象。[contract.sql](contract.sql) 是可执行的开发契约，不是给 state.db 或采集缓存执行的迁移。用空的内存 SQLite 3.37+，从仓库根运行：

    python -B -m unittest discover -v -s tests -p test_ontology.py

## 复用现有工具，不复制第二份业务数据

| 已有入口 | 进入契约时怎样解释 | 不允许推导 |
|---|---|---|
| news_organization.py 的 news_article_versions / news_occurrences | source、article_key、version_id 定位版本，batch_id 与 ordinal 定位回执 | 重复采集不增加独立出处 |
| news_material.Material | 继续使用 version()；版本键说明算法命名空间，不能与其他摘要混用。保留 form、用途及权利约束 | 可查询不等于可训练，locator 不能赋予额外权限 |
| news_temporal.py 与 news_decision.freeze | 保留原始时间、精度、时区和快照；读取前先按原有规则校验。available_at 表示材料实际可用时刻 | 发布时间不能替代发现、校验或处理完成时间 |
| news_alignment.align 和 weather_index.project | 对齐结果和主题命中只是事件候选 | 相似文本不是相同事件，天气索引行不是一次天气事件 |
| OpenCLI Admin 的 Workflow Version / Run、requirement_ledger.report | 工作流、不可变版本、运行实例分开，回执作为材料。用 runs、uses_version、produces 连接 | 重跑成功不能抹掉第一次失败；先后发生不是故障归因 |
| SSoT 的 collector.registry.resolve、collector.store.ingest 与 collect.qnt | 复用未知不推断、重复写入前置条件、有限轨迹和反例的形式 | SSoT 是开发检查框架，不是本体对象库或线上依赖 |

## 身份与关系

- 对象键示例：issuer:17、listing:market-A:42:term-1、workflow:collect、run:1。发行人、证券和具体挂牌分开；别名也是有证据和有效期的关系。未识别的名字留在来源观察，交人确认。
- 单值槽由 subject、predicate、scope 和有效时间决定。数值以约定单位归一，如 cut_bp=50 表示 50 个基点。多值关系按角色和目标区分 scope；例如供应关系还需区分产品、项目和合同。禁止把数值、来源或新闻标题塞进单值槽来回避冲突。
- 一个事件能关联多篇文章，一篇文章可用不同 locator 证明多个事件。一个主张只能指向一个对象或一个标量。合并建议也用有证据的 same_as 关系表示，撤销关系不改原键。规则版本属于主张，规则改变产生新判断。
- origin 是已核实的原始材料键，不是域名。未知用 NULL，计入观察数，不计入已知出处数。多个已知出处也不自动等于独立核实。

## 历史读取

执行 [as_of.sql](as_of.sql) 时同时提供 valid_at（业务时点）和 as_of（知识截止），整数均为 UTC Unix 微秒。业务区间左闭右开，结束未知可留空；无法确定起点时只保留观察，不能伪造业务时间。来源时间和精度留在原材料。所有知识时间使用真实入库时钟；导入历史材料不得倒填。当时看不到的证据、关系和裁决不能用于当时的判断。

只读截止时已经可用且已建立关联的证据，按每条主张最后一次可见裁决取值。支持证据缺失不能接受；模型推断不进入事实结果。存在反证或同一单值槽有不同已接受取值时，输出 disputed 供复核，事实消费者只取 accepted。按 id 回查 assertion、evidence 与 observation 时同样遵守截止时刻和原访问权限。已登记反证不能静默抹掉；复核后撤销旧主张并以新 ID 登记新的证据集。知识时间按可信写入时钟追加，不支持任意历史改写。

## 范围和反例

测试沿用 SSoT 的前置条件、状态转换、可达结果三段式：同一原稿两次转载只算一个已知出处，金额更正前后能分别复现；任务失败和重试各有身份；晚到材料、反证和未决判断不能混入已确认结果。案例数字是合成的，不是实际新闻。不能从测试通过推论线上已完成关联。

候选匹配先按具名业务键、实体角色和时间段查找，文本相似性只负责补候选。只保存得到证据支持的具体联系，不预建全部文章对。本期不做全库抽取、候选召回评估、生产写入或历史迁移。概念参考 [HelixDB 对出处和争议处理的说明](https://docs.helix-db.com/foundry/start-here/ontology-vs-rag)。
