# news-and-market-data

Fetch current financial news and documents, read verified local news, inspect filing manifests, list jobs or call a separate market feed. Python 3.15; optional PDF text extraction requires `pypdf`.

## 官方结构化数据：联网同步，离线精确查询

`news-and-market-data --workspace my-data structured sync csi300` 下载中证指数最近窗口，保存最新已返回交易日的开高低收。`cffex` 同步沪深 300 股指期货 IF 和期权 IO，`cftc` 同步 E-mini S&P 500（13874A）的交易者分组期货持仓，`filing` 同步贵州茅台（600519）的定期财报营收。财报 PDF 读取需安装 `pdf` extra。同步回执列出本次可查代码、数据日期、字段以及原件 SHA-256。不同来源的日期不可互换；不按抓取时间补造数据。

`news-and-market-data --workspace my-data structured get csi300 000300 2026-12-10 close` 无需网络或模型。日期使用同步回执中的日期；不支持就近匹配。每个结果附单位、原件路径、来源和抓取时间。多空值是分组持仓合约数，不是账户数；日结算权利金不是到期结算价。相同数据日重采更新查询视图，原件按哈希保留，不构成点时回测库。

## Agent 接口：官方事件和本地语料

CLI 不是聊天界面：用显式 `--workspace`，每次调用 JSON 命令从 stdout 读一个 JSON 对象；stderr 和进程退出码用于错误处理。先运行 `sources`（可带 `--market a|us|jp|kr` 或 `--type`）获取已安装能力、实际命令和前置要求；`data list` 获取工作区已准备的查询范围。无需 MCP、HTTP 服务或 API Key。`research` 需显式问题与 `--json`，不要让 Agent 进入交互式问答。

安装 `pdf` extra 后，`documents sync-risk CODE --since YYYY-MM-DD --until YYYY-MM-DD` 按证券代码和不超过八个自然日的**官方披露日期**查询巨潮公告索引，下载其中处罚、风险警示、退市及停复牌相关公告。索引未完整返回时失败，不伪装成全量结果。逐份保存原始 PDF、正文、来源 ID、抓取时间和 SHA-256。`status=partial` 表示部分原件未取得，`errors` 给出失败项；`no_matching_disclosures` 表示当前限定窗口未匹配。`documents sync-policy URL` 读取已知 `gov.cn/yaowen/liebiao/...` 会议要闻正文，保存明确的会议政策表态。两者无须模型。

没有股票代码时用 `documents scan-risk --since YYYY-MM-DD --until YYYY-MM-DD`：按风险警示、处罚、退市及停复牌标题检索官方索引并同步已发现证券。每类搜索只取首批至多 30 项，最多同步 20 只证券（可用 `--limit` 设为 1–30）；回执列出 `searches`、`discovered_codes`、`skipped_codes`、`errors`。任何已知截断或同步失败返回 `partial` 和退出码 1，`complete` 仅指这批搜索的范围。没有会议 URL 时用 `documents scan-policy`，采集政府网首页出现的国常会原文；`no_meeting_on_homepage` 不等于当天没有会议。

`data query official-events --label 688130 --since 2026-12-11 --until 2026-12-12` 离线返回公告与结构化 `events`；`--label policy` 查政府会议，`--key cninfo:公告ID` 读取原文及证据，`--words 退市风险警示` 查原文，`--offset`/`--limit` 分页。事件保留具体原句及 PDF 页码或 HTML 段落，`proposed` 是拟处罚，`conditional` 是尚有条件的退市风险，`scheduled_apply/remove` 是明确未来实施/撤销，`continued` 是仍实施，`historical_removed` 是报告中回顾的撤销，`stated` 是政策表态而非已执行。明确合计处罚段可提取人民币元和责任主体；不能识别的格式只保留原文，不补造金额。`dates` 是证据内真实日期，不统一视作有效日；CNINFO 日期精度为日，`published_at=null`，不得用午夜时间或抓取时间计算快讯延迟。当前是定向同步，不代表主动实时扫市。`data query theme-articles --words 关键词` 离线读取已保存的题材正文；语义回放仍用 `theme URL --offline --model ...`。
`conversion_status` 指可转债暂停或恢复转股，不等于股票停复牌；能从表格明确定位时附债券 `instrument_code`。子公司的行政处罚决定单独记录 `subject_scope=subsidiary`，不归为母公司罚款。

