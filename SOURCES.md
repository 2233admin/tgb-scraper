# 数据源目录

由 `python gen_sources.py` 生成。归类改 `catalog/classification.json`，采集配置不在此表维护。

资讯配置 142 条；代码新增 58 条、覆盖 2 条；合并后 200 条（含跳过项）。热点任务另有 16 条，同一数据集可能在两处登记，不能相加当作独立信源数。
市场按数据集覆盖范围划分，不按站点语言、公司注册地或 ID 前缀划分。全球一栏包含海外单一市场和跨市场源。无固定市场表示采集范围不按金融市场限定；待核对表示证据不足，不能确定范围。
来源地区按原发布方、数据服务方或明确采集的地区版本标注；第三方转载不改变原发布方。关注流的来源地区随关注列表变化，不按平台总部归类。证据不足时标「待核对」。
数据类型按配置与可核实的输出归类，不按源的显示名称归类。待核对不表示采集故障。采集方式按代码分派列出，不代表已验证出数。

| 市场 | 资讯登记 | 热点任务 | OpenCLI（两类合计） |
|---|---:|---:|---:|
| 国内 | 51 | 8 | 17 |
| 全球与跨市场 | 90 | 6 | 24 |
| 无固定市场 | 29 | 2 | 8 |
| 待核对 | 30 | 0 | 13 |

## 国内

### HTTP HTML（23）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `cn-10jqka-news` | 同花顺 · 要闻 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-amac` | 中基协 | 机构综合发布 | 中国大陆 | 配置 |
| `cn-ccporg` | 中国注册会计师协会 | 机构综合发布 | 中国大陆 | 配置 |
| `cn-ce-xwzx` | 中国经济网 · 国内 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-cfachina` | 中国期货业协会 | 机构综合发布 | 中国大陆 | 配置 |
| `cn-chinamoney` | 中国货币网 · 热点 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-chinaventure` | 中国风险投资 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-cnstock` | 上证报 · 中国证券网 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-cs` | 中证网 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-eastmoney-guba` | 东方财富股吧 · 首页 | 社媒与榜单 | 中国大陆 | 配置 |
| `cn-fund-eastmoney-news` | 天天基金 · 基金要闻 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-hexun-forum` | 和讯 · 论坛 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-jisilu` | 集思录 · 最新发表 | 社媒与榜单 | 中国大陆 | 配置 |
| `cn-jiuyangongshe` | 韭研公社 · 最新发布 | 社媒与榜单 | 中国大陆 | 配置 |
| `cn-kaipanla-news` | 开盘啦 · 最新资讯 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-mof-news` | 财政部 · 财政新闻 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-pbc-news` | 中国人民银行 · 新闻 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-pedaily` | 投资界 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-sac` | 中国证券业协会 | 机构综合发布 | 中国大陆 | 配置 |
| `cn-sina-guba` | 新浪 · 股市汇 | 社媒与榜单 | 中国大陆 | 配置 |
| `cn-sse-exchange-notices` | 上交所 · 本所一般公告 | 公告与政策 | 中国大陆 | 配置 |
| `cn-stcn` | 证券时报网 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-szse-official-news` | 深交所 · 本所要闻 | 资讯与文章 | 中国大陆 | 配置 |

### HTTP JSON（9）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `cn-bjse-announcements` | 北交所 · 公告 | 公告与政策 | 中国大陆 | 代码新增 |
| `cn-cankaoxiaoxi` | 参考消息 · 中国 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-cfachina-announcements` | 中国期货业协会 · 协会公告 | 公告与政策 | 中国大陆 | 配置 |
| `cn-cls-telegraph` | 财联社 · 电报 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-eastmoney-news` | 东方财富 · 财经要闻 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-simuwang-news` | 私募排排网 · 资讯 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-sse-announcements` | 上交所 · 上市公司公告 | 公告与政策 | 中国大陆 | 配置 |
| `cn-szse-announcements` | 深交所 · 上市公司公告 | 公告与政策 | 中国大陆 | 配置 |
| `cn-tgb-index` | 淘股吧 · 首页帖子 | 社媒与榜单 | 中国大陆 | 配置 |

