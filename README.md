# cn-corpus-kit

中文语料采集框架。用配置接入多种来源，统一抓取、去重、落 Parquet 和巡检。当前配置用于淘股吧、中文新闻和平台热度；框架不绑定单一站点。

## 脚本地图

| 模块 | 脚本 | 作用 |
|---|---|---|
| 抓取核心 | `scrape.py`, `worker.py`, `run4.py` | 发现帖子、原子领页、并发抓取、断点续传 |
| 新闻来源 | `news.py`, `sources.json`, [数据源目录](docs/SOURCES.md) | 资讯采集配置和按市场、采集方式分组的清单 |
| 浏览器 / PDF | `browser_fetch.py`, `cookie_pump.py`, `pdf_text.py`, `pdf_urls.py` | 登录态读取、浏览器抓取、公告 PDF 正文 |
| 平台热度 | `dy_index.py`, `dy_search.py`, `xhs_index.py` | 抖音热点与关键词、小红书探索页 |
| 数据处理 | `prepare.py`, `dedup.py`, `split.py` | 增量预处理、MinHash 去重、切片 |
| 运维检查 | `status.py`, `verify.py`, `span.py`, `gen_sources.py`, `cursor.py`, `dead.py`, `purge_dead.py`, `find_future.py`, `sample.py`, `names.py` | 状态、校验、信源表和数据检查 |

脚本保持根目录平铺，因为多个入口共享 `scrape.py` 和 `browser_fetch.py`；再拆子目录会增加导入和启动路径配置。

`catalog/` 只维护数据集归类；[数据源目录](docs/SOURCES.md) 是生成结果。`sources.json` 与 `crawlers.json` 仍分别供资讯和热点任务读取。新增或调整来源后运行 `python gen_sources.py` 更新目录，运行 `python gen_sources.py --check` 检查是否一致。独立入口（例如 `dy_search.py` 的 Kaze 搜索）不计入这两份采集配置。

数据源目录区分国内、海外与跨市场、无固定市场、待核对。未限定市场的通用信息流不算待核对。覆盖表另按[国内](catalog/china/coverage.md)和[全球与跨市场](catalog/global/coverage.md)列出已登记、已接 Rust 和待盘点的数据类型，不作运行健康判断。

## 用法

```bash
python run4.py 4 bbs 1000000 1.5 anon  # 4 个进程抓论坛
python news.py                         # 跑全部新闻源
python news.py --source <id>           # 跑一个源
python dy_search.py                    # 跑内置关键词
python xhs_search.py 投资 创业 AI创业  # 采一批关键词搜索结果
python status.py                       # 看进度和死源
python backfill_official_2026.py      # 建 2026 官方新闻清洗快照，不覆盖 data/parquet
python social_index.py                # 蒸馏小红书/抖音快照为资产热度，见顶后回撤对照
python market_links.py                # 算境内资产对美股/美元/原油/美债的传导相关
python backfill_cninfo.py --start 2026-01-01 --end 2026-12-31 --limit 2000  # 巨潮公告全文回填
python backfill_news_deep.py csrc      # 证监会要闻 2006 年至今
python corpus_report.py                # 语料深度盘点：按年、有无日期、有无正文
python hot_crawler.py --run-all        # 跑一遍 crawlers.json 里的 opencli job
python hot_crawler.py --port 8787      # 本地热爬虫服务（配置改动即时生效）
```

## Rust 数据包

`rust-data/` 是 Cargo workspace。`data-cn` 负责中国内地数据，`data-global` 负责其他市场和跨市场数据。两者共用内部库 `feed-core`，以 `sources.json` 为信源配置。腾讯 7×24 的实际栏目是「全球金融市场动态播报」，因此归 `data-global`。当前三个入口都走 HTTP，不依赖 OpenCLI 或浏览器。

从仓库根目录运行。指定未被生产消费的输出目录；已有文件不会被覆盖。

```bash
cargo run --manifest-path rust-data/Cargo.toml -p data-cn -- cn-nbs-release sources.json data/staging/rust-data-pilot/parquet/board=news/nbs.parquet
cargo run --manifest-path rust-data/Cargo.toml -p data-global -- rss-cnbc-top sources.json data/staging/rust-data-pilot/parquet/board=news/cnbc.parquet
cargo run --manifest-path rust-data/Cargo.toml -p data-global -- cn-tencent-724 sources.json data/staging/rust-data-pilot/parquet/board=news/tencent.parquet
cargo test --manifest-path rust-data/Cargo.toml --workspace --no-fail-fast
```