## 题材文章 → 个股依据

先运行 `news-and-market-data --workspace my-data theme --refresh-issuers --market CN`（默认 CN）。美、日、韩分别使用 `--market US`、`--market JP`、`--market KR`，刷新 Nasdaq Trader 两份证券表、JPX 双语内国普通股票表和 KRX KIND 上市公司表。各市场独立保存原件、来源和哈希；海外证券代码保持字符串，包括字母及前导零。名称必须唯一匹配名录；中国正文紧随名称的括号代码还须一致。目录缺失、歧义或冲突不发布相应个股。名录收录不证明业务陈述真实。
若网页有已核验的证券标签、标题及正文又同时出现其缩略名（例如去掉集团、股份或控股后缀），仅在名录中没有其他证券产生相同缩略名时允许文内身份候选；回执 `article_aliases` 和 `issuer_name` 保留正式名称。没有这样的来源证据不放开短名匹配。

`news-and-market-data --workspace my-data theme https://www.jiuyangongshe.com/a/1hz7tbt41xm` 获取一篇公开题材正文并返回 JSON。海外支持 Apple US Newsroom (`https://www.apple.com/newsroom/...`)、Toyota 日本 Newsroom (`https://global.toyota/jp/newsroom/toyota/...html`) 和 Samsung 韩国 Newsroom (`https://news.samsung.com/kr/...`) 的公开文章页；自动确定市场。仅采集正文，不把标题或摘要冒充正文，不自动绕过来源限制。海外文章需指定 `--model` 才能语义分类。每条依据含原句、正文行号，不核实作者的投资判断。

没有链接时用 `news-and-market-data --workspace my-data theme --stdin`，直接粘贴多行正文并结束输入；短文也可用 `theme --text "正文"`。UTF-8 管道上限 256 KiB。原文只存入本地工作区，按原文 SHA-256 返回 `article_id`；`theme paste:<摘要> --offline` 可重新清洗。`tagged_leads` 记录显式公司标签后的公司说法以及原句、行号；产品主体与可能用途不代表已获批或成交。未提供的来源、作者、发布日期不补写。

海外粘贴原文须指定证券名录所属市场，如 `theme --stdin --market JP --model <本机模型名>`。海外粘贴 ID 包含 `paste:JP:` 等市场前缀；官网文章以完整 URL 的哈希区分，原 URL 可直接用于离线回放。模型分析记录 `model_calls` 和 `coverage`：`directory_unavailable`、`no_matched_issuer` 均表示未实际调用模型，`no_selected_evidence` 为实际分析后未选中依据，`partial` 为存在证据拒绝，`model_output` 为有通过证据校验的候选。证券名录变更后须重新进行语义分析。