### HTTP JSON（公开无契约）（2）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `mkt-em-index-quotes` | 腾讯 · A股指数快照 | 标的与市场快照 | 待核对 | 代码新增 |
| `mkt-em-margin-600519` | 东财 · 两融余额（示例股 600519） | 标的与市场快照 | 待核对 | 代码新增 |

### HTTP RSS（7）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `cn-gov-policy` | 中国政府网 · 原创推荐 | 公告与政策 | 中国大陆 | 配置 |
| `cn-nbs-interpretation` | 国家统计局 · 数据解读 | 统计发布 | 中国大陆 | 配置 |
| `cn-nbs-release` | 国家统计局 · 数据发布 | 统计发布 | 中国大陆 | 配置 |
| `cn-popular` | 人民日报 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-qstheory-rss` | 求是网 · RSS | 资讯与文章 | 中国大陆 | 配置 |
| `cn-xinhua-rss` | 新华社 · 时政 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-zgtj` | 中国统计 | 统计发布 | 中国大陆 | 配置 |

### HTTP RSS（仅索引）（14）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `cn-chinanews-culture` | 中新网 · 文娱（仅索引） | 资讯与文章 | 待核对 | 配置 |
| `cn-chinanews-diaspora` | 中新网 · 华人（仅索引） | 资讯与文章 | 待核对 | 配置 |
| `cn-chinanews-east-west` | 中新网 · 东西问（仅索引） | 资讯与文章 | 待核对 | 配置 |
| `cn-chinanews-education` | 中新网 · 教育（仅索引） | 资讯与文章 | 待核对 | 配置 |
| `cn-chinanews-greater-bay` | 中新网 · 大湾区（仅索引） | 资讯与文章 | 待核对 | 配置 |
| `cn-chinanews-law` | 中新网 · 法治（仅索引） | 资讯与文章 | 待核对 | 配置 |
| `cn-chinanews-life` | 中新网 · 生活（仅索引） | 资讯与文章 | 待核对 | 配置 |
| `cn-chinanews-politics` | 中新网 · 时政（仅索引） | 资讯与文章 | 待核对 | 配置 |
| `cn-chinanews-society` | 中新网 · 社会（仅索引） | 资讯与文章 | 待核对 | 配置 |
| `cn-chinanews-sports` | 中新网 · 体育（仅索引） | 资讯与文章 | 待核对 | 配置 |
| `cn-chinanews-world` | 中新网 · 国际（仅索引） | 资讯与文章 | 待核对 | 配置 |
| `rss-ifanr` | 爱范儿 · 科技（仅索引） | 资讯与文章 | 待核对 | 配置 |
| `rss-leiphone-industry` | 雷峰网 · 业界（仅索引） | 资讯与文章 | 待核对 | 配置 |
| `rss-oschina-news` | 开源中国 · 开源资讯（仅索引） | 资讯与文章 | 待核对 | 配置 |

### OpenCLI 命令（15）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `eastmoney-announcement` | cn-eastmoney-announcement | 公告与政策 | 中国大陆 | 热点任务 |
| `eastmoney-holders` | cn-eastmoney-holders | 持仓与股东 | 中国大陆 | 热点任务 |
| `eastmoney-kuaixun` | cn-eastmoney-kuaixun | 资讯与文章 | 中国大陆 | 热点任务 |
| `eastmoney-longhu` | cn-eastmoney-longhu | 资金与交易披露 | 中国大陆 | 热点任务 |
| `eastmoney-money-flow` | cn-eastmoney-money-flow | 资金与交易披露 | 中国大陆 | 热点任务 |
| `oc-convertible` | A股 · convertible | 标的与市场快照 | 中国大陆 | 代码新增 |
| `oc-eastmoney-announcement` | 东财 · 沪深公告 | 公告与政策 | 中国大陆 | 代码新增 |
| `oc-etf` | A股 · etf | 标的与市场快照 | 中国大陆 | 代码新增 |
| `oc-gov-policy` | 国务院 · 政策文件 | 公告与政策 | 中国大陆 | 代码新增 |
| `oc-longhu` | A股 · longhu | 资金与交易披露 | 中国大陆 | 代码新增 |
| `oc-money-flow` | A股 · money-flow | 资金与交易披露 | 中国大陆 | 代码新增 |
| `oc-ths-hotrank` | 同花顺 · 热股榜 | 社媒与榜单 | 中国大陆 | 代码新增 |
| `sinafinance-news` | cn-sina-finance-roll | 资讯与文章 | 中国大陆 | 热点任务 |
| `sinafinance-rolling` | cn-sina-rolling | 资讯与文章 | 中国大陆 | 热点任务 |
| `ths-hot-rank` | cn-ths-hot-rank | 社媒与榜单 | 中国大陆 | 热点任务 |

