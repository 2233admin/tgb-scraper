# 数据源覆盖总表（按国家/地区分片，2026-12-05）

状态：✅=今日实抓验证出数；🟡=在册未验/部分正常；🔴=已死或停更；❌=缺。归属列标 P0/P1 需求。

## 中国大陆 · 官方与政策（P0 政策事件/权威事实）

| 源 | 状态 | 证据 |
|---|---|---|
| 中国政府网（国务院） | ✅ | tgb `oc-gov-policy` 正常；port `cn-gov-policy` rss 60 行（慢速精选流，最新 12-02） |
| 发改委 | ✅ | 新增 `cn-ndrc-news`，10 行全带日期，已合入 review |
| 工信部 | ✅ | 新增 `cn-miit-sjdt`（jpaas 接口新 kind），24 行全带日期，已合入 review |
| 央行/财政部 | ✅ | port pbc 15 行、mof 23 行落 2026-12 |
| 证监/海关/统计局 | 🟡 | `cn-csrc/gacc/nbs-release/nbs-interpretation` 在册，未单验 |
| 协会（证券/基金/期货） | 🟡 | `cn-sac/cn-amac/cn-cfachina(+announcements)` 在册，未单验 |
| 求是/党校 | 🟡 | `cn-qstheory-rss`、`cn-ccporg` 在册，未单验 |
| 交易所（上/深/北） | ✅ | port sse/szse 各 30 行；tgb `cn-sse-exchange-notices` 6 行；`cn-szse-official-news`/`bjse` 源正常（当日无新条） |
| 人民日报/新华 | 🟡 | `cn-popular`、`cn-xinhua-rss`（tgb）在册，未单验 |
| 巨潮资讯直连 | ✅ | 新增 `cn-cninfo-latest`（hisAnnouncement POST + epoch_ms + 精确URL去重），首抓 30/30 全带日期；已合入 review 主线 |

## 中国大陆 · 财经媒体（P0 资产关联）

| 源 | 状态 | 证据 |
|---|---|---|
| 财联社 | ✅ | 50 行落 2026-12（实抓） |
| 第一财经 | ✅ | 30 行落 2026-12（新行健康；49 条老残留滚动中） |
| 21世纪经济报道 | ✅ | URL+相对时间兜底后新行全带日期 |
| 界面快讯 | ✅ | 新行全带日期（老残留滚动中） |
| 财新 | ✅ | 4 行落 2026-12 |
| 观察者网 | ✅ | 165/174 带日期（剩 9 条社区帖三无，诚实 unknown） |
| 证券之星 | ✅ | URL 日期 + GBK 解码修复，新行全带日期 |
| 金融界 | ✅ | 斜杠日期兜底，新行 56 行全带日期 |
| 澎湃/凤凰/腾讯724 | 🟡 | 在册，未单验 |
| 证券时报/中证报/上证报系 | 🟡 | `cn-zqrb/cn-cnstock/cn-stcn/cn-cs` 在册，cnstock 新行已验带日期 |
| 格隆汇/智通（港股） | 🟡 | `cn-gelonghui-live/news`、`cn-zhitong-recommend` 在册，未单验 |
| 钛媒体/界面/投中/投资界/创业邦类 | ✅/🟡 | tmtpost/jiemian/chinaventure 新行已带日期；pedaily 未单验 |

## 中国大陆 · 社区与另类（P1 注意力/情绪，雪球/淘股吧）

| 源 | 状态 | 证据 |
|---|---|---|
| 雪球热帖 | 🔴 | `cn-xueqiu-hot` 死于 WAF |
| 淘股吧指数/热榜 | ✅/🟡 | `cn-tgb-index` 在册；toutiao 热榜改 useObservedAt，老 401 行已删 |
| 东财股吧/同花顺/股吧 | ✅/⚠️ | `cn-eastmoney-guba`、`cn-10jqka-news`（25 行）、sina-guba（4 行论坛帖无时间信号，不可修） |
| B站/知乎类/V2EX/开源中国 | 🟡 | 在册，未单验；属噪音源，P1 备用 |

## 中国香港（P0 港股事实/传导）

