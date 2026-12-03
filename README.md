# cn-corpus-kit

中文语料采集框架。用配置接入多种来源，统一抓取、去重、落 Parquet 和巡检。当前配置用于淘股吧、中文新闻和平台热度；框架不绑定单一站点。

## 脚本地图

| 模块 | 脚本 | 作用 |
|---|---|---|
| 抓取核心 | `scrape.py`, `worker.py`, `run4.py` | 发现帖子、原子领页、并发抓取、断点续传 |
| 新闻来源 | `news.py`, `sources.json`, `SOURCES.md` | RSS、JSON、网页、OpenCLI、CDP 信源及目录 |
| 浏览器 / PDF | `browser_fetch.py`, `cookie_pump.py`, `pdf_text.py`, `pdf_urls.py` | 登录态读取、浏览器抓取、公告 PDF 正文 |
| 平台热度 | `dy_index.py`, `dy_search.py`, `xhs_index.py` | 抖音热点与关键词、小红书探索页 |
| 数据处理 | `prepare.py`, `dedup.py`, `split.py` | 增量预处理、MinHash 去重、切片 |
| 运维检查 | `status.py`, `verify.py`, `span.py`, `gen_sources.py`, `cursor.py`, `dead.py`, `purge_dead.py`, `find_future.py`, `sample.py`, `names.py` | 状态、校验、信源表和数据检查 |

脚本保持根目录平铺，因为多个入口共享 `scrape.py` 和 `browser_fetch.py`；再拆子目录会增加导入和启动路径配置。

## 用法

```bash
python run4.py 4 bbs 1000000 1.5 anon  # 4 个进程抓论坛
python news.py                         # 跑全部新闻源
python news.py --source <id>           # 跑一个源
python dy_search.py                    # 跑内置关键词
python status.py                       # 看进度和死源
```

普通 RSS、JSON 列表和 OpenCLI 按源 ID、原链、标题、正文和来源时间记录版本（仅 `VERSIONED_KINDS` 三类；`web_list` 等带 `itemSelector` 的入口走非版本路径，去重后直接落盘）。同一链接的不同观察都会保留，不会被其他链接的相似正文挡掉；完全相同的观察不会重写。源时间保留可核实的精度，缺日期时不使用抓取时钟补齐。旧 URL-only 检查点只在留存原始行能确认相同观察时用于普通入口的去重；不会改写旧分区。

普通入口在发布 Parquet 前登记目标分片。若进程在发布后、SQLite 提交前中断，下次采集该源会从已发布的分片恢复检查点；只有临时文件不会记为已抓。若登记的最终分片损坏或不属于该源，采集会停止并保留登记供排查。

微软官方 RSS 保留列表记录，仅对官方 feed 中符合文章路径的新闻稿核验详情。通过 canonical、跳转和可见全文检查的详情单独写入，并标记 `body_complete`；原样重放不会再请求详情。旧微软 URL 检查点只在留存 RSS 能证实更正时放行需要核验的记录；旧分钟到同分钟秒的精度细化不当作更正。

MKTNews 经济日历保留外层 `time` 和明确给出的公布值、前值、预期值、修正值（包括 `0`）；缺值不补。MKTNews 普通快讯对首次出现的不同链接保留当批 MinHash 近重复过滤；已入库的链接或同批确认的多版本不受其他链接拦截。`prepare.py` 按原始新闻观察识别版本，既有原始行即使共用旧 URL 代号也能分别产出，重复处理同一观察不会再追加。

微软 RSS/HTML 和 MKTNews 日历可识别旧版本检查点，原样重放不会复制旧版本。

`cn-tencent-724` 保存腾讯快讯列表给出的文章链接、署名、摘要和发布时间，按文章 URL 去重。发布时间保留列表精度；没有时区就不补偏移，列表署名不代表原媒体首发。

`cn-fastbull-news` 保存 FastBull 文章卡片链接和摘要，发布时间取卡片的 `data-date` 毫秒值并写为 UTC。相同链接的标题、摘要或时间有变化时保留不同版本，完全相同的记录不重复写入。

两个来源都不抓文章正文，也不以标题、更新时间或抓取时刻填补缺失的摘要和发布时间。

`cn-cls-telegraph` 优先保存清洗后非空的接口正文 `content`，正文不可用时回退到可用摘要 `brief`；接口正文不视为已核实全文。

RSS 源可以配置 `bodyFromUrl` 和 `bodySelector`，在条目没有摘要或正文时抓文章页。采集只取选择器命中的唯一正文容器里的段落，不截断，也不拼接页头、导航或页脚；响应不是 200、不是 HTML、选择器没有唯一命中，或文章页标题与订阅标题对不上时都不写正文。没有取到正文的条目照常保留标题、原链和来源时间，链接不会被标记为已取得正文；同一状态里下次抓取到正文会作为新观察入库，不需要清状态。已启用的是 `hf-blog`（`div.blog-content`）和 `rss-ecb-press`（`main div.section`）。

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

加完先跑 `python news.py --source <id>` 验证抓取。再跑 `python gen_sources.py --check` 验证清单同步。最后跑 `python -B -m pytest -p no:cacheprovider -q test_source_registry.py` 验证注册表。

## 运行约束

- 并发上限 16；32 并发触发过平台风控。
- 默认匿名抓取；不保存原始 HTML。
- `data/`、`models/`、数据库和 cookie 文件不入库。

配置和接入标记见 [SOURCES.md](SOURCES.md)；「已接」不是实时可用性检查。