### OpenCLI 网页（2）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `cn-csrc-news` | 证监会 · 证监会要闻 | 公告与政策 | 中国大陆 | 配置 |
| `cn-gacc-news` | 海关总署 · 要闻 | 资讯与文章 | 中国大陆 | 配置 |

### 浏览器 CDP（1）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `cn-xueqiu-hot` | 雪球 · 热门动态 | 社媒与榜单 | 中国大陆 | 代码覆盖 |

## 全球与跨市场

### HTTP HTML（9）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `cn-21jingji` | 21世纪经济报道 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-fastbull-news` | 法布财经 · 要闻 | 资讯与文章 | 中国香港 | 配置 |
| `cn-jrj-forum` | 金融界 · 论坛 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-nbd-news` | 每日经济新闻 · 要闻 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-observer` | 观察者网 · 财经 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-tmtpost` | 钛媒体 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-zaobao-realtime` | 联合早报 · 实时 | 资讯与文章 | 新加坡 | 配置 |
| `web-finviz-news` | Finviz · 新闻聚合 | 资讯与文章 | 多地区 | 配置 |
| `web-reuters-finviz` | 路透社 · Finviz 聚合 | 资讯与文章 | 英国 | 配置 |

### HTTP JSON（10）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `cn-caixin-latest` | 财新 · 最新 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-cankaoxiaoxi-rss` | 参考消息 · RSS | 资讯与文章 | 中国大陆 | 配置 |
| `cn-gelonghui-live` | 格隆汇 · 快讯 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-gelonghui-news` | 格隆汇 · 资讯 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-tencent-724` | 腾讯新闻 · 7×24 快讯 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-wallstreetcn-live` | 华尔街见闻 · 快讯 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-zhitong-recommend` | 智通财经 · 推荐 | 资讯与文章 | 中国大陆 | 配置 |
| `intl-mktnews-flash` | MKTNews · 快讯 | 资讯与文章 | 待核对 | 配置 |
| `sina-finance-roll` | 新浪财经 · 滚动 | 资讯与文章 | 中国大陆 | 配置 |
| `web-barrons-markets` | Barron's · 市场页面 | 资讯与文章 | 美国 | 配置 |

### HTTP JSON（官方开放数据）（8）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `mkt-binance-btc-klines-1h` | Binance · BTC 现货 1H K 线 | 标的与市场快照 | 未注册离岸 | 代码新增 |
| `mkt-okx-btc-candles-1h` | OKX · BTC 永续 1H K 线 | 标的与市场快照 | 开曼群岛 | 代码新增 |
| `mkt-okx-btc-funding` | OKX · BTC 资金费率 | 标的与市场快照 | 开曼群岛 | 代码新增 |
| `mkt-okx-btc-lsr` | OKX · BTC 多空账户比 | 标的与市场快照 | 开曼群岛 | 代码新增 |
| `mkt-okx-btc-oi` | OKX · BTC 持仓量 | 标的与市场快照 | 开曼群岛 | 代码新增 |
| `mkt-okx-btc-ticker` | OKX · BTC-USDT-SWAP 行情 | 标的与市场快照 | 开曼群岛 | 代码新增 |
| `mkt-us-cpi` | 美国 · CPI-U 月度 | 统计发布 | 美国 | 代码新增 |
| `mkt-ust-curve` | 美债 · 日度收益率曲线 | 统计发布 | 美国 | 代码新增 |

