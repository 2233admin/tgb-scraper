# news-and-market-data

新闻与市场数据工具。新闻、快讯和可核验的正文是核心，也处理公司公告、研报、政策公文、股票和数字货币行情。保留一个仓库，按数据用途提供入口；来源和市场是独立维度，不按网站所在地拆仓。

[六域本体与历史证据契约](ontology/README.md) 用离线案例验证来源、事件和工具运行，不需要启动采集服务。

## 许可证

本项目代码以 [Apache License 2.0](LICENSE) 发布。注意：仓库中的数据文件、语料与第三方引用各有独立的来源许可，见 `ontology/README.md` 与各数据源说明；OpenAlice 上游脚本沿用其 AGPL 许可证，不随本项目重新分发。

## 目录与入口

根目录保留可直接运行的采集脚本、共享模块及在线任务使用的配置。历史采集计划和核准清单在 `config/history/`，候选源在 `config/candidates/`，不自动参加采集。自定义历史命令显式传入 `--plan` 时使用新路径。

`nmd_runtime/` 是可安装命令的实现，`rust-data/` 负责 Rust 数据处理。`tests/` 放 Python 回归测试，`fixtures/` 放冻结输入和预期结果。根目录执行 `python -m pytest -q tests`。只有确认映射行为应改变时才运行 `python -m tools.record_freeze` 重录样本并核对差异。

## API 配置从这里开始

运行 `news-and-market-data config`，按用途选择。FMP 和 TuShare Pro 显示官方申请链接、领 Key 的位置和验证范围，可选「已有 Key / 去官网申请 / 跳过」。取得 Key 后回到同一向导。Windows 隐藏输入，保存到当前用户凭据管理器；其他系统使用环境变量。美股公告和公开行情不要求注册。

公开版 `config set fmp` / `config set tushare-pro` 可直达录入，`config sec` 查看 SEC 联系头，`config us` 查看免 Key 报价。私有入口只存在于维护仓库：`python -m news_and_market_data config set jin10` 或 `config set tushare-replay`。已有维护端凭据无需迁移，不能把官方 Key 和中继 Key 混用。

保存后选择 `y` 测刚输入的 Key；回车跳过。`config test fmp`、`config test tushare-pro`、`config test tushare-replay` 独立测试当前生效凭据。金十只在维护仓库运行 `python -m news_and_market_data config test jin10`，按已有账本预留一次快讯调用。连接测试不启动历史采集。

## Python 3.15 入口

在源码目录运行 `python -m newsroom.and_market_data --help`（也可用 `uv run --no-project --offline --python 3.15 python -m newsroom.and_market_data --help`）。四个入口复用现有数据和适配器：

```bash
python -m newsroom.and_market_data jobs --market global
python -m newsroom.and_market_data news read safe-qa safe:11024
python -m newsroom.and_market_data filings manifest 0001108524-26-000258
python -m newsroom.and_market_data market feed eastmoney  # stdin/stdout: OpenAlice Stdio JSON v1
```

前三条只读本地配置或缓存。`filings manifest` 不重新下载；`market feed` 是否联网取决于输入的行情请求。从仓外可用 `python -m newsroom.and_market_data ...`（先把仓库根加入 `PYTHONPATH`）。产品更名不迁移已有 `data/`、Windows 凭据名、旧脚本或调度路径；研报、公文和其他尚未迁到新命令的能力仍使用下表中的专用脚本。

## 准备可分发版本

维护者在本仓运行 `python -B release_tooling/export_product.py ../news-and-market-data-source`（目标必须不存在）。进入导出的新目录后用 `uv build --offline` 构建源码包与 wheel；不要把本工作目录或 Git 历史直接公开。安装和离线示例见[发行版指南](release_tooling/templates/README.md)。清单中的注册项不等于随包提供的采集器，具体见[采集器范围](release_tooling/templates/COLLECTORS.md)。

## 脚本地图

| 模块 | 脚本 | 作用 |
|---|---|---|
| 抓取核心 | `scrape.py`, `worker.py`, `run4.py` | 发现帖子、原子领页、并发抓取、断点续传 |
| 新闻来源 | `news.py`, `sources.json`, [数据源目录](docs/SOURCES.md) | 资讯采集配置和按市场、采集方式分组的清单 |
| 浏览器 / PDF | `browser_fetch.py`, `cookie_pump.py`, `pdf_text.py`, `pdf_urls.py` | 登录态读取、浏览器抓取、公告 PDF 正文 |
| 平台热度 | `social/dy_index.py`, `social/dy_search.py`, `social/xhs_index.py` | 抖音热点与关键词、小红书探索页 |
| 数据处理 | `prepare.py`, `dedup.py`, `split.py` | 增量预处理、MinHash 去重、切片 |
| 运维检查 | `status.py`, `verify.py`, `span.py`, `gen_sources.py`, `cursor.py`, `dead.py`, `purge_dead.py`, `find_future.py`, `sample.py`, `names.py` | 状态、校验、信源表和数据检查 |

脚本保持根目录平铺，因为多个入口共享 `scrape.py` 和 `browser_fetch.py`；再拆子目录会增加导入和启动路径配置。

`catalog/` 只维护数据集归类；[数据源目录](docs/SOURCES.md) 是生成结果。`sources.json` 与 `crawlers.json` 仍分别供资讯和热点任务读取。新增或调整来源后运行 `python gen_sources.py` 更新目录，运行 `python gen_sources.py --check` 检查是否一致。独立入口（例如 `social/dy_search.py` 的 Kaze 搜索）不计入这两份采集配置。

数据源目录区分国内、海外与跨市场、无固定市场、待核对。未限定市场的通用信息流不算待核对。覆盖表另按[国内](catalog/china/coverage.md)和[全球与跨市场](catalog/global/coverage.md)列出已登记、已接 Rust 和待盘点的数据类型，不作运行健康判断。

## 用法

```bash
python run4.py 4 bbs 1000000 1.5 anon  # 4 个进程抓论坛
python news.py                         # 跑全部新闻源
python news.py --source <id>           # 跑一个源
python -m social.dy_search                  # 跑内置关键词
python -m social.xhs_search 投资 创业 AI创业  # 采一批关键词搜索结果
python status.py                       # 看进度和死源
python verify.py --check               # 校验 data/parquet 全部分片；不带 --check 只统计、抽样末文件
python -m backfill.official_2026      # 建 2026 官方新闻清洗快照，不覆盖 data/parquet
python -m social.index                # 蒸馏小红书/抖音快照为资产热度，见顶后回撤对照
python market_links.py                # 算境内资产对美股/美元/原油/美债的传导相关
python -m backfill.cninfo --start 2026-01-01 --end 2026-12-31 --limit 2000  # 巨潮公告全文回填
python -m backfill.news_deep csrc      # 证监会要闻 2006 年至今
python corpus_report.py                # 语料深度盘点：按年、有无日期、有无正文
.\start_history_job.ps1 markets2018    # 2018 年市场新闻断点续采；报刊目录、证券频道、央行事件分开
python market_body_cache.py run safe-qa          # 从已提交日期向前缓存 2018 年外汇局答记者问完整文字；不进入训练包
python market_body_cache.py run voa-markets      # 中文市场新闻，单独参考缓存
python market_body_cache.py status safe-qa       # 离线按正文哈希核验篇数和实际日期
python market_body_cache.py read safe-qa safe:11024  # 离线返回原文、日期、来源与回执
python finance_history_read.py --topic 国内期货 --day 2018-03-27 --limit 3  # 离线读回原栏目、分类依据和原文链接
python finance_rights_queue.py --release <训练包摘要>  # 三路财经目录按缺月排下一批待核稿，记录审核后续排，不收正文
python weather_index.py build          # 离线整理天气词命中，输出数据清单路径；不复制新闻正文
python weather_index.py query <清单路径> 北京 --day 2024-07-01   # 按标题片段或主题及报道日期查本地出处
python -m hot.crawler --run-all        # 跑一遍 crawlers.json 里的 opencli job
python -m hot.crawler --port 8787      # 本地热爬虫服务（配置改动即时生效）
python -m newsroom.and_market_data data index hot --selector eastmoney-kuaixun
python -m newsroom.and_market_data data query hot --selector eastmoney-kuaixun --words 降准
python -m newsroom.and_market_data data summary hot --selector eastmoney-kuaixun
```