Parquet 列、列类型和 URL 去重键沿用 Python 新闻产物。`created_at` 表示发布时间（UTC，空值表示上游未提供），采集时间放在文件元数据 `captured_at_utc`。明确的空列表不写文件；HTTP、解码或落盘失败退出非零。Rust 入口未接入现有调度。

## 加一个新闻源

往 `sources.json` 的 `sources` 加配置：

```json
{
  "id": "cn-example",
  "name": "示例站",
  "kind": "web_list",
  "config": {
    "url": "https://example.com/list",
    "itemSelector": ".news-item",
    "linkSelector": "a"
  }
}
```

`kind` 选择解析路径；`web_list` 需要选择器，`rss` 和 `json_list` 按各自配置读取。加完运行 `python news.py --source cn-example` 验证。

## 运行约束

- 并发上限 16；32 并发触发过平台风控。
- 默认匿名抓取；不保存原始 HTML。
- `worker.py` 遇到列表无帖子链接、HTTP 错误或验证页会停止，并保留当前页供下次重试。它不会回退共享游标；精华吧只有在明确超过末页且无更早待确认页时才标记完成，否则保留较早页面断点。列表有帖子但都已处理时，采集继续。
- 登录态 worker 从 `cookies.json` 读取 CDP Cookie，并按域名、路径、Secure 和过期时间匹配；host-only cookie 不发往子域，响应 Cookie 可用于后续重定向请求。Cookie 由 `cookie_pump.py` 从已登录的 Kaze/CDP 刷新；CDP 端口不可用或登录失效时，登录态抓取无法维持。
- `run4.py` 等所有 worker 退出。如果任一 worker 未完成，批次退出码为 `1`。一个 worker 停止不会中断其他 worker。
- `news.py` 先发布完整的 Parquet 文件，再记录去重状态。文件发布后、状态提交前中断，重试可能产生重复数据；不要同时启动多个新闻采集进程。
- 格隆汇快讯缺少文章链接时用条目 ID 补出链接，不用整份快讯列表的 URL 当编号。
- `news.py` 将成功解析出条目但没有新增的来源视为正常；空列表和请求异常仍计入失败。批量任务对已标死的来源保留六小时探针规则；指定 `--source` 可立即尝试，解析出条目后才会恢复。
- `news.py --x-limit N` 在整轮处理结束并写完健康状态后才更新 X 轮换位置。中断后下次仍选同一批，已记入去重状态的条目不会再写。`--source`、`--limit` 和 `--reset` 不更新轮换位置。日志标出实际开始执行的来源，并在有结果时报告耗时。
- 腾讯 7×24（`cn-tencent-724`）按文章 URL 去重，保存列表的 `publish_time` 原精度和列表署名。没有时区就不补偏移；这些字段不代表原媒体首发。
- FastBull（`cn-fastbull-news`）把列表 `data-date` 转成 UTC 毫秒时间，不视为原文首发；两源的无效时间都留空。FastBull 按 URL、标题、摘要和列表时间识别版本；同一 URL 的不同版本可并存，完全相同的记录只写一次。旧 URL 去重键不会拦截新版本键，历史条目可能再次写入。
- MKTNews（`intl-mktnews-flash`）把日历条目的非空 `actual`、`previous`、`consensus`、`revised` 随标题写入正文，保留数值 `0`、原链和外层 `time`。有值的日历条目按观察去重：旧标题壳不会挡住数值，同链更正可另存，完全相同的观察不重复写入。普通快讯仍使用原链 ID，不自动回填历史。
- RSS 只在同一信源的单批内去掉原链、标题、正文、时间都相同的观察。时间保留秒和源提供的小数秒。除下述微软官方通道外，跨轮仍按原链接续跑，不收录已见链接的跨轮更正。
- 微软官方 RSS 的 Press Releases 若对应固定第一方详情路径，按原链、RSS 标题、正文和原时间保留新观察。同一响应每个新链接或 RSS 显示有更正的链接最多请求一次详情，不跟重定向；核实 canonical、标题及完整主体后，以详情自己的标题和发布时间另写 `source=html`、`body_complete=true`。只有 URL 旧检查点时，须从已落盘的 RSS 对照核实变化；同正文、标题的旧分钟时间与当前同一分钟只视为精度差，不补录。RSS 无变化时不巡查详情；无法核实详情时只保存 RSS 观察，不重写历史。
- `prepare.py --paths <清单>` 先校验整份列表。相对路径从 `data/parquet` 起算，绝对路径只可指向 `data/parquet` 或 `data/staging/cninfo` 内的实际 Parquet 文件。无效行会报原文和行号，以非零状态退出，不打开训练状态库；`--dump-paths` 可生成同格式清单。未变化而跳过与已读但无新增分别报告；`--force` 只跳过文件检查点，不关闭去重。
- `prepare.py` 原样保留已有分片和未确认全文的旧去重规则。新确认全文才按清洗前的原始标题和正文生成稳定 `sample_id`（只统一换行与首尾空白），同内容只产生一个可直接训练的 `part-complete-*` 行。主字段展示初始出处；`source_observations` 保存所有已核实不同出处的信源、入口、原链、源时间和观察键。迟到出处原子追加到原分片，不新增样本，缺源时间不补。完整样本分片先于 SQLite 文件检查点发布，重试从分片认回已发布样本；普通分片保留原有追加和中断边界，不重写历史。
- 未确认全文的新闻仍按源、入口、原链、原始时间和清洗前的内容指纹保留不同版本；普通训练正文仍按原规则清洗，缺失的链接和时间不补。非新闻仍用 `seen_rows` 的代码和楼层区分；巨潮 PDF 可从 `data/staging/cninfo` 进入训练，交易所列表行不会代替 PDF。旧输出缺列按空值读取；重放未记录观察键的旧新闻或普通分片写出后在 SQLite 提交前中断，仍可能产生普通行重复。
- 中国经济网财经滚动使用列表的完整日期。国内栏目只在列表月日与站内文章链接的日期一致时补上年份。无法确认发布时间的条目不入库，也不标记为已抓取。
- `dy_index.py` 在 OpenCLI 返回失败时报告退出码和错误信息。若标准错误为空，则读取标准输出。
- OpenCLI 守护进程使用固定端口 19825。`opencli_run.py` 在守护进程或扩展连接失败时，可按调用方设置回退到本地 Chrome CDP。
- CDP 回退起的是**有界面**的 Chrome，窗口放到屏幕外。headless 会被小红书的风控页拦下（页面停在「安全限制」，SPA 不 hydrate），适配器读不到 Pinia store，只会报 `no_pinia`；同一命令换成有界面 Chrome 就能取到笔记。
- `dy_search.py` 通过 Windows 上已授权的 Kaze 会话采集抖音搜索，不调用 OpenCLI。采集限时 9 分钟。只有全部关键词采集成功或页面明确显示无结果，才发布正式快照。采集失败时退出非零，回执和已采部分保存在 `data/staging/douyin-search`，不进入下游。无正文的视频仅在回执中记录原排名。搜索页未显示的评论数和分享数留空。
- `xhs_index.py` 使用 OpenCLI 保存探索页；`xhs_search.py` 使用 OpenCLI 单独保存各关键词的可见笔记。快照记录的是采集时间，不是发帖时间；不保存作者或带访问参数的链接。搜索快照不是平台全量指数。
- `xhs_search.py` 走 `xiaohongshu search` 适配器，不走 `opencli browser` 命令：`browser` 命令只认守护进程，端口被 Windows 保留段占住时它必然起不来，而适配器认 `OPENCLI_CDP_ENDPOINT`，能直接用 CDP。适配器自己区分登录墙（`AUTH_REQUIRED`）和风控（`SECURITY_BLOCK`）并原样报出来，关键词搜索需要登录态，脚本优先用 Kaze（9222）的登录态浏览器，否则起一个有界面 Chrome。
- `social_index.py` 把平台快照目录蒸馏成资产级日度讨论量、散户情绪占比和社交热度峰值，并接价格序列算峰值后的最大回撤。信号来自推荐流和热榜的**平均互动量**，不是关键词命中数。资产登记表在 `market_data.py`，含贵金属、工业金属、能源、农产品、宽基指数、科技成长、港股、海外指数和全球宏观共 49 个标的；价格序列走 akshare 并缓存到 `data/index/social-asset/prices.parquet`，缓存命中时不再联网。政策或资金异动的日子（如 2026-11-26 起国家队拉盘）标为异端，不进基线也不参与峰值判断；社交样本不足时峰值与回撤留空，不做推断。
- `market_links.py` 用同一份价格缓存算境内标的与外部驱动（纳指、标普、费城半导体隔夜，美元指数、美元人民币、美债 10 年、原油当日）的日收益相关系数，输出每个标的最强驱动与 R²。滞后一日的驱动用中国开盘前已经收盘的那一场。
- `backfill_cninfo.py` 把巨潮公告 PDF 正文写入 `data/staging/cninfo`。它按公告 ID 跳过本轮重复项和已落盘的公告。`manifest.json` 的 `failed_ids` 只列本轮已尝试但未抽出正文的公告，失败项仍可在下轮重试。有尝试但零成功时，脚本写完回执后以退出码 1 结束；部分成功和没有新候选时仍返回 0。PageSift 的超时、启动失败、非零退出和空白正文分别记录到 stderr。
- 回填每批最多 30 条，写完一批后再检查 `--budget`（默认 540 秒）。这个预算不会中断正在处理的批次；若调度器先终止进程，本轮回执可能还没写出。历史基准 120 条全部成功、6 并发耗时 7.9 秒，不代表当前链路状态。
- 已下载的巨潮 PDF 可用 `python cninfo_pdf.py <文件.pdf>` 单独抽取。该命令需要 PyMuPDF（验证版本 `1.27.2.2`），遇到没有文字层的非空白页时另需 PageSift（验证版本 `1.7.0`）和可用的 CPU OCR 模型。它限制单文件 64 MiB、500 页。PDF 截断或非空白页识别不出正文时，命令退出 1，不输出部分正文。结果只写标准输出，不写暂存区，也不接入定时任务。
- `prepare.py` 同时读取原始语料和 `data/staging/cninfo` 中的 PDF 正文。沪深京公告列表只提供索引，不再进入预处理输出。非新闻和 PDF 正文仍按编号和楼层去重。重建时要使用独立输出目录和状态库。
- `backfill_news_deep.py` 回填有多年历史的档案。证监会要闻 3,224 条覆盖 2006-01-04 至今、3,185 条带正文；东方财富快讯 5 万条覆盖 2026-09-04 至今；国务院部门文件按窗口取，正文从文章页抽取。写盘前按文档 id 去重，重跑按已落盘的 id 续跑。
- `corpus_report.py` 同时显示物理行数 `rows` 和 `source_observations`，两者都不是训练样本数。观察按信源 ID、原链、可信源时间、原始标题、原始正文精确核对；跨输入目录也只计一次。同链更正单独保留，缺身份或未知正文不合并，明确的空正文可以匹配。`backfill_official_2026.py` 的 clean/supplement 写盘采用同一规则，不用另一条记录的长正文覆盖已有观察。
- `social_backtest.py` 把社交热度峰值和之后的行情接起来，按仓库的 PIT 规矩做：读原始快照、体检、ETF 价用后复权、观测日对齐到交易日、迟一天公布的数据（ETF 份额 T+1）按公布滞后前移、回撤只取峰值之后的价格、不删退市标的，结果写新版本文件，不动原始数据。
- `national_team.py` 拉完整的国家队持仓表：在交易所十大流通股东全表（300 万行）上按出资人名在服务端过滤，把中央汇金投资、中央汇金资产管理、中国证券金融三家的全部行取下来，去重后写 `national_team.parquet`。实测 40,319 行、1,594 只标的、报告期 2007-06-30 到 2026-09-30，每行带报告期和保守公布日。
- `holdings_clean.py` 清洗十大流通股东：把持有人按国家队、社保、年金、保险、外资、公募及资管、券商、信托、产业资本、自然人分类，只保留中央汇金与中国证券金融这些国家队主体，并按标的和报告期汇总持股数与占比。报告期不等于公布日，这里按季报 45 天、年报 120 天推出保守公布日，接价格时只能用公布日之后的数据。旧报告期的标会被标成 stale。
- `data/news-roll/pull_cn_news.py` 索引新华网、人民日报、求是网三家的公开文章参考，只存链接、标题、发布日期、来源和版权声明，不存正文，参考库与训练数据分开。人民日报当天版面零点后才上线，早晨取版会 404，因此按最近已发布的版面回退。求是网有的页面只给日期不给时刻，这类按 `day` 精度记日期，其余按 `second`；页面声明的可见日期必须与元数据日期一致，不一致就跳过。
- `hot_crawler.py` 是本机跑的热爬虫。`crawlers.json` 里每条 job 是一次 opencli 调用加一个字段映射，把 opencli 的 JSON 记录变成语料行。服务每次请求都检查配置文件 mtime，改完立刻生效，不用重启。行落到 `data/hot/<board>/rows.parquet`，按文档键去重。`GET /api/v1/jobs` 看当前定义，`GET /api/v1/rows?board=` 读行，`POST /api/v1/run?id=` 立刻跑一个 job。取数一律走 opencli，它带了 175 个站点适配器和各自的登录态，爬虫代码不需要知道站点怎么抓。job 可以带关键词表，`argv` 里 `{keyword}` 逐词替换，`{today}`、`{today8}`、`{last_trading_day}` 填日期，`date_in_url` 让来源没给日期时从 URL 里取，单个词失败不影响其余。行上除了语料字段还带 likes、comments、shares、plays、close、volume、amount、hold_num、ratio、change 这些度量。
- 韭研公社从 `/study_publish` 保存正式发布列表中的标题、链接和原站发布时间。不把置顶位、预览或缺日期的记录当作正文入库。
- `data/`、`models/`、数据库和 cookie 文件不入库。