### HTTP RSS（31）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `rss-alpha-architect` | Alpha Architect | 资讯与文章 | 美国 | 配置 |
| `rss-bitcoin-magazine` | Bitcoin Magazine | 资讯与文章 | 美国 | 配置 |
| `rss-bloomberg-markets` | 彭博社 · 市场 | 资讯与文章 | 美国 | 配置 |
| `rss-cnbc-economy` | CNBC · Economy | 资讯与文章 | 美国 | 配置 |
| `rss-cnbc-finance` | CNBC · Finance | 资讯与文章 | 美国 | 配置 |
| `rss-cnbc-markets` | CNBC · Markets | 资讯与文章 | 美国 | 配置 |
| `rss-cnbc-top` | CNBC · Top News | 资讯与文章 | 美国 | 配置 |
| `rss-coindesk` | CoinDesk | 资讯与文章 | 美国 | 配置 |
| `rss-cointelegraph` | CoinTelegraph | 资讯与文章 | 多地区 | 配置 |
| `rss-decrypt` | Decrypt | 资讯与文章 | 美国 | 配置 |
| `rss-eastmoney-partner` | 东方财富 · 合作伙伴资讯 | 资讯与文章 | 中国大陆 | 配置 |
| `rss-ecb-press` | ECB · Press | 公告与政策 | 欧元区 | 配置 |
| `rss-economist-finance` | The Economist · Finance | 资讯与文章 | 英国 | 配置 |
| `rss-fed-press` | 美联储 · 新闻稿 | 公告与政策 | 美国 | 配置 |
| `rss-financialjuice` | FinancialJuice | 资讯与文章 | 英国 | 配置 |
| `rss-finbold` | Finbold | 资讯与文章 | 英国 | 配置 |
| `rss-ft-home` | FT · Home | 资讯与文章 | 英国 | 配置 |
| `rss-marketwatch-pulse` | MarketWatch · Market Pulse | 资讯与文章 | 美国 | 配置 |
| `rss-marketwatch-top` | MarketWatch · Top Stories | 资讯与文章 | 美国 | 配置 |
| `rss-nyt-business` | NYT · Business | 资讯与文章 | 美国 | 配置 |
| `rss-nyt-economy` | NYT · Economy | 资讯与文章 | 美国 | 配置 |
| `rss-quantified-strategies` | Quantified Strategies | 资讯与文章 | 拉脱维亚 | 配置 |
| `rss-scmp-business` | SCMP · Business | 资讯与文章 | 中国香港 | 配置 |
| `rss-scmp-economy` | SCMP · Economy | 资讯与文章 | 中国香港 | 配置 |
| `rss-seeking-alpha` | Seeking Alpha | 资讯与文章 | 美国 | 配置 |
| `rss-the-block` | The Block | 资讯与文章 | 美国 | 配置 |
| `rss-thestreet-google` | TheStreet · Google News 聚合 | 资讯与文章 | 美国 | 配置 |
| `rss-wsj-markets` | 华尔街日报 · 市场 | 资讯与文章 | 美国 | 配置 |
| `rss-yahoo-finance` | 雅虎财经 · 市场 | 资讯与文章 | 美国 | 配置 |
| `us-sec-edgar-10k` | SEC EDGAR · 最新 10-K 索引（需 SEC_USER_AGENT） | 监管公告 | 美国 | 配置 |
| `hk-hkex-regulatory` | 港交所 · 交易所监管公告 | 监管公告 | 中国香港 | 配置 |

