# 可验证信源覆盖

两条新增入口都走 `news.py` 的 RSS/Atom 解析和 SQLite `seen` / Parquet 路径。生成的 [`SOURCES.md`](../SOURCES.md) 中「已接」表示已登记采集路径，不表示已运行、已出数或已覆盖完整历史。

| 源 | 保留字段及时间 | 覆盖边界 |
|---|---|---|
| `us-sec-edgar-10k` | 原始 EDGAR index 链、标题、来源、accession（`uid`）、Atom `entry.updated`（`created_at`，UTC，**源更新时间**） | [SEC 官方 Latest Filings Atom](https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=10-k&company=&dateb=&owner=include&start=0&count=40&output=atom) 的有限最新窗口。只收 `10-K` 索引元数据，不抓正文或 PDF，也不收 `10-K/A`、不补历史；源更新时间不是接受时刻。 |
| `hk-hkex-regulatory` | 公告原链、标题、来源、RSS `pubDate`（`created_at`，UTC） | [港交所 Regulatory Announcements RSS](https://www.hkex.com.hk/Services/RSS-Feeds/regulatory-announcements?sc_lang=en) 中的交易所监管通知，包括纪律处分及取消上市。这不是 [HKEXnews](https://www.hkexnews.hk/index.htm) 的上市公司公告。 |

SEC 请求须按[官方公平访问规则](https://www.sec.gov/search-filings/edgar-search-assistance/accessing-edgar-data)提供运营方自己的 `SEC_USER_AGENT`，值为 `机构名称 联系邮箱`（HTTP ASCII）。不使用默认浏览器 UA，不跟随重定向。缺少有效身份时，单源命令报告 `unavailable` 并退出 2，批量命令跳过该源但继续处理其他源。显式运行任何一条新增源时，拉取或解析失败退出 1；例如 SEC 的 403、429 不返回成功空结果。同 accession 再见不新增行，标题相同但 accession 不同仍独立入库。

单条缺少有效原链、标题、身份或原始源时间时只拒收该条。好条目先发布到 Parquet 再登记 SQLite；拒收条目不占检查点，源端更正后可补入。混合结果打印 `partial`：`kept` 为本次新写的行数，`valid` 含已见的有效条目，`rejected` 为拒收数。显式单源运行在部分或全拒收时退出 1；批量继续其他源。有效空列表是 `empty`，正常重放是 `unchanged`。整份 XML 损坏或 HTTP 错误仍是源失败。

## 离线复验

```text
python -B -m pytest -p no:cacheprovider -q test_source_coverage.py
python -B gen_sources.py
```

样本是上述两个官方订阅的最小留存：SEC 保留 Vestis 和 SolarWindow 两个 Atom `<entry>`；港交所保留天聚地合取消上市的 RSS `<item>`。测试通过 `news.py --source` 的执行路径落临时 SQLite/Parquet；URL、标题、来源和 UTC 时间均用独立期望值校验。测试中 `.invalid` 邮箱只进离线传输，不作为联网身份使用。当前基线的生成器直接写目录，无 `--check` 选项；重复生成后比较 `SOURCES.md` 的内容可验证一致性，不能代替出数验证。

## 重复、主动跳过和缺口

- CNBC `rss-cnbc-markets` 与 `rss-cnbc-economy` 都指频道 `20910258`，实际频道名为 Economy；已核对的 `10001147` 是 Business News，不能当作 Markets 替换。这次不改绑。审计在另一份本机目录中还见到 `cn-nbs-release` 与 `cn-zgtj` 共用国家统计局数据发布 RSS；本提交基线只有前者，不带入或删除另一条。
- 目录中的 16 个 `x_search` 仍主动跳过，部分与 OpenCLI 的既有账号入口重复，不计为新增可用覆盖。候选 `cn-ccporg` 与审计目录中已登记的中国注册会计师协会 ID 冲突，不导入该候选。未使用登录态。
- 本机审计见到有限资产日线、19 个 FRED 序列和国家队持仓入口；后者未移植到此基线。这些入口不代表全市场、完整历史或准确公告时点。国内证券主档和交易历、全市场及分钟行情、财务三表、公司行动、互动问答，以及更广海外披露、历史成分、ETF 和衍生品仍待单独验证或接入。
- 本次不修改调度、默认训练读取或生产数据。没有端到端 CPU 采样证据，因此不做 Rust 迁移或性能主张。

## 国内新闻：只索引

| 源 | 官方 RSS | 单次样本覆盖 |
|---|---|---|
| `cn-chinanews-politics` | [中新网时政](https://www.chinanews.com.cn/rss/china.xml)（[官方订阅目录](https://www.chinanews.com/rss/)） | 30 条。2026-12-02 样本的路径均为 `/gn/年/月-日/稿号.shtml`，与同批财经订阅的 30 条路径不重合。 |
| `rss-ifanr` | [爱范儿](https://www.ifanr.com/feed) | 20 条。2026-12-02 样本的路径为站内数字稿号，链接可以自带 RSS 跟踪参数。 |
| `cn-chinanews-society` | [中新网社会](https://www.chinanews.com.cn/rss/society.xml) | 30 条，`/sh/…`。 |
| `cn-chinanews-education` | [中新网教育](https://www.chinanews.com.cn/rss/edu.xml) | 30 条，`/edu/…`。 |
| `cn-chinanews-law` | [中新网法治](https://www.chinanews.com.cn/rss/fz.xml) | 18 条，`/fz/…`。 |
| `cn-chinanews-life` | [中新网生活](https://www.chinanews.com.cn/rss/life.xml) | 15 条，`/life/…`。 |
| `cn-chinanews-greater-bay` | [中新网大湾区](https://www.chinanews.com.cn/rss/dwq.xml) | 30 条，`/dwq/…`。 |
| `cn-chinanews-diaspora` | [中新网华人](https://www.chinanews.com.cn/rss/chinese.xml) | 30 条，`/hr/…`。 |
| `cn-chinanews-culture` | [中新网文娱](https://www.chinanews.com.cn/rss/culture.xml) | 30 条，`/cul/…`。 |
| `cn-chinanews-sports` | [中新网体育](https://www.chinanews.com.cn/rss/sports.xml) | 30 条，`/ty/…`。 |
| `cn-chinanews-world` | [中新网国际](https://www.chinanews.com.cn/rss/world.xml) | 30 条，`/gj/…`。 |
| `cn-chinanews-east-west` | [中新网东西问](https://www.chinanews.com.cn/rss/dxw.xml) | 13 条，`/dxw/…`。 |
| `rss-oschina-news` | [开源中国资讯](https://www.oschina.net/news/rss)（[资讯页](https://www.oschina.net/news)声明此 RSS） | 50 条。只收同主机 `/news/数字稿号`，可附一段由英文字母、数字或连字符组成的路径。 |
| `rss-leiphone-industry` | [雷峰网业界](https://www.leiphone.com/feed/categoryRss/name/industrynews)（[官方订阅目录](https://www.leiphone.com/us/rss)） | 50 条。只收同主机 `/category/industrynews/字母数字稿号.html`，不订阅聚合 feed 或私享栏目。 |

新增 12 条源的覆盖来自 2026-12-02 21:39–21:47（北京时间）的订阅响应。该窗口内，十个新增中新网栏目的 256 条原链彼此不重复，也未与同批时政和财经的 60 条原链重合；这不是跨栏目长期去重承诺，既有中新网财经配置不变。

这些索引源仅保存源 ID、原链接（含查询参数）、标题和 RSS `pubDate`（UTC，精确到秒），`source` 为 `rss`，`text` 为空。采集拒绝首页、第三方地址和缺少有效发布时间的条目，不请求文章详情，不保存订阅摘要或正文。官方公开订阅不等于授权转载或训练；本次未取得这两类许可，现有 `prepare.py` 也会过滤空正文。

栏目 ID 是版本键的一部分。同一观察重放为 `unchanged`；同一链接的标题或发布时间更正会产生新版本。索引源要求 RSS 2.0。有效空列表不计为故障；HTTP 错误、无效列表（包括缺版本或版本不受支持）或被拒条目会使显式单源命令退出 1，混合列表仍写入有效条目。样本只代表当时可见窗口，不代表历史或全站覆盖。港股未新增或恢复运行。