### 热任务离线查询

在已有 crawlers.json 和 data/hot 的目录运行。索引时需要本机 DuckDB CLI；用 --source-root 指定其他采集根，命令前的 --workspace 指定私有索引根。--selector 是任务 ID，不是关键词或目录名。同一板块对应多个任务时无法判断行的归属，拒绝覆盖旧快照。每次抓完后按需再执行 index，query 和 summary 不触发抓取、更新或登录。

任务 fields 决定保留哪些互动、行情和持仓指标，不必另填包名。查询按当前字段映射投影，未配置的指标不展示；旧分片中已映射字段的零值未必是实测零。按 --words、--key、--label（板块）、--since、--until 过滤，可不指定任务跨已建快照查询。summary 按任务和板块统计全部命中、无日期行及首末日，不受分页影响。日期取分片 created_at 的日历日，可能是采集日，不是可回测的发布时间。行数是各任务保留的去重键数，不是独立新闻事件数。

## 热任务观察序列（独立数据接口）

从仓库根运行 `cargo build --locked --manifest-path rust-data/Cargo.toml -p feed-core --bin hot-series`。Python 依赖同热爬虫；可用 `TGB_SERIES_WRITER` 指定已编译的程序，运行 `python -m pytest -q tests/test_hot_series.py` 验证。以下示例只读原始批次、写单独的序列，不访问平台。使用与采集时一致的字段配置。

```python
from datetime import datetime, timedelta, timezone
from pathlib import Path
import os
import acquisition_cache as cache
from crawler_jobs import load_jobs
from hot_series import export_batch, read_attempts, read_window

job = next(j for j in load_jobs() if j.id == "xiaohongshu-feed")
writer = Path("rust-data/target/debug") / ("hot-series.exe" if os.name == "nt" else "hot-series")
root = Path("data/hot-series")
for receipt in cache.recent(cache.DEFAULT, "hot:" + job.id, limit=20):
    export_batch(cache.DEFAULT, job, receipt["id"], root, writer=writer)
end = datetime.now(timezone.utc)
if (root / job.id).is_dir():
    print(read_attempts(root, job.id, end - timedelta(days=1), end))
    print(read_window(root, job.id, end - timedelta(days=1), end).num_rows)
```

- 只导出显式指定的批次。示例只投影最近 20 批，不保证覆盖整天。每批一个不可覆盖文件，按任务和 UTC 采集日分区；重放同批次验证头信息，字段映射冲突须另选版本目录。请勿把不同归档或不同映射混入同一目录。写入失败可以用原回执重试。尚未做文件合并或后台导出。
- 观察身份为 batch_id 和原始 ordinal。按 job_id、scope、item 对齐的前提是任务的 key 真能识别同一对象；标题或排名不能证明永久身份。空标识不拼接。相同时间用批次键和行号稳定排序，不推断先后因果。
- observed_at 是回执 captured_at（UTC 微秒），不是发布、入库或交易可用时间。仅已配置时区的新闻任务解析发布时间。行情日与财报期只保留原始值。窗口左闭右开，要求带时区；read_attempts 读文件尾区分空、错误和成功，read_window 只返回观察行。没有回执不等于采集成功。
- 未映射、缺失或无效数字均保留空值；无效的非空字段记入 invalid_fields。万和亿换算到基本单位，比例百分号保留百分点数值，累计计数不做差分或强制单调。原文版本和原始单位可按批次与行号返回缓存核对。

## 回执增量处理与证据查询（源码工作区）

从仓库根运行。使用 Python 3.12+ 和上一节的热任务依赖。新闻直接读 data/acquisition-cache.sqlite3；热任务另需将 TGB_SERIES_WRITER 设为编译好的 hot-series 绝对路径。以下命令中 --workspace 可以放在 pipeline 之前以选择其他数据目录。公开精简发行包不含此入口。

```sh
python news.py --source cn-cankaoxiaoxi-rss
python -m news_and_market_data pipeline sync --source news:cn-cankaoxiaoxi-rss
python -m news_and_market_data pipeline today --limit 10
python -m news_and_market_data pipeline sync --source hot:xiaohongshu-feed --watch 60
python -m news_and_market_data pipeline window xiaohongshu-feed 2026-12-15T00:00:00Z 2026-12-17T00:00:00Z
python -m news_and_market_data pipeline rows --status pending --limit 10
python -m news_and_market_data pipeline audit
```

today 只读同步后有明确发布时刻的记录，按北京时间从今天零点到当前时刻倒序返回。重复观察只显示同一来源同一条目的最新一次。仅有日期、缺失时区或未来时间不计入；数据量超过一轮时继续同步。旧版已投影但没有发布时刻的行不会被猜测补齐。

sync 只处理已经采集的回执，每轮默认 100 批，--limit 1 至 1000，--watch 按秒轮询。默认不联网，保留文本为 pending/local_only。授权某个来源向指定接口发送文本后才为该来源加 --allow-external；密钥和额度见下节。传输失败保留 pending，停止本轮并非零退出；修复后重跑同一命令。采集失败和空批次是已有的历史记录，不是要求再次访问站点。用 attempts 替代 window 查热任务批次，用 compact 替代 window 生成相同区间的副本。迟到数据或校验不符会回读原分片。不要删除原分片、覆盖回执或在同一目录切换采集库。

派生库是 data/pipeline.sqlite3。同一来源、清洗接口、模型、规则及相同正文可复用已完成分类，观察次数不合并。trace BATCH ORDINAL 返回原字段、引文、偏移、来源和观察 ID；related OBSERVATION 返回前后七天内按文本召回的候选及理由，不自动合并事件。import-replay INPUTS.json REPLIES.json 可离线校验并导入已保存的标题和模型回包；无观察时间时须显式给 --observed-at，旧格式需 --input-sha256。audit --gold FILE 的人工标注为 JSON 数组，每条含 batch_id、ordinal、sha256、label；--min-coverage 针对所有输入，--min-accuracy 只针对已分类且有对应标注的输入。缺少相应分母不通过阈值。

review FILE 接收按顺序排列的 JSON 数组，格式见 nmd_runtime/knowledge.py 的 adjudicate。命令行不接收 linked_at 和 known_at，两个时刻由写入时钟指定。先登记 node（事件另需 occurrence），再登记 claim，以 evidence 的 observation 和 locator 指向实际证据，最后由具名 reviewer 提交 decision。单个文件全成或全退；更正时以 withdraw 撤销原断言、另立断言。facts --valid-at ISO --as-of ISO 只返回在指定业务时间有效、在知悉时间前已获支持并接受的断言，冲突标 disputed。ISO 时间必须带时区，JSON 内时刻为 UTC 微秒。采集时刻、知识入库时刻和可交易时刻不能互换。

## 热任务语义清洗（显式调用）

清洗输出按 `batch_id + ordinal` 对回每次观察。`fact_rule=literal-v1` 的 `facts` 仅从 `labeled` 的最终引文摘录候选：紧邻六位代码的中文或英文名称、括号内或带证券/股票代码标记的代码、完整公历日期、金额、百分比及基点/百分点。`raw` 等于所选 `field` 原文的 `[start:end]`（Python Unicode 字符，下标从 0 起，右侧不含），`number` 和 `unit` 都保留原字。前置货币符号作 unit，英文量级另存 scale（如 $134 Million），不推断币种或换算。分歧、无效引文、没有匹配均为空数组。名称未做实体消歧，日期不是发布时间，方向词不推导正负号；不能把这些片段直接当作已核实事实或交易信号。