### OpenCLI 命令（24）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `douyin-asset-search` | cn-douyin-asset-search | 社媒与榜单 | 中国大陆 | 热点任务 |
| `douyin-hashtag-search` | cn-douyin-hashtag | 社媒与榜单 | 中国大陆 | 热点任务 |
| `eastmoney-northbound` | cn-eastmoney-northbound | 资金与交易披露 | 中国大陆 | 热点任务 |
| `eastmoney-us-kline` | cn-eastmoney-us-kline | 行情与成交 | 中国大陆 | 热点任务 |
| `oc-bloomberg-markets` | 彭博 · 市场 | 资讯与文章 | 美国 | 代码新增 |
| `oc-coingecko-derivatives` | Crypto · coingecko-derivatives | 标的与市场快照 | 新加坡 | 代码新增 |
| `oc-coingecko-global` | Crypto · coingecko-global | 标的与市场快照 | 新加坡 | 代码新增 |
| `oc-coingecko-trending` | Crypto · coingecko-trending | 标的与市场快照 | 新加坡 | 代码新增 |
| `oc-defillama-protocols` | Crypto · defillama-protocols | 标的与市场快照 | 阿联酋 | 代码新增 |
| `oc-eastmoney-kuaixun` | 东财 · 7x24 快讯 | 资讯与文章 | 中国大陆 | 代码新增 |
| `oc-northbound` | 北向资金 · 分钟 | 资金与交易披露 | 中国大陆 | 代码新增 |
| `x-akitabtc` | X · akitabtc | 社媒与榜单 | 待核对 | 代码新增 |
| `x-balder13946731` | X · Balder13946731 | 社媒与榜单 | 待核对 | 代码新增 |
| `x-cryptoxiao` | X · cryptoxiao | 社媒与榜单 | 待核对 | 代码新增 |
| `x-deitaone` | X · DeItaone | 社媒与榜单 | 待核对 | 代码新增 |
| `x-eliasvancequant` | X · EliasVanceQuant | 社媒与榜单 | 待核对 | 代码新增 |
| `x-firstsquawk` | X · FirstSquawk | 社媒与榜单 | 印度 | 代码新增 |
| `x-labspeculation` | X · LabSpeculation | 社媒与榜单 | 待核对 | 代码新增 |
| `x-lmdfinance` | X · LMDFinance | 社媒与榜单 | 待核对 | 代码新增 |
| `x-reuters` | X · Reuters | 社媒与榜单 | 英国 | 代码新增 |
| `x-solavia_a` | X · solavia_A | 社媒与榜单 | 待核对 | 代码新增 |
| `x-zerohedge` | X · zerohedge | 社媒与榜单 | 保加利亚 | 代码覆盖 |
| `xhs-asset-search` | cn-xiaohongshu-asset-search | 社媒与榜单 | 中国大陆 | 热点任务 |
| `xhs-market-search` | cn-xiaohongshu-market-search | 社媒与榜单 | 中国大陆 | 热点任务 |

### 官方 MCP（本地配额）（1）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `jin10-flash` | 金十数据 · 快讯 | 资讯与文章 | 中国大陆 | 配置 |

### 跳过（x_search）（15）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `x-blockbeats` | X：律动 BlockBeats (@BlockBeatsChina) | 社媒与榜单 | 中国大陆 | 配置 |
| `x-charlie-bilello` | X：Charlie Bilello (@charliebilello) | 社媒与榜单 | 待核对 | 配置 |
| `x-cz-binance` | X：CZ (@cz_binance) | 社媒与榜单 | 待核对 | 配置 |
| `x-embercn` | X：Ember (@EmberCN) | 社媒与榜单 | 待核对 | 配置 |
| `x-first-squawk` | X：First Squawk (@FirstSquawk) | 社媒与榜单 | 印度 | 配置 |
| `x-kobeissi` | X：The Kobeissi Letter (@KobeissiLetter) | 社媒与榜单 | 待核对 | 配置 |
| `x-lookonchain` | X：Lookonchain (@lookonchain) | 社媒与榜单 | 待核对 | 配置 |
| `x-panewscn` | X：PANews (@PANewsCN) | 社媒与榜单 | 多地区 | 配置 |
| `x-techflowpost` | X：深潮 TechFlow (@TechFlowPost) | 社媒与榜单 | 中国大陆 | 配置 |
| `x-unusual-whales` | X：Unusual Whales (@unusual_whales) | 社媒与榜单 | 美国 | 配置 |
| `x-vitalik` | X：Vitalik Buterin (@VitalikButerin) | 社媒与榜单 | 待核对 | 配置 |
| `x-walter-bloomberg` | X：Walter Bloomberg (@DeItaone) | 社媒与榜单 | 待核对 | 配置 |
| `x-whale-alert` | X：Whale Alert (@whale_alert) | 社媒与榜单 | 荷兰 | 配置 |
| `x-wublockchain` | X：吴说区块链 (@WuBlockchain) | 社媒与榜单 | 中国（未细分） | 配置 |
| `x-zachxbt` | X：ZachXBT (@zachxbt) | 社媒与榜单 | 待核对 | 配置 |