无标签正文可用 `theme --stdin --model <本机模型名>`。中国市场模型结合原句判断每个分句，三个字及以下的证券简称需要正文代码或小节标题佐证。海外由模型先识别实际业务主体，再匹配市场名录，不把股票简称子串提示给模型。日、韩原句直接提取主体和类型；美国入口采用独立主体识别、类型判别和对标证据抽取，以减少格式偏置。对标必须有原文基准及比较维度。允许借助已核验官网发布者和标题理解省略主语。`span` 是原文分句，`quote` 是完整上下文；未选中不代表原文不存在。仅使用本机 Ollama (`127.0.0.1:11434`)，不自动下载模型。整篇上限 100000 UTF-8 字节；多阶段判别会增加推理次数。`theme <URL或paste:ID> --model <模型> --offline` 读取相同正文、模型、提示词和名录的已存结果，不再推理。
美国正文中，已识别的经营主体明确说自身将采取行动（`主体 + will + 动词`），或当期公告明确披露将来事项（`announced that … will …`），以预期发布，不当成已发生。韩国对标须能在原句中验证基准的显式比较关系（如 `기존 모델 대비`）；明确比前代增减的数字可作为比较维度。两个公司同现或协同不构成对标；隐式类比可能不发布。
已核验发布者的正文若明确写了产品上线日期与发布动作，也按预期处理，即使句中的语法主语是产品。
美国官网明确写出用户或开发者将能使用功能时，保留未来状态。上下文继承要求前后句描述同一业务事件，独立进行中的事项保留原有状态，明确属于另一主体的活动不得借用网页发布者的证券身份。
明确分阶段开放时，当前测试与未来公开 Beta 分别保留证据。中文小节内出现明确点名的行动主体时，以该主体为候选，避免把其他公司的产品和活动归给小节标题中的证券。
如单条上下文判别未得到完整结果，该候选不发布，并在 `semantic.rejected` 记录 `future_context_unresolved`、分句位置和主体。正文及同篇其他已经通过的结果仍可离线回放。
中美正文可在相邻段落继承前三个分句内同一事件的明确未来状态，跨段必须有可回指的原文短语。`context_evidence` 保留时间依据、位置及跨段指代。中美混合陈述按可识别分句保留各自原文 `span` 和完整 `quote`。上下文判别次数计入 `model_calls`，单列 `context_model_calls`。
中文调研稿中的相对里程碑（如“年中开始”“随后”）可以承接同一句较早分句的未来时间，前提是仍在描述同一事件。`context_evidence.span` 指明中文时间锚点的原分句；当前观测和明确已完成的事项不继承未来状态。
美国发布稿明确写出的未来转播内容保留为预期。已经开放的观看功能单独保留，不沿用未来转播的时间。
中文网页标题若以唯一匹配官方名录的【证券简称】开头，或只有证券简称和日期，可为正文省略主语的候选提供文章主题。具体业务仍须核对原句。
中文调研稿中，已观察到的经营指标和同主体历史基期数字可保留为经营描述。证据仍是有原文定位的来源陈述，采样数值不外推为全量经营数据。
若网页标题用分隔符明确点名一个可唯一核验的证券简称，允许它参与正文主体判断。明确已实现的财务金额可作为经营证据，保留原文及来源状态。
上交所同名证券可按文章披露日期和交易所退市日期区分。没有完整交易所证据、来源日期或唯一现行候选时，保留歧义。
明确标为“业绩速览”的编号小节可以沿用已核验的总标题主体。其余编号专题依正文或小节主体处理。持股重估收益归持有方，被投企业自身的报表数字仍归被投企业。验收、开始计费、股息宣派和计划支付分别保留原文。
带有【来源】前缀的调研标题，若紧跟可唯一匹配名录的证券简称和明确调研标记，可提供正文主题。明确点名另一主体的业务仍按正文判定。
带方括号来源或表情前缀的公司调研标题仍须唯一匹配官方证券名录。美国发布稿中当天开放预订与未来开始交付分别记录；中文有明确未来期间的修复预期保留原文。

从 a30 起，`theme --model` 按分句输出 `operating_statements`（原文的经营描述）、`author_comparisons`（文章明确比较的对象及依据）、`business_expectations`（未兑现的预期）。`span` 是入选的原文分句，`quote` 是完整上下文；不是已核实业务事实。对标目标保留原称，不能精确匹配证券名录时 `target_code` 为空，没有明示依据时 `basis` 为空。`shared_axes` 的共同题材不构成对标关系。旧提示词缓存需重新运行一次模型，之后支持离线按类型读回。

预期须保留原分句中的前瞻措辞；不把证券配置建议当成经营预期。相同主体、目标的比较可对应多处引文，按证券关系计数时不能直接用引文条数。

