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
python backfill_official_2026.py      # 建 2026 官方新闻清洗快照，不覆盖 data/parquet
python social_index.py                # 蒸馏小红书/抖音快照为资产热度，见顶后回撤对照
python market_links.py                # 算境内资产对美股/美元/原油/美债的传导相关
```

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
- 登录态 worker 从 `cookies.json` 读取 CDP Cookie，并按域名、路径、Secure 和过期时间匹配；host-only cookie 不发往子域，响应 Cookie 可用于后续重定向请求。Cookie 由 `cookie_pump.py` 从已登录的 Kaze/CDP 刷新；CDP 端口不可用或登录失效时，登录态抓取无法维持。
- `news.py` 将成功解析出条目但没有新增的来源视为正常；空列表和请求异常仍计入失败。批量任务对已标死的来源保留六小时探针规则；指定 `--source` 可立即尝试，解析出条目后才会恢复。
- `social_index.py` 把平台快照目录蒸馏成资产级日度讨论量、散户情绪占比和社交热度峰值，并接价格序列算峰值后的最大回撤。信号来自推荐流和热榜的**平均互动量**，不是关键词命中数。资产登记表在 `market_data.py`，含贵金属、工业金属、能源、农产品、宽基指数、科技成长、港股、海外指数和全球宏观共 49 个标的；价格序列走 akshare 并缓存到 `data/index/social-asset/prices.parquet`，缓存命中时不再联网。政策或资金异动的日子（如 2026-11-26 起国家队拉盘）标为异端，不进基线也不参与峰值判断；社交样本不足时峰值与回撤留空，不做推断。
- `market_links.py` 用同一份价格缓存算境内标的与外部驱动（纳指、标普、费城半导体隔夜，美元指数、美元人民币、美债 10 年、原油当日）的日收益相关系数，输出每个标的最强驱动与 R²。滞后一日的驱动用中国开盘前已经收盘的那一场。
- `data/`、`models/`、数据库和 cookie 文件不入库。

当前配置有 156 个信源，其中 132 个标记为已接。