## 无固定市场

### HTTP HTML（3）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `cn-cnfol-forum` | 中金在线 · 论坛 | 网站导航与产品页 | 中国大陆 | 配置 |
| `cn-itiger` | 老虎 · 社区 | 网站导航与产品页 | 新加坡 | 配置 |
| `cn-nbd` | 每日经济新闻 | 网站导航与产品页 | 中国大陆 | 配置 |

### HTTP JSON（5）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `cn-aibase-news` | AIbase · 快讯 | 资讯与文章 | 中国（未细分） | 配置 |
| `cn-bilibili-popular` | 哔哩哔哩 · 热门视频 | 社媒与榜单 | 中国大陆 | 配置 |
| `cn-thepaper-hot` | 澎湃新闻 · 热点要闻 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-v2ex-topics` | V2EX · 最新主题 | 社媒与榜单 | 待核对 | 配置 |
| `truthsocial-donald-trump` | Truth Social：Donald Trump (@realDonaldTrump) | 社媒与榜单 | 美国 | 配置 |

### HTTP RSS（15）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `deepmind-blog` | AI · deepmind-blog | 资讯与文章 | 英国 | 代码新增 |
| `hf-blog` | AI · hf-blog | 资讯与文章 | 美国 | 代码新增 |
| `openai-news` | AI · openai-news | 资讯与文章 | 美国 | 代码新增 |
| `qbitai` | AI · qbitai | 资讯与文章 | 中国大陆 | 代码新增 |
| `rss-apple-newsroom` | 苹果 · Newsroom | 资讯与文章 | 美国 | 配置 |
| `rss-ars-technica` | Ars Technica | 资讯与文章 | 美国 | 配置 |
| `rss-hackernews` | Hacker News · 第三方 RSS | 社媒与榜单 | 美国 | 配置 |
| `rss-ithome` | IT之家 | 资讯与文章 | 中国大陆 | 配置 |
| `rss-kaopu` | 靠谱新闻 | 资讯与文章 | 待核对 | 配置 |
| `rss-microsoft-news` | 微软 · News | 资讯与文章 | 美国 | 配置 |
| `rss-readhub` | Readhub | 资讯与文章 | 中国大陆 | 配置 |
| `rss-solidot` | Solidot | 资讯与文章 | 中国大陆 | 配置 |
| `rss-sspai` | 少数派 | 资讯与文章 | 中国大陆 | 配置 |
| `rss-techcrunch` | TechCrunch | 资讯与文章 | 美国 | 配置 |
| `rss-the-verge` | The Verge | 资讯与文章 | 美国 | 配置 |

### OpenCLI 命令（8）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `oc-36kr-news` | 36氪 · 最新 | 资讯与文章 | 中国大陆 | 代码新增 |
| `oc-aibase-news` | AIbase · 日报 | 资讯与文章 | 中国（未细分） | 代码新增 |
| `oc-hackernews-top` | Hacker News · Top | 社媒与榜单 | 美国 | 代码新增 |
| `toutiao` | 热榜 · toutiao | 社媒与榜单 | 中国大陆 | 代码新增 |
| `toutiao-hot` | cn-toutiao-hot | 社媒与榜单 | 中国大陆 | 热点任务 |
| `weibo` | 热榜 · weibo | 社媒与榜单 | 中国大陆 | 代码新增 |
| `x-following` | X · 关注流 | 社媒与榜单 | 随关注列表变化 | 代码新增 |
| `xiaohongshu-feed` | cn-xiaohongshu-feed | 社媒与榜单 | 中国大陆 | 热点任务 |

## 待核对

### HTTP HTML（9）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `cn-ce-rolling` | 中国经济网 · 滚动 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-futu` | 富途 · 牛牛 | 网站导航与产品页 | 中国大陆 | 配置 |
| `cn-jiemian` | 界面新闻 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-jiemian-flash` | 界面新闻 · 快讯 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-miit-sjdt` | 工信部 · 司局动态 | 待核对 | 待核对 | 配置 |
| `cn-ndrc-news` | 发改委 · 新闻动态 | 待核对 | 待核对 | 配置 |
| `cn-stockstar` | 证券之星 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-yicai` | 第一财经 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-zqrb` | 证券日报 · 财经 | 资讯与文章 | 中国大陆 | 配置 |