**按问题检索已保存的原文**：`evidence <文章URL或paste:ID> --question "交易协议对收购方有哪些约束？" --model <本机Qwen> --encoder <本机向量模型>`。在保存原文的同一 `--workspace` 运行。编码器可替换，不随安装包下载；加 `--encoder` 合并字面和向量候选，让同一模型按直接证据排序；不加则让模型看全文。`--field published_at_raw` 直接取源字段；单独的六位代码只找原文的精确出现，不做证券身份推断。纯数字表格没有可比较的叙述则跳过；此入口不负责行情计算、OCR 或跨文档查询。模型可返回空集，只表示未选出依据。回执含正文 SHA-256、原句、行号和召回范围；同配置加 `--offline` 可回放，不调用任一模型。

## 同一个中文对话查财报、新闻和历史数据

在独立 Python 3.15 环境安装本项目后，在终端运行 `news-and-market-data --workspace my-data research`。保持同一个窗口，输入「微软和谷歌最近一季谁的自由现金流更多？」，再输入「去年同期呢？」或「为什么？是因为数据中心吗？」。普通终端直接运行 `news-and-market-data` 也会进入问答；输入「退出」结束。历史下载等原有命令仍可单独调用。

同一个 `问题>` 下可以换题，无需模型或外部助手：

- 「看一条最新财经新闻」读中新网财经 RSS 当前带通讯社电头条目的标题、时间和原文链接，不读取或转发正文。「换成 A 股快讯」查华尔街见闻当前页前 20 条的合格免费快讯，无匹配就说明范围。两者均显示发布与查询时间，不是全网主题搜索。
- 问完微软财报，再问「那一季有提到数据中心的报道吗？」：沿用公司及实际报告期间，检索已下载新闻目录的标题等字段；不拿新闻当财报归因。
- 新安装、无缓存也能问「亚华电子以前为什么上龙虎榜？」。输入「哪些来源不用日期」看每个来源的范围和可照抄的问法，或输入「查源站 行业研报：芯片」。查询联网但不保存日档。明确指定「查本地历史：301337」或使用 `--offline` 时不会联网。输入「本地有哪些历史记录」可浏览已下载记录；旧索引仍由 `data query` 查询。
- 联网查「最新一天的龙虎榜」时，只列源站当前页中最近披露日期的记录。该日期不一定是今天，当前页也不保证收齐当天所有记录。
- 「有哪些历史来源」「把 2024 年 1 月 5 日的龙虎榜下载下来」：先读已有日档；需要联网下载时先确认，再校验读回。`research --offline` 禁止联网。

源端结果区分业务日期、查询时间和本次范围。源站忽略筛选、返回拒绝页、结构改变或读取失败时不会用本地记录或零条结果冒充源站成功。维护者可在导出的源码目录运行 `python tests/smoke_undated.py --live /path/to/news-and-market-data`，对独立安装包逐来源执行冷启动探测；不在日常离线单元测试中访问外网。

GLD 的 `matched` 是本次月窗口实际匹配的日线数；`rows` 只显示最新 20 条。新闻联播按栏目页上可核验的整期标题及链接计数，不把分段节目计入。

未设置联系方式时，问答会先看本机有没有这次能读的财报。有记录才提示输入「离线」；只有一家时可以先看它的数字，不给两家排名。想下载则输入自己的联系信息，直接回车取消，不会联网，也不必重启。回答先列所问指标、金额和报告期间，再列计算和申报出处。

不需要模型或 API Key。联网时输入自己的英文机构名或姓名及真实联系邮箱，或预设 `SEC_USER_AGENT`；联系信息仅用于发给 SEC 的请求，不写入财报缓存。只支持一至两家有可核验美元现金流标签、提交 10-Q/10-K 的公司。可用证券代码；常见科技公司支持中文名。无日期时取能核实的最近共同期间；无共同期间则分别列出，不排名。自由现金流为经营现金流减去购置固定资产的现金支出，不含新增非现金融资租赁。累计数相减时显示两份披露。解释仅引当季财报或正式业绩公告，没有明确依据则回答未核实；不查电话会和新闻。

结果保存在工作区 `data/sec-research-v1/quarters.sqlite3`；`research --offline` 只查此前实际保存的期间，不会把旧缓存说成刚披露。助手可用 `news-and-market-data --workspace my-data research --json "MSFT GOOGL 2025Q3 FCF"`。不使用模型生成自由文本答案；无法识别的问法会显示支持范围。

