## Decisions
Reuse the existing HTTPS allow-list loader. One model-free dispatch maps fairly specific user requests or the documented source-and-keyword form to exactly one handler. Keep verified source date, query time and reported record count independent. Queries never create local history-v1 receipts. Prevent missing source days, denial and malformed data from becoming empty success. A metadata catalogue is not a historical record result. Sources with no verified supported path are visible in the inventory, not silently queried elsewhere.

## 数据解析体检（维护者）
按「来源 × 用户操作」验收；当前批次是除龙虎榜外的十个无日期入口。`research --json` 的解析正确性与助手是否调用命令分别计分。目录登记不等于测试通过。

| 入口 | 与源记录核对什么 |
| --- | --- |
| 行业、策略研报 | 本页标题、发布日期、独立记录标识和详情链接；不将全库数量当作命中数 |
| GLD 日线 | 交易日和同一行的开高低收、成交量；完整月窗命中数与最新 20 条展示分开 |
| 政策、FOMC、ETF 批准令 | 文件号或声明身份；索引发布日期、决议日、公报刊登日分别核验；利率区间和基金名称不得跨行 |
| 中新网、上证报 | 搜索结果的创建日期或电子版刊期、标题及原文链接；不把目录当正文 |
| 新闻联播、Readhub | 栏目所列整期而非分段；早报所链三个刊期内的话题、刊期与链接 |

1. 固定原始 JSON/HTML，只替换传输。用独立写出的问句、日期、标识集合和代表字段比对，不能从解析结果生成预期。有限集合要查漏行、错行，不能只查第一行。数值零与缺失分别验证。
2. 合法无匹配只能在已核验范围内返回零。缺字段、错身份、拒绝和超时不得算作无匹配；源契约没有合法空窗时不伪造空窗成功。无缓存和显式离线单列。
3. 空工作区安装包实查，保存来源、观察时间、范围、命中数、展示数和代表记录；实时查询用于发现漂移，固定响应重放用于判断和复现解析错误。无正例、源站不可达、未测分别记录，不计为字段核验通过。

财报（期间、累计转单季、币种、单位）、当前新闻（标题/摘要/正文）、按日下载及离线读回（完整性、日期和校验摘要）需要各自的入口和对照；本批结果不外推。