### HTTP JSON（4）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `cn-36kr-hot` | 36氪 · 人气榜 | 待核对 | 待核对 | 配置 |
| `cn-cninfo-latest` | 巨潮资讯 · 最新公告 | 待核对 | 待核对 | 配置 |
| `cn-ifeng-finance` | 凤凰网财经 · 要闻 | 资讯与文章 | 中国大陆 | 配置 |
| `cn-yicai-news` | 第一财经 · 新闻 | 资讯与文章 | 中国大陆 | 配置 |

### HTTP RSS（2）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `cn-chinanews-finance` | 中新网 · 财经 | 资讯与文章 | 中国大陆 | 配置 |
| `rss-hackernews-newest` | Hacker News · 最新 | 资讯与文章 | 待核对 | 配置 |

### OpenCLI 命令（13）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `x-0xdc_ma` | X · 0xDC_MA | 社媒与榜单 | 待核对 | 代码新增 |
| `x-aprilonehs` | X · ApriloneHS | 社媒与榜单 | 待核对 | 代码新增 |
| `x-boywus` | X · Boywus | 社媒与榜单 | 待核对 | 代码新增 |
| `x-brucexu_eth` | X · brucexu_eth | 社媒与榜单 | 待核对 | 代码新增 |
| `x-gch_enbsbxbs` | X · gch_enbsbxbs | 社媒与榜单 | 待核对 | 代码新增 |
| `x-isalmwp` | X · Isalmwp | 社媒与榜单 | 待核对 | 代码新增 |
| `x-lumaodoggie` | X · LumaoDoggie | 社媒与榜单 | 待核对 | 代码新增 |
| `x-metabape` | X · Metabape | 社媒与榜单 | 待核对 | 代码新增 |
| `x-nehalzzzz1` | X · nehalzzzz1 | 社媒与榜单 | 待核对 | 代码新增 |
| `x-nekostranding` | X · NekoStranding | 社媒与榜单 | 待核对 | 代码新增 |
| `x-shtanga0x` | X · shtanga0x | 社媒与榜单 | 待核对 | 代码新增 |
| `x-ust_mean` | X · UST_mean | 社媒与榜单 | 待核对 | 代码新增 |
| `x-yourquantguy` | X · yourQuantGuy | 社媒与榜单 | 待核对 | 代码新增 |

### 浏览器 CDP（1）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `cn-mceindex-related` | MCE 关联股票 | 标的与市场快照 | 待核对 | 配置 |

### 跳过（x_search）（1）

| ID | 名称或输出板块 | 数据类型 | 来源地区 | 登记来源 |
|---|---|---|---|---|
| `x-tier10k` | X：Tier10k (@tier10k) | 社媒与榜单 | 待核对 | 配置 |