Python 3.12+，复用 httpx 和 Arrow。默认只读本地回执，不需要密钥，不会向模型发请求。开启分类只需选择一种方式：

- HTTP：设置 TGB_CLEAN_ENDPOINT（完整的 OpenAI 兼容聊天补全地址）、TGB_CLEAN_MODEL、TGB_CLEAN_API_KEY，再为允许发送的单个来源运行 pipeline sync --source SOURCE --allow-external。使用 HTTPS；仅本机回环地址允许 HTTP。不跟随跳转，不从 OMP 取密钥。凭据只放进程环境。
- Agent：宿主执行 await pipeline.sync(root, source, external=True, complete=callback, model=route)。callback 是异步函数，接收路由名、提示词和临时编号到原文的映射，返回原始响应文本。它自行决定使用哪个服务，不需要 HTTP 配置。切换后端使用不同 route，避免复用旧结果。

每组只请求一个模型；同批相同原文只发一次。默认每组 8 条、并发 4、每分钟 60 次；格式错误可能拆小组重试，实际费用按提供方的输入、输出、缓存和分组计。401、403、429 停止新请求。只发送临时行号和正文（空时用标题），先审核敏感内容。没有唯一原文引文、判断不确定或超过 4000 字符的记录进入 review；空文本为 empty；传输失败为 pending。标注不覆盖原文，不能当作已核实事实。

默认分类要求公告、正式决定、公文或财报等明确披露依据。普通活动、上市动态、评论和行情不因提到机构就算正式披露。回放只识别已登记的两版提示词，保留原始规则摘要。

清洗器接受含 items 的 JSON 对象或顶层数组，可带单个 json 代码块（含大小写、无语言标签、前后普通说明）。不合并多个代码块，不从附带的另一份 JSON 猜结果，不替模型修改引文。model_labels 保留模型各自判断，invalid_models 指出未提供有效证据或回包失败的一方。

已存公开标题可用 `python -m tools.replay_semantics inputs.json omp-replies.json --review-only` 离线复核。输入 rows 中每行包含唯一 title、source、url；回执保存原始输入文件字节的 input_sha256、prompt、routes（角色到模型）、inputs（按组有序编号）及 replies（每项含 index、role、id、content）。旧回执缺摘要时必须另传原始可信的 `--input-sha256`。输出为 JSON，summary 统计全部行；去掉 --review-only 可读全部明细。retry_groups 给出需重投的组和模型，不会把意见分歧当作格式错误重投。显式指定 split_invalid=True 时，只对无效回包的模型拆半重发，两半各至多再用一次局部编号，仍受同一预算控制。保留原始回复，重放时可额外提供 splits：每项除原有回复字段外还需 parent（原请求 ID）、ids（原行号列表）、local_ids（是否从零编号）。复核不联网、不需要密钥；摘要用于防错配，不是来源签名。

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

## SEC 公司公告（单份）

`python -m hot.crawler --sec-8k 1108524` 按公司 CIK 查询最近 30 天内最新的正式 8-K，不追溯历史、不随 `--run-all` 执行。按 SEC 公平访问规范声明 User-Agent，可通过 `SEC_USER_AGENT` 设置机构名称和业务联系信息；不自动重试拒绝或限流。发现接口为 `data.sec.gov/submissions`，附件以同一申报编号的 EDGAR Filing Detail 表为准。

成功返回 `data/ops/sec-filings/<accession>/manifest.json`。原始文件以 `.raw` 保存，提取的 UTF-8 正文以 `.txt` 保存；清单按原文件名列出类型、来源链接、捕获状态及 SHA-256。机器数据文件只列出；支持 HTML/PDF/TXT 实质附件，不跟随文内引用。已有编号不覆盖，不自动纳入训练。

## OpenAlice 原版行情工具

