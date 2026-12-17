# DECISIONS-PENDING

需要人拍板的事项。没有拍板前，下列改动一律不做（代码只做已确认无争议的部分）。

## D1 CNBC 重复订阅（数据口径变化）

`rss-cnbc-markets` 与 `rss-cnbc-economy` 指向同一个 feedUrl
`https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258`，
线上 channel title 都是 `Economy`。两源各跑一遍等于同一份内容采两次。

- 选项 A：删掉 `rss-cnbc-markets`，保留 `rss-cnbc-economy`。会改变 source id 集合与 seen 归属。
- 选项 B：保留两个 id，但在 `news.py` 里按 feedUrl 去重，只采一次、按 id 归属。口径不变，但引入去重规则。
- 选项 C：不动。当前的重复采集继续存在。

现状：`data/prepared` 里 `rss-cnbc-markets` 已有 29 行，`rss-cnbc-economy` 0 行。

## D2 原始新闻月份分区与行内日期不一致

`news.py` 的 `news_path` 按批次第一行的 `created_at` 选目录，跨月批次里其它月份的行被放进首行月份目录。
历史审计量化生产 `board=news` 有 5,551 行目录与行内月份不符（2021-10 目录里含 2021-09 的行）。

- 只修新数据（`news_path` 按行分月写多份文件）还是同时重分区历史文件，需要拍板。
- 历史重分区要先查清有哪些调用方按目录取时段。

现状：未改。`prepare.py` 读文件时按行分组，所以训练输出一侧没有这个问题。

## D3 行情窗口 `market_data.END = "2026-11-29"` 冻结

`valid_close` 拒绝 `END` 之后的全部观测，11-30 之后的价格永远进不了缓存与 `observation_end` 产物。

- 选项 A：改成滚动窗口（例如最近 N 个交易日）。
- 选项 B：保留固定研究窗口，把 `END` 明确写进文档并说明是研究口径而非生产截断。

现状：未改。

## D4 公告正文不在预处理管线里

`pdf_text.py` 的回填产物落在 `data/staging/cninfo`，`prepare.py` 只扫 `data/parquet`，
已回填的公告正文进不了 `data/prepared`。要接需要合并输入目录，并确认正文行与每日公告列表行的去重关系
（列表行的 `text` 只是「公司名（六位证券代码）」）。

现状：未改。

## D5 覆盖统计口径

本轮只核了七个具体站点的详情页可达性，没有统计"全站正文覆盖率"这类总量指标。
是否需要一份可复算的覆盖率统计（分母怎么定义），需要拍板。

## D6 历史回填与生产上线

均未做。本轮只交付代码与分支，不部署、不重写历史数据。

## D7 小红书 `published_at` 是推算值

OpenCLI 2.0.2 由笔记 ObjectID 前 8 位推算日期，不是官方发布字段，不能当源时间进时点回测。
（前次审计结论，本轮未改动，需要拍板是否从配置里移除该字段映射。）

## D8 `cn-ccporg` 候选 id 冲突

候选目录里的 `cn-ccporg` 与已登记的中国注册会计师协会 id 冲突，未新增该源。
需要拍板是改名还是放弃。