| 源 | 状态 | 证据 |
|---|---|---|
| 港交所监管通告 | ✅ | `hk-hkex-regulatory`（离线样本覆盖） |
| HK ISD 新闻公报 | ✅ | news-roll 每 6h，410 条在库，最新今日 |
| SCMP 工商/经济 | ✅ | 各 50 行落 2026-12（实抓） |

## 美国（P0 全球资产传导/宏观）

| 源 | 状态 | 证据 |
|---|---|---|
| Fed 新闻 | ✅ | `rss-fed-press` 20 行（11 月） |
| SEC EDGAR 10-K | ✅ | 离线样本覆盖（Vestis/SolarWindow） |
| CNBC×4/MarketWatch×2 | ✅/⚠️ | CNBC 全过；marketwatch-top 正常，pulse 停在 2024-10（源端停更） |
| NYT×2/WSJ/Yahoo | ✅ | business/economy/market 各 20-61 行落 2026-12 |
| Bloomberg/Finviz×2/Barron's | ✅ | bloomberg 20 行；finviz/reuters 181 行全带日期（开关+兜底后）；barrons 5 行 |
| Fed/ECB 记者会 | ✅ | ecb 15 行落 2026-12 |
| FRED/BLS/BEA | 🟡 | FRED 19/19 到 12-03；akshare 改名 6 处已修并验证；END 已滚动；退避机制已提交（失败计数跨轮持久化+3振出局+限流停60秒不重试）；43/68 在库，25 个 push2 待解封后补拉；BLS/BEA 仍无独立源 |
| SeekingAlpha/TheStreet/FinJuice/Finbold | ✅ | 11-100 行落 2026-12 |
| 科技线（TC/Verge/Ars/HN/Apple/MSFT） | ✅ | 5-30 行落 2026-12（microsoft 落 2025-04 分区，源旧） |
| TruthSocial | 🔴 | dead（fail 4） |

## 欧洲（P0 传导）

| 源 | 状态 | 证据 |
|---|---|---|
| ECB 新闻 | ✅ | 见美国表 |
| FT/Economist | ✅/⚠️ | FT 11 行正常；Economist 300 行落 2026-07（源端 5 个月未更新） |

## 新加坡/亚洲（P0 区域）

| 源 | 状态 | 证据 |
|---|---|---|
| 早报实时 | ✅ | 新行全带日期（tier3 吃 story 日期；36 条老残留） |
| 参考消息 | 🟡 | `cn-cankaoxiaoxi` 在册，未单验 |

## 加密全球（P0 商品/Crypto 传导 + P1 情绪）

| 源 | 状态 | 证据 |
|---|---|---|
| CoinDesk/CoinTelegraph/TheBlock/Decrypt/BitMag | ✅ | 10-37 行落 2026-12（CoinDesk 曾限流，重试后过） |
| X 加密账号（cz/vitalik/whale等） | 🔴 | 基本全 dead（登录墙） |
| BlockBeats/PANews/TechFlow（中文加密媒体） | 🟡 | `x-blockbeats/panewscn/techflowpost` 在册（X 源，dead 概率高） |

## X/社交跨国（P1 注意力，基本阵亡）

| 源 | 状态 | 证据 |
|---|---|---|
| X 英文财经号（zerohedge/kobeissi等） | 🔴 | 20+ 死（fail 2，6 小时探针续命中） |
| 微博热搜 | 🔴 | dead |
| weibo/toutiao 热榜 | ✅ | toutiao 改 useObservedAt + 老行已删；weibo 未动 |

## 缺口清单（按 P0 优先）

1. 发改委/工信部 ✅已补（均合入 review）。
2. FRED 已回填（19/19 到 12-03）+ END 已滚动 + akshare 改名已修；剩 25 个 push2 资产待解封后补拉 + BLS/BEA（可先用 FRED 里的 CPI/失业率顶）。
3. 巨潮直连 ✅已补（`cn-cninfo-latest`，2026-12-05 落地）。
4. X 系方案（agent 登录还是放弃）+ wallstreetcn/雪球复活评估。
5. P1：产业链/预期/状态三块全空；新闻标注 `label_news.py` 未验。