`python -m hot.crawler --oa-feed <eastmoney|yfinance|twse|fmp|deribit>` 将 stdin/stdout 原样交给 [OpenAlice 原版脚本](https://github.com/TraderAlice/OpenAlice/tree/01919e97295211a0c0376c81177e63ea9d2cd994/default/datafeeds)，不写入行情库、不加入 `--run-all`。需要 Node 22.19+。以下 PowerShell 命令只查询接口能力，不请求行情：

```powershell
'{"protocol":1,"method":"getConfig","params":{}}' | python -m hot.crawler --oa-feed eastmoney
```

其他方法按上游协议执行，可能联网；FMP 实际查询需要上游专用凭据。东财官方脚本的 A 股前复权与本地美股后复权是两个不同序列，不互作兜底。反向供 OpenAlice 读本地缓存仍用 `openalice_hot_bars.py`。

新检出时，从已有的 [TraderAlice/OpenAlice](https://github.com/TraderAlice/OpenAlice) Git 仓恢复至本项目（在本项目根目录执行；下例假设两个仓为同级目录）：

```powershell
$rev = '01919e97295211a0c0376c81177e63ea9d2cd994'
git -C ../OpenAlice fetch --no-tags https://github.com/TraderAlice/OpenAlice.git $rev
git -C ../OpenAlice -c core.autocrlf=false archive --format=zip --output="$PWD/openalice-feeds.zip" $rev LICENSE default/datafeeds
Expand-Archive -LiteralPath ./openalice-feeds.zip -DestinationPath .tools/openalice-01919e97
```

保留上游 AGPL 许可证，`.tools` 下的该版本不进本项目 Git；入口逐文件核对 Git blob，内容不符会拒绝运行。升级时一起更改固定提交、blob 清单和恢复目录，再跑离线验收。

## 加一个新闻源

先看类型再定位置。单个站点去 `sources.json`。批量家族、网关、cdp 和 X 去 `news.py` 的 EXTRA 分区。id 全局唯一。

| 类型 | 加到哪里 |
|---|---|
| rss 单站 | `sources.json` 的 `sources` |
| json_list 单站 | `sources.json` 的 `sources` |
| web_list 单站 | `sources.json` 的 `sources` |
| x_search 单站 | `sources.json` 的 `sources` |
| opencli 网关单源 | EXTRA 分区 (a) |
| cdp_json | EXTRA 分区 (b) |
| X 新增账号或新流 | EXTRA 分区 (c)，账号只改 `X_WATCH` |
| opencli 批量家族 | EXTRA 分区 (d) |
| json_api 接口源 | EXTRA 分区 (e) |
| AI rss 批量 | EXTRA 分区 (f) |
| 热榜 opencli | EXTRA 分区 (g) |
| gov-policy 或 cdp_html | EXTRA 分区 (h) |

加完先跑 `python news.py --source <id>` 验证抓取。再跑 `python gen_sources.py --check` 验证清单同步。最后跑 `python -B -m pytest -p no:cacheprovider -q tests/test_source_registry.py` 验证注册表。
全量验证用 `python product_check.py`（与 CI 同一入口）：全量 pytest、`gen_sources.py --check` 目录同步校验、以及运行前后已跟踪文件不变校验；任一失败退出码非零。

## 运行约束

- 并发上限 16；32 并发触发过平台风控。
- 默认匿名抓取；不保存原始 HTML。
- `worker.py` 遇到列表无帖子链接、HTTP 错误或验证页会停止，并保留当前页供下次重试。它不会回退共享游标；精华吧只有在明确超过末页且无更早待确认页时才标记完成，否则保留较早页面断点。列表有帖子但都已处理时，采集继续。
- 登录态 worker 从 `cookies.json` 读取 CDP Cookie，并按域名、路径、Secure 和过期时间匹配；host-only cookie 不发往子域，响应 Cookie 可用于后续重定向请求。Cookie 由 `cookie_pump.py` 从已登录的 Kaze/CDP 刷新；CDP 端口不可用或登录失效时，登录态抓取无法维持。
- `run4.py` 等所有 worker 退出。如果任一 worker 未完成，批次退出码为 `1`。一个 worker 停止不会中断其他 worker。
- `news.py` 先发布完整的 Parquet 文件，再记录去重状态。文件发布后、状态提交前中断，重试可能产生重复数据；不要同时启动多个新闻采集进程。
- 采集先缓存，再入库去重或补采。`data/acquisition-cache.sqlite3` 保存 `news:<id>` 的解析批次、`hot:<id>` 的 OpenCLI 记录（关键词单独记批），按返回顺序保留重复项。相同内容复用压缩对象，每次观测仍有独立回执；`empty` 是适配器返回空列表，`error` 没有数据对象。`captured_at` 是本地缓存时间，不是发布时间。`python acquisition_cache.py list --source news:toutiao` 查本地批次，`python acquisition_cache.py replay <批次ID>` 校验 SHA-256 并离线读回，不触发请求或入库。它不是原始 HTTP 归档；抖音热点词、小红书探索页等独立入口仍使用 `data/index/` 分时快照。
- 格隆汇快讯缺少文章链接时用条目 ID 补出链接，不用整份快讯列表的 URL 当编号。
- 新闻 HTTP/CDP JSON 只按 `itemsPath` 读取列表；未配置路径时读取根列表，不猜对象的第一个数组。嵌入页按登记的脚本变量或 JSON 键读取，不执行脚本；无法静态辨认或有多个匹配就报错。OpenCLI 明示 `ok: false`、或 `data` 不是记录列表时记 `error`，合法空列表仍记 `empty`。新华社参考索引发现同站已识别的 canonical 稿件 ID 与请求不符时保留失败回执，不覆盖原索引。
- [自主发现接入契约（提案）](docs/adr/0004-discovery-evidence-contract.md) 把研究问题、执行回执和独立证据判定分开；本地检索命中不自动变成补采成功。
- 本地查原文用 `python local_news_search.py --body full_text "正文中的原句"`，查固定修订的整理文本用 `--body archive_text`。这两种模式只匹配正文字段的连续字串（忽略大小写），不接受同题标题、早报引链或分词近似。结果带 `locator` 与 `material_version`；`python local_news_search.py --read-version "<locator>" <material_version>` 从存储重开该版。仅有索引、没有身份依据、用途未确定的行仍可由普通检索找到，不能作为可读全文交付。此接口面向当前本地材料，不是历史时点或训练出口。
- `news.py` 对本轮选中的资讯源不因零新增跳轮。`updated` 表示写入了新行，`unchanged` 表示解析到条目但未写入新行；`empty` 表示没有解析出条目，不能据此断言上游没有发布。`error` 单列请求或解析异常。批量采集尊重有效的 `Retry-After`（429/503）；连续五次异常后至少间隔六小时再探测。旧 `dead` 记录只有具备错误计数或重试时间证据才继续冷却。`--source` 可定向复查，不改变登记周期。
- `news.py` 的直连 HTTP 列表、正文、重定向和本轮补采按实际主机共用 `data/news-host-policy.sqlite3`。同一主机的请求起点至少相隔 1 秒；429 无有效等待提示时，从 15 分钟起逐次翻倍，最长 24 小时；429/503 的有效 `Retry-After` 不会被本地上限截短。冷却期结束只放一个恢复请求。收到 401/403 后停止自动访问；确认授权后才用 `python -m newsroom.host_policy --release-reviewed <主机>` 恢复。旧拒绝回执未记录实际响应主机，只暂停原入口（`news:<ID>`）。运行 `python -m newsroom.host_policy` 查看暂停项。未发出请求的延期不计为解析错误或空批次。此策略不覆盖 OpenCLI、CDP 和独立回补程序，不改变登记轮询周期。
- `python source_maintenance.py --summary` 按 `news` 和 `hot` 分别对账；`python source_maintenance.py --source news:cn-wallstreetcn-live` 只读该源的最近回执。不触发采集。`legacy` 不等于本轮成功，`skip` 是配置跳过，缺成功时间、覆盖范围或断点时保留未知。
- 新浪滚动、财联社电报、金十快讯、格隆汇快讯和 MKTNews 的 `list_coverage` 独立于 `updated/unchanged`。`python source_maintenance.py --source news:jin10-flash` 只读该入口最近三个批次的比较和该源未确认的告警。各源分别推进检查点。新条目插到旧条目后面、来源时间早于上一批采集、两页无共同条目或证据损坏均需复核；重叠数只反映两次观测，即使没有异常也不证明整个时段采全。
- 金十维护视图中的 `item_reconciliation` 展示已核对的特定历史窗口，而不是最近轮询的完整性判断。`at_close` 只使用同期缓存；`retrospective` 单列实际核对时间、历史响应摘要及逐条 ID 差集。未生成回执时为 `null`。
- `news.py --source jin10-flash` 和常规轮询从金十官方 MCP 取得快讯首页。旧 `max_time` 回查不再用于新轮询；历史两轮对账回执仍在 `data/ops/jin10-backfill/`。旧 `list_coverage` 比较的是历史 HTTP 首页，不反映 MCP 完整性。
- `python -m jin10.mcp_history --pages 64` 从最早留存的官方首页回执沿原样 `next_cursor` 向前补；每页落为可搜索的 `history_rows`，不计实时覆盖，不触发公告补采。首次运行建立 `data/ops/jin10-mcp/flash-history.sqlite3`；此后常规金十轮询成功时最多续 8 页，手动单源轮询不额外扣历史次数。历史请求为实时查询保留本地日限的最后 100 次；异常游标不推进，终页不代表历史连续齐全。
- `python -m jin10.mcp_history --gaps --pages 64` 补相邻首页之间的间隔。只有两条连续快讯的原链接、原发时间和次序同时匹配才记 `overlap`；翻过前一页却没有匹配记 `no_overlap`。常规轮询在较早方向到达末页后使用同一页数预算处理间隔，已核对的间隔不重复扣额。
- `python -m jin10.calendar_replay` 只离线校验已存原页和回执，将公开指标卡按原生 ID、内容版本追加到 `data/staging/jin10-calendar/`。用 `python local_news_search.py 20261208054502135800 --json` 查实际值、前值、单位、卡内公布时间和该版本的原页接收时间。归档卡是参考数据，不算 MCP 调用、实时整窗覆盖或可训练全文。
- 金十列表里以 HTML 正文代作标题的旧快讯，普通检索按去掉加粗、换行、`span` 后的标题匹配和展示；原行及版本摘要仍按未改写的材料计算。
- 单独查询用 `python -m jin10.mcp list_flash --summary`；`python -m jin10.mcp list_flash --offline` 只读本地，即使过期也保留原接收时间并标 `stale`。`python -m jin10.mcp usage` 按北京时间显示本项目各工具的预留次数和服务端已报限标志，不是账号余额。快讯首页有效期五分钟；CLI 和采集器共享 `data/ops/jin10-mcp/state.sqlite3`，不要另起账本。该库供本项目的单一金十账号使用，离线数据按本地文件访问权限管理。
- `list_news` 和 `search_news` 只返回目录，用返回的文章 `id` 调 `get_news` 取正文。`list_flash`、`list_news`、`search_news` 的 `--max-pages N` 限制单轮页数（默认 1），只沿 `next_cursor` 翻页；`search_flash` 不翻页。`list_calendar` 返回本周日历数组；`get_quote`、`get_kline` 请求前核 `quote://codes`。保留 `structuredContent` 原字段；`received/observed` 时间不是发布时间或训练许可。
- `python -m jin10.news_history --seed 131 --pages 1 --details 20` 从指定的已存 `list_news({})` 回执向前翻；两个数分别限制单次运行新增的目录、详情请求，仍给各工具保留最后 100 次本地日额度。即使缓存过期也复用同账号、同参数的历史回执，按目录 ID 和原链核详情；中断后重跑同一命令即可。`--offline` 不取 Key、不联网。末页 `has_more=false` 只说明该游标链结束；不刷新首页、不添加定时器。普通检索 `python local_news_search.py 236986 --json` 返回参考记录和回执位置，不输出文章正文。
- 鉴权用专属环境变量 `JIN10_MCP_TOKEN` 或当前 Windows 用户的通用凭据 `cn-corpus-kit/jin10-mcp`。只发往 `https://mcp.jin10.com/mcp`，不允许重定向或配置替代端点。每工具每北京时间自然日上限 1,500 次；可用 `JIN10_MCP_DAILY_LIMIT` 下调（0 表示不发新的工具调用）。超时不退次数、不自动重试；服务端报当日限额后停用当日该工具，缓存仍可读。所需 Python 包见 `requirements-jin10.txt`。
- 格隆汇常规轮询遇到相邻两个有效首页无共同 ID 时，从本页末条 `liveId` 向旧翻页，每页 15 条、每轮最多额外 8 页，遵守同一主机冷却。补采只写跨过上一轮时间后核出的窗口内缺项，不删除历史页中消失的实时条目。`python gelonghui_backfill.py data/ops/glh-0748-reconciliation.json` 按清单核对编号和发布时间后定向补入；原页和入库回执位于 `data/ops/glh-backfill/`。
- 单次 `python status.py` 从上次巡检位置逐批检查，将异常及前后批次存入 `data/news-coverage.sqlite3`。只要有未确认记录就打印 `COVERAGE_REVIEW` 并退出 `2`，供现有 `wakeOn: failure` 巡检处理。按告警的批次 ID 用 `python acquisition_cache.py replay <批次ID>` 离线核对。核对后可用 `python -m newsroom.list_coverage --ack <本批ID> --note "核查依据"` 留痕确认；读视图或下一轮恢复正常都不会清除告警。确认不代表修复，不会触发重抓。
- 热榜维护视图读取当前任务及关键词最近一次 `opencli_records` 缓存回执，显示批次编号、缓存时间和返回行数。`captured` 不代表新增入库或全任务健康，未匹配回执仍为 `unknown`。
- 热榜任务的 `records` 字段指定返回列表。字段存在就只读它：空表记 `empty`，类型错误记 `error`，不取旁边的列表。非默认字段缺失也记 `error`。默认 `data` 格式兼容顶层数组；对象没有 `data` 时只接受 `items`、`result`、`list` 中唯一的列表，出现多个候选则报错。
- `python feed_pit.py` 仅从抖音热点词和小红书探索页的本地快照生成 `data/index/social-asset/feed-pit.json`。按快照内北京时间取样，分钟结束后才纳入；当天按 ID 聚合，标准化只用截至当天的观测。`python source_maintenance.py --source index:douyin` 或 `--source index:xiaohongshu` 核对最近分片和处理回执。重算时间不是历史可用时间；旧 `report.json` 不作 PIT 输入。
- `python -m newsroom.debug --watch` 每 5 秒只读刷新新闻和热点缓存、最近的 401/403/429、主机冷却状态及通达信回补进度；不用 `--watch` 只读一帧。`screen` 是面板刷新时间，`CACHE TIME` 是实际缓存落地时间；按 Ctrl+C 只退出监视，不影响采集。
- `python local_news_search.py 福鼎隧道 珠江补水 --limit 10` 只读本地新闻历史分片、热爬虫已保存行、批缓存、参考库及通达信/补录索引，不按金融品类过滤，不访问结果网址。四字中文词可按前后两字在同一句内相距最多 32 字匹配；引号内用空格可查同一字段中的多个词。`citation` 表示本地阅读清单的匹配条目明确链接到这条材料，不等于原文含关键词。`--order published` 按已有发布时间展示（未知时间单列在后；不作首发判定）；`--limit 0 --output <新文件.json>` 导出所有命中及定位符。保留不同媒体和内容版本，结果数不是事件数。
- `python -m newsroom.organization --align 快意电梯 江木智能 --as-of 2026-12-07T12:10:00+08:00 --note data/ops/market-theme-roundup-sample-20261207.json` 从已整理批次和指定的本地材料只读对齐。按取得时间截断，保留原句、来源、版本和行号；重复摘录合并展示并保留每次提交，不把转载次数当佐证。`本期速览` 的目录和正文标题用于划分观点章节，不与前面的公司段落串接。截图转录保留显示时间和候选关联，不据此推断原稿发布时间。数字只在语义明确时抽取，未识别的仍留原句；结果不是独立事实认证。
- 新闻时间按[O1 时间契约](docs/adr/0003-news-temporal-contract.md)区分媒体发布、条目首见和成功取得正文。`created_at` 兼容旧读者，不用于跨源对时。`python -m newsroom.temporal` 重放四源基准；本机有证据包时加 `--verify-evidence` 校验原件。
- `python news.py --source jin10-flash --followup-once` 只对本轮新增的公告线索做独立公开来源核查，不补访金十旧详情接口。历史 `same_source` 回执仍可离线查看，不表示原始事件得到独立证实。
- 单轮补采优先处理明确引用发行人公告的金十快讯。每条最多查询一页巨潮公告索引并下载一份官方 PDF；它与原有快讯补查共用两个名额。`jin10-cninfo/1` 回执记录查询条件、候选、停止原因和证据页，下载原件在 `data/ops/filing-objects/` 按 SHA-256 保存。匹配的是所引事项；未能核对、索引不全、或超出预算均不算已找到，公告落款和索引日不作精确发布时间。
- 常规 `news.py` 批次在原有金十轮询提交新增快讯后只登记公司公告线索，批次结束后执行，回执以 `poll-` 标识；不会为普通快讯追加详情请求。
- 公告署名支持“公司发布投资者关系活动记录表公告”和“公司发布《文档名》公告”。明确引用活动记录表时只查巨潮的投资者关系栏目，按 PDF 核对所引事项；不会把同公司的普通公告当作这份记录表。
- `data/state.db` 的 `jin10_poll_receipts` 留存常规批次的入口参数、识别规则版本、解析数、实际检查的新入库数、候选数、入队数与分片。`no_match` 才表示检查了新稿但零命中；`no_new`、`empty`、`parse_error` 分别表示没有新增、解析结果为空、解析失败。按 `run_id` 关联 `flash_followups` 查询后续取得的证据，不能把候选数当作找到的原件数。
- `python requirement_ledger.py --day YYYY-MM-DD` 按北京时间只读查看金十轮询、逐条补采和热榜缓存回执。`--output <新文件.json>` 导出带原链、任务和批次编号的明细。热榜按当前登记的任务、关键词与 `opencli_records` 阶段对账；有批次而维护视图仍为未知，表示维护视图缺回执。窗口内无匹配批次不能判为漏采。台账不派发任务或更新健康状态。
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
- `social/dy_index.py` 在 OpenCLI 返回失败时报告退出码和错误信息。若标准错误为空，则读取标准输出。
- OpenCLI 守护进程使用固定端口 19825。`opencli_run.py` 在守护进程或扩展连接失败时，可按调用方设置回退到本地 Chrome CDP。
- CDP 回退起的是**有界面**的 Chrome，窗口放到屏幕外。headless 会被小红书的风控页拦下（页面停在「安全限制」，SPA 不 hydrate），适配器读不到 Pinia store，只会报 `no_pinia`；同一命令换成有界面 Chrome 就能取到笔记。
- `social/dy_search.py` 通过 Windows 上已授权的 Kaze 会话采集抖音搜索，不调用 OpenCLI。采集限时 9 分钟。只有全部关键词采集成功或页面明确显示无结果，才发布正式快照。采集失败时退出非零，回执和已采部分保存在 `data/staging/douyin-search`，不进入下游。无正文的视频仅在回执中记录原排名。搜索页未显示的评论数和分享数留空。
- `social/xhs_index.py` 使用 OpenCLI 保存探索页；`social/xhs_search.py` 使用 OpenCLI 单独保存各关键词的可见笔记。快照记录的是采集时间，不是发帖时间；不保存作者或带访问参数的链接。搜索快照不是平台全量指数。
- `social/xhs_search.py` 走 `xiaohongshu search` 适配器，不走 `opencli browser` 命令：`browser` 命令只认守护进程，端口被 Windows 保留段占住时它必然起不来，而适配器认 `OPENCLI_CDP_ENDPOINT`，能直接用 CDP。适配器自己区分登录墙（`AUTH_REQUIRED`）和风控（`SECURITY_BLOCK`）并原样报出来，关键词搜索需要登录态，脚本优先用 Kaze（9222）的登录态浏览器，否则起一个有界面 Chrome。
- `social/index.py` 把平台快照目录蒸馏成资产级日度讨论量、散户情绪占比和社交热度峰值，并接价格序列算峰值后的最大回撤。信号来自推荐流和热榜的**平均互动量**，不是关键词命中数。资产登记表在 `market_data.py`，含贵金属、工业金属、能源、农产品、宽基指数、科技成长、港股、海外指数和全球宏观共 49 个标的；价格序列走 akshare 并缓存到 `data/index/social-asset/prices.parquet`，缓存命中时不再联网。政策或资金异动的日子（如 2026-11-26 起国家队拉盘）标为异端，不进基线也不参与峰值判断；社交样本不足时峰值与回撤留空，不做推断。
- `market_links.py` 用同一份价格缓存算境内标的与外部驱动（纳指、标普、费城半导体隔夜，美元指数、美元人民币、美债 10 年、原油当日）的日收益相关系数，输出每个标的最强驱动与 R²。滞后一日的驱动用中国开盘前已经收盘的那一场。
- `python tdx_news_history.py --cli <tdx-cli路径> --days 3` 抓取通达信精华资讯栏目 2、3、4：刷新各栏最新可用版，复用窗口内有缓存的非空历史版，补查缺失版。可用 `--end YYYY-MM-DD` 选择历史截止日，单轮最多 7 天；`--prior data/recovered-20261206` 可复用既有核对清单。`data/news-roll/tdx-jhzx/<run>/` 留存标题索引与逐版回执，版期不作发布时间。此命令不注册定时任务。
- `python tdx_news_continue.py --cli <tdx-cli路径> --end 2026-11-26 --since 2026-01-01` 自动逐周向前补到指定日期（两端均含），单进程串行，每次上游调用前至少等待一秒。逐版回放核对原编号和标题后才推进 `data/news-roll/tdx-jhzx/progress-2026-11-26-2026-01-01.json`；空版留证并继续，错误保留当前窗口并停止。中断后重跑同一命令续接；完成后重跑不请求上游。不会创建开机任务或改变实时轮询。
- `backfill/cninfo.py` 把巨潮公告 PDF 正文写入 `data/staging/cninfo`。它按公告 ID 跳过本轮重复项和已落盘的公告。`manifest.json` 的 `failed_ids` 只列本轮已尝试但未抽出正文的公告，失败项仍可在下轮重试。有尝试但零成功时，脚本写完回执后以退出码 1 结束；部分成功和没有新候选时仍返回 0。PageSift 的超时、启动失败、非零退出和空白正文分别记录到 stderr。
- 回填每批最多 30 条，写完一批后再检查 `--budget`（默认 540 秒）。这个预算不会中断正在处理的批次；若调度器先终止进程，本轮回执可能还没写出。历史基准 120 条全部成功、6 并发耗时 7.9 秒，不代表当前链路状态。
- 已下载的巨潮 PDF 可用 `python cninfo_pdf.py <文件.pdf>` 单独抽取。该命令需要 PyMuPDF（验证版本 `1.27.2.2`），遇到没有文字层的非空白页时另需 PageSift（验证版本 `1.7.0`）和可用的 CPU OCR 模型。它限制单文件 64 MiB、500 页。PDF 截断或非空白页识别不出正文时，命令退出 1，不输出部分正文。结果只写标准输出，不写暂存区，也不接入定时任务。
- `prepare.py` 同时读取原始语料和 `data/staging/cninfo` 中的 PDF 正文。沪深京公告列表只提供索引，不再进入预处理输出。非新闻和 PDF 正文仍按编号和楼层去重。重建时要使用独立输出目录和状态库。
- `backfill/news_deep.py` 回填有多年历史的档案。证监会要闻 3,224 条覆盖 2006-01-04 至今、3,185 条带正文；东方财富快讯 5 万条覆盖 2026-09-04 至今；国务院部门文件按窗口取，正文从文章页抽取。写盘前按文档 id 去重，重跑按已落盘的 id 续跑。
- `python relay_news.py major_news 2020-01-02 --src 新浪财经`、`python relay_news.py news 2020-01-02 --src cls --hour 9` 和 `python relay_news.py tiingo 2020-01-02 --offset 0` 手动补查一天或一个小时。前两者按北京时间，Tiingo 按 UTC 日；仅从环境变量 `TUSHARE_REPLAY_KEY` / `TIINGO_RELAY_KEY` 读取新闻密钥。达到行数上限时分小时或翻页，空页和未触顶均不证明全量。错日期、错产品或来源冲突的批次不入候选区。用 `python -m newsroom.organization --db data/ops/news-replay/candidates.sqlite3 --show <batch>` 查看材料；该库不在训练输入目录内。`content` 是未核全文的供应商文本，`description` 是描述；没有上游稿号/原链时只去重完全相同的观察，不推断原稿身份。
- `corpus_report.py` 同时显示物理行数 `rows` 和 `source_observations`，两者都不是训练样本数。观察按信源 ID、原链、可信源时间、原始标题、原始正文精确核对；跨输入目录也只计一次。同链更正单独保留，缺身份或未知正文不合并，明确的空正文可以匹配。`backfill/official_2026.py` 的 clean/supplement 写盘采用同一规则，不用另一条记录的长正文覆盖已有观察。
- `social/backtest.py` 把社交热度峰值和之后的行情接起来，按仓库的 PIT 规矩做：读原始快照、体检、ETF 价用后复权、观测日对齐到交易日、迟一天公布的数据（ETF 份额 T+1）按公布滞后前移、回撤只取峰值之后的价格、不删退市标的，结果写新版本文件，不动原始数据。
- `national_team.py` 拉完整的国家队持仓表：在交易所十大流通股东全表（300 万行）上按出资人名在服务端过滤，把中央汇金投资、中央汇金资产管理、中国证券金融三家的全部行取下来，去重后写 `national_team.parquet`。实测 40,319 行、1,594 只标的、报告期 2007-06-30 到 2026-09-30，每行带报告期和保守公布日。
- `holdings_clean.py` 清洗十大流通股东：把持有人按国家队、社保、年金、保险、外资、公募及资管、券商、信托、产业资本、自然人分类，只保留中央汇金与中国证券金融这些国家队主体，并按标的和报告期汇总持股数与占比。报告期不等于公布日，这里按季报 45 天、年报 120 天推出保守公布日，接价格时只能用公布日之后的数据。旧报告期的标会被标成 stale。
- `data/news-roll/pull_cn_news.py` 索引新华网、人民日报、求是网三家的公开文章参考，只存链接、标题、发布日期、来源和版权声明，不存正文，参考库与训练数据分开。人民日报当天版面零点后才上线，早晨取版会 404，因此按最近已发布的版面回退。求是网有的页面只给日期不给时刻，这类按 `day` 精度记日期，其余按 `second`；页面声明的可见日期必须与元数据日期一致，不一致就跳过。
- 全国新闻索引的 `articles_with_timing` 视图并列提供页面发布时间 `published_at` 和爬虫首次发现候选原链的 UTC 时间 `first_seen_at`。采集器在每个源返回本轮候选列表时记录后者，不等详情核验。详情失败后重试、重复抓取和同链接更正都不会改写这个时间；启用前已入库的文章返回 `NULL`。
- 全国新闻状态：运行 `python data/news-roll/pull_cn_news.py` 刷新。热爬虫服务的 `GET /api/v1/cn-news/status` 和本地命令 `python cn_news_status.py` 只读最近一次逐源核验记录，不触发采集。`verified` 表示配置栏目中本轮选定的候选全部核验且未到复查时间，`due` 表示该复查，`unknown` 表示没有核验记录或本轮未查完整。`checked_at` 是核验时间，`latest_published_at` 是索引内最新的来源发布时间，`writes` 计新增或变更。复查间隔是有效期，不会创建定时任务。
- 每次全国新闻刷新返回一个 `run_id`。`python cn_news_history.py --run <run_id>` 离线查询该轮的栏目、规则版本、有序候选和逐条结果。候选列表为 `null` 表示未取得列表，`[]` 表示取得列表但没有候选。没有结束回执的轮次不算成功。
- `python cn_news_history.py --as-of 2026-12-06T14:00:00+08:00` 只读本地库，返回截止该时刻各出处最后一次有证据的索引版本，以及各源最近一轮已知的候选和回执。`available_at` 取源批次完成事务内的记录时间，不采用网页发布时间。跟踪启用前没有版本的条目，须重新核验后才能进入回放。只保存索引字段，不保存正文；不同出处不按标题合并。
- 决策时运行 `python -m newsroom.decision freeze`。命令在 SQLite 固定已提交的只读视图后记录 UTC 时间，返回快照的 SHA-256；不能指定过去的时间补造快照。全国三源只进入本地参考清单。可用 `--wikinews data/history-pilot-20261127/wikinews-dated-articles.jsonl --limit 3` 同时冻结可信本地归档里的固定修订；仅接受带署名、固定原链和 CC BY 4.0 标识的行。旧稿是在本次决策时读到的资料，不代表当年可见。
- `python -m newsroom.decision export <快照SHA-256> --output <新文件.jsonl>` 校验快照后离线导出，只把 `input` 中的标题、发布日期和精度用作模型输入；`provenance` 与 `snapshot_id` 用于归因和审计。不要把整行元数据送给模型。后来的搜索结果、标签和事件归并不在导出字段内。
- `hot/crawler.py` 是本机跑的热爬虫。`crawlers.json` 里每条 job 是一次 opencli 调用加一个字段映射，把 opencli 的 JSON 记录变成语料行。服务每次请求都检查配置文件 mtime，改完立刻生效，不用重启。行落到 `data/hot/<board>/rows.parquet`，按文档键去重。`GET /api/v1/jobs` 看当前定义，`GET /api/v1/rows?board=` 读行，`POST /api/v1/run?id=` 立刻跑一个 job。取数一律走 opencli，它带了 175 个站点适配器和各自的登录态，爬虫代码不需要知道站点怎么抓。job 可以带关键词表，`argv` 里 `{keyword}` 逐词替换，`{today}`、`{today8}`、`{last_trading_day}` 填日期，`date_in_url` 让来源没给日期时从 URL 里取，单个词失败不影响其余。行上除了语料字段还带 likes、comments、shares、plays、close、volume、amount、hold_num、ratio、change 这些度量。
- OpenAlice Workspace 行情入口：`openalice_hot_bars.py`（Stdio JSON v1，只读 `getConfig` / `getBars`）。以本仓为 Workspace；日线来自 `eastmoney-us-kline` 最近一次相同标的的原始 OpenCLI 回执，仅接受明确记录 `day/backward` 的批次。不读取只有收盘价的 Parquet，不请求上游。`from`/`to` 是秒，范围左闭右开，返回 UTC 零点毫秒和真实 OHLCV；`countBack` 截取窗内末尾若干根。库不存在、未采、错口径、最新失败或旧回执无标记均返回错误。默认库 `data/acquisition-cache.sqlite3`，隔离验收可设置 `TGB_HOT_CACHE_DB`。在支持该协议的 Alice 中可用 `alice datafeed verify --entry openalice_hot_bars.py --symbol AAPL --resolution 1D` 校验；校验不注册、不绑定。
- 韭研公社从 `/study_publish` 保存正式发布列表中的标题、链接和原站发布时间。不把置顶位、预览或缺日期的记录当作正文入库。
- `data/`、`models/`、数据库和 cookie 文件不入库。
- `tests/test_hot_crawler.py` 的参数与关键词任务用例固定交易日；`tests/test_market_data.py` 的缓存保留用例将失败记录写入临时目录。

### 本地新闻自动选题

`python news_edition.py --day 2026-12-07` 从采集缓存只读生成北京时间 08:00 版，不联网、不调用模型、不改调度。只接纳发布时间区间完整落在昨日零点至截稿之间、且该内容版本已有本地批次的记录。`data/daily/auto-news-YYYY-MM-DD-0800/edition.md` 是读者版；同目录 `receipt.json` 记录全部合格版本的来源、批次、行号（从 0 起）、取舍理由及规则版本。可用 `python acquisition_cache.py replay <batch_id>` 定位原始适配器行。选题依靠中文事件信号，不按转载量评分；未入选不改变采集或保留策略。相同输出可重跑，不同内容不会覆盖原版，另用 `--out <目录>` 保存对照。

每日出刊任务调用 `python news_edition.py`；不传日期时取最近一次已到达的北京时间 08:00，即使错过时刻后补跑也不延长截稿窗口。每次只生成这一期，不补多个缺刊日。

### 新闻联播文字稿回补

`python relay_news.py cctv_news 2018-12-11` 查询一个播出日。把有“新闻资讯”权限的官方凭据绑定为环境变量 `TUSHARE_TOKEN`，不要传给中继。`python -u relay_news.py cctv_news 2026-12-07 --since 2017-01-01` 从结束日向前逐日请求，包含两端；[供应方文档](https://tushare.pro/document/2?doc_id=154)只声明起始年份，不保证每日有稿。最近一期应在北京时间 22:30 更新后查询。

按日返回 `candidates`（已存分段）、`reused`（已保存，回读复用）、`empty_unknown`（本次空，重跑再查）或 `error`（停在当日）。重跑同一区间可续采。保存于 `data/ops/news-replay/candidates.sqlite3`，用 `python acquisition_cache.py --db data/ops/news-replay/candidates.sqlite3 replay <批次ID>` 读回；播出日不等于精确发布时间。早年央视目录、中继样本和官方文字稿分别计数。

### 大陆历史材料：无人值守回补

`python -m history.job run` 读取 `config/history/history_2018_2026.json`。先从 2019-02-28 倒查至 2018-01-01，再从 2019-03-01 正查至配置截止日。`--max-units 14` 限本次至多尝试 14 个「来源×日期」，重跑不加限制的命令即续接。需要已有采集依赖，以及 `python -m pip install --require-hashes -r requirements-history.txt`。仅联播中继需要 `TUSHARE_REPLAY_KEY`，不使用模型或官方 Pro Token。

`python -m history.job status` 只读各来源的待查数、已存条数、最近批号、空日和错误。`python acquisition_cache.py --db data/ops/mainland-history/job.sqlite3 replay <批号>` 回读原记录；本参考库独立于生产库。`captured` 只代表有通过该来源规则的记录，不是整天采齐。中断后复用已落盘且通过回放的批次；权限拒绝暂停该源，瞬时故障冷却，其他来源继续。核实权限或修复后，`python -m history.job run --retry-gaps` 重查失败和空窗，不重抓非空成功批。请勿同时启动两个写入进程。

中新网的国内、社会、财经及文化、娱乐只存日期索引；国务院公报以刊期归档，可验证的行政文件正文和仅有标题的条目分开。B站番组排期来自有署名和版本的第三方资料，不是投稿日、播放量或历史热门榜。「每周必看」接口禁止自动访问，金十旧快讯也仍有缺口。公司公告及研报是有限选样，目录与核准的原件分别计数；没有保存许可的研报不下载。

Windows 在仓库目录运行 `./start_history_job.ps1`：用当前用户启动独立 Python 进程，返回 PID 和日志路径，不注册计划任务或 AI 唤醒。注销或重启后再次运行同一脚本续接。联播凭据优先取环境变量，否则取该用户 Windows 凭据管理器的 `cn-corpus-kit/history/tushare-news-replay`（UTF-16LE 通用凭据）；不要把 Key 写入任务参数或 JSON。

补充任务 `./start_history_job.ps1 supplement` 单独向前查快讯、Global Voices 繁体中国栏目及国务院文件／部门文件。`./start_history_job.ps1 charts` 只处理有历史档案的 B 站窗口：TrendRadar 每天最后一个热搜快照、BiliPicks 每周必看入选记录，以及**在数据集发布日**单列的累计评论／弹幕条数。运行器按 `source_windows` 限定来源的请求日期，不把窗外日期计作已查。数据集 [BiliPicks v1.0](https://doi.org/10.7910/DVN/RCDO59) 不授予用户消息原文权利；只读派生表，不保留消息。各任务进度用 `python -m history.job status --db data/ops/history-supplement/job.sqlite3`（或 `history-charts/job.sqlite3`，同在 `data/ops/`），已提交的材料也能用 `local_news_search.py` 检索。

`python -m history.text_export --since 2018-01-01 --through 2026-12-08 --output data/ops/history-supplement/licensed-text.jsonl` 导出固定修订中文维基新闻、署名与许可核准的 Global Voices 段落，以及单篇已核对署名和文字哈希的 VOA 市场报道。分 `archive_text`、`excerpt` 和 `full_text`；保留出处和版本。目录、参考用途快讯、榜单和互动计数不进这份文字样本。指定新文件名保存新快照，后续修订不能倒作首发版本。

`./start_history_job.ps1 newswire` 从 2019-02-28 向前查询东方财富 7×24 栏目 102，以 `showTime`（北京时间）划日，按 `sortEnd` 翻页。只保存栏目实返的带时间快讯及其摘要，不是原媒体文章全文；该栏目不代表全站快讯。VOA 中文单列为跨境报道，当前只核准 2018-12-27 的一篇华盛顿稿。两路均写入 `data/ops/history-newswire/job.sqlite3`。用 `python -m history.job status --db data/ops/history-newswire/job.sqlite3` 看进度或错误；可用 `local_news_search.py` 离线检索。

`./start_history_job.ps1 domestic` 启动单实例当前用户进程，不依赖聊天。首次运行及核准数据清单变更后，重新核对 openEuler 与《求闻》目录，优先补无全文的刊期，刷新并验证训练发行版；目录只给出候选，不会自动授予未知稿件训练权。散列未变时每 24 小时复查目录，失败留回执并冷却。`data/ops/domestic-cycle/` 保存候选、实际派发和剩余缺月。`python -m history.domestic_watch status` 查最近各轮；`python -m history.domestic_watch stop` 请求本轮结束后停止。显式重启前清除 `data/ops/domestic-cycle/stop`。不注册系统服务，注销或重启后需要重新启动。`python -m history.domestic_cycle` 只做一轮。

在仓库目录运行 `python training_release.py`，离线读取 `training_sources.json` 指定的已审核版本，不联网、不重启采集。按发表日用 `--since`、`--through` 和 `--holdout` 选择训练及留出区间。跨切分共享规范化标题、正文或原链的组两边都不输出；未识别的改写不在这一保证内。产物按用途分文件，连同原署名与许可保存在 `data/ops/training-releases/<release>/`；Python 训练端用 `training_release.load_release(release, 'train')` 或 `'holdout'` 校验后读取。它不生成金融回测特征，不把事后取得的文章当作历史时点可见。

`python -m history.qiuwen_job` 回补《求闻》编译组已核准的稿件，回执在 `data/ops/history-qiuwen/job.sqlite3`。有首发日依据的节选按日记；只有刊期依据的完整文章按 `edition_month` 记，保留实取网页版本与段落哈希，不推算发表日。训练切分线若落在该刊期内，则隔离该稿。只请求核准的规范文章和刊方许可页，不抓修订历史；署名、修订链接、CC BY-SA 3.0 及删改说明随样本保存。旧训练版本仍可按发布 ID 读取。
也可用 `local_news_search.py "北京举办了一场线下聚会" --body full_text --json` 从月刊正文定位回执；`edition_month` 是刊期，`published_at` 没有证据时留空。
同一期后来核准另一篇报道时，重跑 `python -m history.qiuwen_job` 只追加缺少的稿件；原有稿件仍用原来的批号、序号和版本。
`python training_coverage.py <release> --output <新文件.json>` 读取该训练版本，不访问网络。输出范围内每月的大陆发布方、训练或留出分组、全文与节选条数。`no_full_text` 只表示该版本两组都没有核准的大陆全文；境外报道、留出集或节选不计作训练集全文。
国内作业补入新稿后，用 `python training_release.py --refresh-reviewed` 从本地已审回执生成新的固定版本，无须修改 `training_sources.json` 中的路径或哈希；缺稿、重复或校验不符会报错，不降级发布。省略该开关仍使用原固定配方。
`config/history/history_qiuwen_approved.json` 只接受已审本刊电讯：期月、规范标题、目录显示标题、修订号、完整正文 SHA-256 和页内电头。待审清单和核准清单分开；程序还会在线核对刊方声明、目录、版本及正文。
监听器同时监测两个发布方适配器中固定的核准目录；修改 openEuler 核准记录也会触发复查，不用等次日。升级监听器程序本身需正常停止旧进程、重新启动一次。
openEuler 待审新闻另建日期队列：每轮最多读 16 个固定版本的 Markdown 开头，按文件头 `date` 将候选 ID 对照本版缺月；不以 URL 推算日期，不把候选送入训练。记录在 `data/ops/domestic-cycle/date-headers.sqlite3` 和 `date-candidates-*.json`。`remaining_headers` 非零时，同一监听器会在下次轮询取下一批；`watch.sqlite3` 中 `rc=3` 表示本批成功、尚有未检查项，访问受限则冷却。
`by_missing_month` 是缺月的待审稿键，不是授权清单；已按该源码版本排除的稿件及理由单列在 `excluded`。复查新版本时不沿用旧版本的排除结论。
同一回执将缺月分成有待审稿、已定月稿全被排除（`only_excluded_months`）、尚未找到可定月候选（`no_dated_candidate_months`）。日期未知另分为读到有效文件头字节但未解析出日期、未取得可验证字节前缀。`remaining=0` 仅指本版清单均已尝试，不等于每篇都能定月或已获得全文授权。
国内轮次回执的 `review_queue` 对照本机 `review-dispositions-*.json` 和其引用的原日期清单：只有相同源码、目录、期月和候选 ID 才复用待补证据或排除结论。`next_by_month` 是还需初审的候选；`prior_decisions` 保留既有结论。二者都不授权抓正文或进入训练包。
`next_batch` 优先列无全文的月份，其次列训练集只有一篇大陆全文的月份（`next_sparse_train_month`）；再从已有至少两篇训练全文的月份（`next_deeper_train_month`）按篇数从少到多、同篇数按月份从早到晚选择。每批最多 16 个待审 ID，不把只有留出样本的月份当作训练月，也不因换档重列同版本已处置的稿件。同月增加稿件只增篇数，不增加覆盖月数。
新闻目录文件头处理完后，同一 worker 用本轮剩余的文件头额度查中文博客（两类合计至多 16 次）。先把发布方 sitemap 原链与 `config/history/history_blog_files.json` 固定源码路径逐条匹配，再只读 Markdown 前缀；已核准或此前单独看过的固定版本不重取。`blog-date-candidates-*.json` 单列匹配统计、未查数量和有缺月依据的待审 ID；日期不是正文授权。
`blog_review_queue` 从缺月博客 ID 中扣除已经按同一目录、源码树和原日期回执处理过的稿件，输出下一批待审核项；不会把暂缓或元数据不足当作入包依据。