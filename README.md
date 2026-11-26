# cn-corpus-kit

中文语料采集框架。配置驱动，多后端，落 parquet，可长期无人值守滚动。

不是某个站的专用爬虫：`sources.json` 里加一条配置就多一个源，抓取、去重、落盘、断点续传、健康巡检都由框架统一做。

## 能力

| 能力 | 实现 |
|---|---|
| 多源接入 | `news.py`：rss / json_list / web_list / opencli / cdp_json / cdp_html |
| 并发抓取 | `worker.py` + `run4.py`：sqlite 原子领页，多进程，断点续传 |
| 自适应 | 连续空页自停并回退游标；连续 5 轮空/失败的源判死，6 小时后放探针自动复活 |
| 落盘 | parquet 按 `board=<x>/<YYYY-MM>` 分区；指数按 `data/index/<平台>/<日期>/` |
| 预处理 | `prepare.py` 增量；`dedup.py` MinHash 去重 |
| 巡检 | `status.py` 进度与死源；`verify.py` 校验；`span.py` 时间跨度；`gen_sources.py` 生成信源表 |
| 平台指数 | `dy_index.py` 抖音热点词、`dy_search.py` 关键词 fan-out、`xhs_index.py` 小红书探索页 |
| 登录态 | `cookie_pump.py` 从 CDP(9222) 取 cookie；opencli 走独立 Chrome profile |

## 用法

```bash
python run4.py 4 bbs 1000000 1.5 anon   # 多进程抓一个 board
python news.py                          # 跑全部信源
python news.py --source <id>            # 只跑一个
python dy_search.py @data/keywords.txt  # 关键词 fan-out
python status.py                        # 进度 + 死源
```

## 加一个源

往 `sources.json` 的 `sources` 里加：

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

`kind` 决定用哪个解析器；`web_list` 需要选择器，`rss`/`json_list` 只需 url。加完跑 `python news.py --source cn-example` 验证。

## 约束

- 并发上限 16。32 并发会触发风控。
- 默认匿名抓取。
- 不落原始 HTML，只落解析后字段。
- `data/`、`models/`、`cookies.json` 不入库。

## 当前规模

151 个信源（已接 132），论坛 + 新闻 + 平台指数三条线。