## 用聊天助手在本机安装并下载历史数据

给有终端权限的助手发送：**“从我给你的 GitHub 发布仓库安装到独立的 Python 3.15 虚拟环境。先列出历史来源，让我选择来源和过去日期；下载到我的工作区，再离线读回并告诉我日期、来源、记录数和保存位置。”** 只从你信任的仓库和版本安装；不需要管理员权限、API Key、公网服务或第三方安装脚本。

在已解压或克隆的本项目发布目录、已激活的独立 Python 3.15 环境中执行：

```console
python -m pip install .
news-and-market-data --workspace my-data history list
news-and-market-data --workspace my-data history
```

助手也可用非交互命令。`download` 联网并保存一个指定日期；`read` 只读取本地文件，不补抓。结果有业务日期、来源网址、抓取时间、范围、是否完整、条数及校验摘要。只保存经核对的目录元数据、决议摘要或日线；不打包源站全文、研报 PDF 或训练数据。空结果、日期不符或源站错误不会覆盖此前成功的文件。不保证任意过去日期均有数据。

```console
news-and-market-data --workspace my-data history download history_fomc_2018 2018-01-31
news-and-market-data --workspace my-data history read history_fomc_2018 2018-01-31
```

## API setup / API 配置引导

Run **`news-and-market-data config`** in a terminal and choose by use: FMP US symbol data, SEC filings, public US quotes, or the official TuShare Pro news sample. A keyed source offers **already have a key / apply on the provider website / skip**. The CLI shows the official signup and key location before asking for a secret. Registration, terms and any subscription are between you and that provider. SEC and public quote paths do not request keys. No enrollment is needed to read local archives.

For FMP use [official registration](https://site.financialmodelingprep.com/register) and your account dashboard; for TuShare use [official registration](https://tushare.pro/weborder/#/login) and Personal Center → Account & Token. Return to the same guide. On Windows, input is hidden and stored in your Windows Credential Manager; replacing an existing key requires confirmation. On other systems the guide names the environment variable. Nonblank environment values take precedence in later runs; do not put keys in command-line arguments. Saving alone makes no request. Choose `y` for one sample with the newly entered key, or later run `news-and-market-data config test fmp` / `config test tushare-pro`. FMP verifies AAPL symbol metadata, **not** price or candle access; TuShare tests one broadcast date and requires the corresponding news permission.

## Try it without accounts or network access

In an activated Python 3.15 environment install the supplied wheel. For offline Windows installs put `pywin32_ctypes-0.2.3-py3-none-any.whl` alongside it. From the unpacked source distribution, run:

```console
python -m pip install --no-index --find-links /path/to/wheels /path/to/wheels/news_and_market_data-0.1.0a19-py3-none-any.whl
news-and-market-data config
python examples/make_demo.py harbor-demo
news-and-market-data --workspace harbor-demo jobs
news-and-market-data --workspace harbor-demo news read safe-qa demo:harbor-001
news-and-market-data --workspace harbor-demo filings manifest 9999999999-18-000001
```

The example creates a **new** directory with invented documents, not archived news. The job list does not execute its entries. News readback returns the text, its provenance and the `reference_cache_only` label; changing the cached payload invalidates the receipt. A filing manifest describes stored documents; it neither downloads nor verifies their contents. To test the installation, run `python tests/smoke_install.py news-and-market-data examples/make_demo.py`.

## Query stored data, not providers

For a retained hot crawler job, run `data index hot --source-root ARCHIVE --selector JOB_ID`. The archive contains crawlers.json and data/hot/BOARD/rows.parquet. The selected job must have its own board. This uses the local DuckDB CLI; no OpenCLI session, browser or live feed is started. Rebuild explicitly after a crawl. Only mapped engagement, quote and holding fields are projected in addition to content. Legacy numeric zeros are not proof of a measurement.

Use `data query hot --selector JOB_ID --words TEXT` for rows, or `data summary hot` with the same filters (without pagination) for counts, undated rows and first/last stored days by job and board. Date filters use the shard created_at day, which can be a capture day; it is not necessarily publication time. Counts describe retained keys per scope, not independent reports or unique events.

`data list` shows the exact dataset names and locally prepared selections. `data index DATASET --source-root ARCHIVE [--selector PARTITION]` prepares a **private copy of selected record fields**, not a history download. `--workspace` selects the index destination and precedes `data`. Use a local, trusted directory outside the export; do not distribute its `data/record-index-v1/`. Preparing a selection again atomically replaces just that selection. No incremental freshness guarantee: results identify the selection, source root and index time. Missing input is an error; never fetch it on a miss.

`data query DATASET [--key KEY | --label LABEL | --words PHRASE]` works without a date. Filters can be combined with `--since`, `--until`, and `--selector`. Omit the selector to search **all prepared selections** for that dataset (overlapping selections may return the same source observation). Results carry the record key, source data and material fields. `--words` searches a literal token phrase in the projected identity and text fields (including Chinese characters), not arbitrary JSON. Continue a bounded page with `--offset NEXT_OFFSET` against the same unchanged snapshot. Once prepared, querying needs only SQLite, not a provider, the original archive or a Parquet reader. Local caching, indexing, and returning data do not grant new training or redistribution rights.

```console
news-and-market-data --workspace my-index data index sec-filings --source-root harbor-demo
news-and-market-data --workspace my-index data query sec-filings --words "twelve chairs"
news-and-market-data --workspace my-index data index coinglass_replay --source-root /path/to/k-atana
news-and-market-data --workspace my-index data query coinglass_replay --label liq-BTC --limit 2
```

| Dataset | Input selection for `data index` |
| --- | --- |
| `markets17`, `jin10-flash`, `jin10-detail`, `domestic-documents`, `domestic-originals`, `sec-filings` | Local press checkout. Omit selector for the reviewed inputs. Detail review exposes metadata only. `domestic-originals` verifies dated PDFs; install the pinned PDF extra before indexing for text extraction. `sec-filings` includes stored primary and exhibit text where present. |
| `weather`, `training`, `cctv-early`, `bilibili`, `entertainment`, `social` | Local press checkout. For versioned training releases select the full release-directory digest. Weather indexes keyword occurrences, not measurements. Broadcast locators, scheduled releases, popular picks and social snapshots retain their separate meanings. |
| `coinglass_replay` | Local market checkout. All series from the supported frozen bundle or one exact label such as `funding-BTC`. Retains overlapping observations/revisions; not a PIT entitlement. |
| `macro_global`, `commodities`, `usshare` | Local market checkout; exact directory partition suffix, e.g. `GLD`, `GC_F`, `ETHE`. Prior file versions remain separate records. |
| `ashare`, `crossmarket` | Local market checkout; one flat PIT filename stem such as `index_daily_pit`, or one CrossMarket bar stem such as `10#EURUSD`. |

Preparing Parquet selections requires the `duckdb` CLI with `-jsonlines` (tested on 2.0) on PATH. Snapshot preparation uses SQLite 3.43+ with FTS5. The package includes neither source records nor prepared snapshots.

## Find a source without fetching data

`news-and-market-data --workspace my-market sources --market us --type snapshot` lists the US screener, local import, and US watchlist separately. Omit either filter to broaden the query. Use `sources --help` for markets and data types (including `article`, `flash`, `announcement`, `research`, `policy`, `bars`, `options`). `china` covers mainland content; `a` also includes mainland financial context, not necessarily ticker-specific coverage. Unreviewed registrations retain coarse regions: `global` does not mean every market.
`--type news` groups articles, flashes and RSS listings without treating headlines as article bodies. For only full news article entries use `--type article`.

Each JSON row includes the command template, scope, fields where defined, delivery and local prerequisites. `local_receipt` describes the selected workspace's last saved snapshot; `last_success_at` is the observation or import time, not a quote time. `field_nonnull` counts observed values. A missing, incompatible or invalid receipt does not imply an offline provider. Stdout-only readers have no persisted success timestamp. `--include-registered` includes inventory-only rows with no command. Counts are capabilities/registrations, not unique vendors. No credentials are displayed, network probes run, snapshots refreshed or news indexes built.

## Fetch current financial news

```console
news-and-market-data news latest article
news-and-market-data news latest flash
```

`article`: 中国新闻网's current finance RSS leads to an original article page. `flash`: 华尔街见闻's A-share rolling page also contains overseas items, so the reader selects the first free item containing an explicit mainland-market reference (such as A股 or 内盘期货) in the current 20; this filter is not comprehensive. A flash may have text but no separate title.

Each network command prints one JSON object to stdout. `article` reads the current section and one publisher detail; `flash` reads only the rolling list. `published_at` is the publisher's time; `fetched_at` is the observation in UTC. Requests do not use a workspace, cookies or keys, follow redirects, paginate, schedule work or write to an archive. No fallback to a cached title or summary on failure. Publisher content is not licensed by this package for training or redistribution.

`news sync-china` separately archives mainland-related headline metadata from the China News finance RSS and the first title-search pages for 虚拟货币 and 稳定币. `news search-china finance 商务部` and `news search-china crypto 虚拟货币` read the workspace without network. In Chinese dialogue: `本地财经新闻：商务部` / `本地币圈新闻：虚拟货币`. The title must identify a mainland subject; this deliberately misses ambiguous and overseas-only headlines. Search dates are directory creation days, not exact publication times. Original URLs deduplicate repeated observations; changed headline metadata gets a new version. A source error is reported separately from zero matches. No scheduler, article bodies or historical completeness guarantee.

`web3 sync` reads separate source snapshots: PANews industry headlines, Ethereum Foundation posts, FISCO BCOS published software releases, and selected definitions from upstream Ethereum, Bitcoin and FISCO documentation. `web3 sync --source gas` refreshes one input. `web3 search FISCO --region china` reads project releases and reference material; `research --offline "Gas 是什么？"` reads a local protocol excerpt. `--kind reference|release|industry|announcement` separates the four record types. Global feeds do not enter the domestic news archive. A successful refresh replaces only that source's bounded snapshot; this is not historical backfill. Reference read time is not publication time.

## Read a current document

```console
python -m pip install --require-hashes --only-binary=:all: -r pdf-requirements.lock
news-and-market-data documents latest announcement
news-and-market-data documents latest industry
news-and-market-data documents latest strategy
news-and-market-data documents latest policy --text
```

Each run selects one document. The default JSON receipt gives the status, identity, request count and downloaded bytes. `full_text` includes the extracted text length and digest; pass `--text` on the same invocation to also print the body. `directory_only` gives a reason, not a successful text capture. An HTTP or format error can instead exit nonzero. The PDF extra extracts text layers, not chart images, scans or attachments. No retries across older dates, pagination, database writes or local document cache.

## Use your own workspace

Workspace defaults to the current directory. Supply `crawlers.json` for job discovery, `data/ops/body-cache-2018-{safe-qa,voa-markets}/job.sqlite3` for news, and `data/ops/sec-filings/<accession>/manifest.json` for filings. The example generator documents a minimal compatible schema. Installation does not create these inputs or start a service.

`news read safe-qa KEY` needs no date. The first lookup builds a local SQLite key index in that archive (write access required); later unchanged lookups are read-only. A hit verifies its original batch. A miss reads no article payload. Changed captured checkpoints are indexed automatically on demand; an invalid batch or duplicate key fails rather than publishing an incomplete index. No news acquisition or second copy of the body is involved. For read-only distribution run `news index safe-qa` (or `voa-markets`) on the writable copy first. `news read safe-qa KEY --day YYYY-MM-DD` continues to work without an index.

For market feeds, install Node 22.19 or later and obtain the unmodified `default/datafeeds/` files separately from [OpenAlice revision 01919e97](https://github.com/TraderAlice/OpenAlice/tree/01919e97295211a0c0376c81177e63ea9d2cd994). Put them under `<workspace>/.tools/openalice-01919e97/default/datafeeds/`, preserving exact bytes. Pass a Stdio JSON v1 request on standard input to `news-and-market-data --workspace <directory> market feed eastmoney`; for example `{"protocol":1,"method":"getConfig","params":{}}`. Missing or modified scripts stop the call. Live requests require provider access; FMP requires your own `OPENALICE_FMP_API_KEY`. No provider key is needed for the offline example.

## Screen US-listed securities locally

```console
news-and-market-data --workspace my-market market refresh-us
news-and-market-data --workspace my-market market screen-us "mcap > 100b and change_pct > 3 and volume > 10m"
```

Refresh downloads the [Nasdaq stock screener](https://www.nasdaq.com/market-activity/stocks/screener) export once. It replaces `data/market/us-screen/latest.sqlite3` only after parsing succeeds. Edit the rule and rerun **screen-us** without refreshing; it reads only the local database. The universe is the securities in the returned export, not guaranteed to be common shares. `observed_at` is the local observation/import time, not a quote time. No history, order submission or estimate of fillability. No market data is bundled or relicensed.

Fields: `mcap` (USD), `price` (USD), `volume` (shares), `change_pct` (3 means 3%). Use comparisons, including chained comparisons, `and/or/not`, parentheses and lowercase `k/m/b/t` for thousand through trillion. Results are sorted by source symbol; `--limit` changes displayed rows, not `matched`. `missing` counts nulls. Unknown comparisons alone never qualify; fields absent from a source produce an error.

In a separate workspace, `market refresh-us --yahoo-file quotes.json` imports a saved first-page Yahoo Most Actives response you have permission to use. It replaces rather than joins the Nasdaq universe. Available additional fields: `pe` (trailing), `relvol_raw` (session volume / three-month average **full-day** volume), `afterhours` (vendor post-market change in percent, with a matching regular-session date). `relvol` adjusted for the time of day is not supplied. `source_rows`, `provider_total` when supplied, and `securities` distinguish returned page size from eligible USD US equities. Import time does not renew old quotes.

## Current watchlists by market

```console
news-and-market-data --workspace my-market market refresh a 600519-CN 000858-CN
news-and-market-data --workspace my-market market refresh us MSFT AAPL
news-and-market-data --workspace my-market market refresh hk 700-HK 9988-HK
news-and-market-data --workspace my-market market refresh crypto BTC-USD ETH-USD
news-and-market-data --workspace my-market market screen us "0 < pe < 30 and relvol_raw > 0.1 and last_post_pct > 0"
```

Each refresh replaces only `data/market/watchlists/<market>/latest.sqlite3` after validation. It accepts 1–8 distinct provider symbols; it does not enrich or replace the broad US universe. `screen` never fetches. CNBC stock quotes are limited to supported CNY Shanghai/Shenzhen, HKD Hong Kong and USD US listings. `pe` is TTM; `relvol_raw` is session share volume divided by CNBC's displayed 10-day average daily shares, **not** a same-time-of-day comparison. Price and market cap are in the market's local currency.

For US symbols `last_post_pct` uses Nasdaq's latest published after-hours consolidated price and its own regular close. Results include `post_price`, `post_close`, and the report's `post_time` (ET); it may be a prior session. `afterhours` additionally requires the regular quote and report to match on date and close price. Other markets have no US-style post field. Coinbase USD spot `volume` is base units over 24h; `relvol_raw` is that volume divided by the 30-day aggregate / 30. No stock PE, after-hours or market cap on this spot feed. Coinbase stats expose no trade timestamp; observation time is not trade time. No candles, schedules, credentials or orders.

## Collector source

`collector-inventory.json` enumerates registrations, implementations and operator tools, **not** a count of independently working feeds. `news latest` is included in the wheel. Additional standalone collectors are in `collectors/` in the source distribution; see `collectors/README.md` for prerequisites. Browser sessions, paid credentials, private schedules and cached datasets are not included.

Build from this source directory with `uv build --offline` using uv 0.13.7 (or a compatible Python build frontend with `uv_build` available). Source and examples: see `LICENSE` and `NOTICE`.
