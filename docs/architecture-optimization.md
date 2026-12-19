# 架构优化清单：参照 OpenCLI Admin

参照源：`opencli-admin` skill（仓库 2233admin/opencli-admin）、本地仓 `D:/projects/opencli-Razormind`。目标架构已写进 `ssot/` design（browser 资源池容器 + REQ-3），本清单是后续逐片实施的依据。
## 整理思路

### 原则

- 状态一等：源的健康、已见、版本是可查询的对象，不是散落文件里的计数。
- 失败显式：缺能力报 Capability Gap，死源进 Recovery Case，不静默累计失败次数。
- 配置集中：浏览器端点、注册表这类运行配置只有一个读取点，改一处全生效。
- 运行可追溯：每次运行绑定注册表版本，实际用的浏览器端点写进日志。
- 先窄后宽：先统一端点和状态视图，再动进 recovery 与版本化，不大改写入路径。

### 目标形态

- 浏览器是受治理的资源池：已登记端点（默认 Kaze CDP `http://127.0.0.1:9222`，env `TGB_BROWSER_CDP` 可覆盖）是浏览器类采集的唯一入口；临时 Chrome 只作最后兜底且必须打点（SSoT design 的 browser 容器 + REQ-3）。
- 源状态一个视图：健康、已见集合、文章版本合成只读状态输出，运维只看一处。
- 解析能力可登记：版式抓不到时显式报缺口并带源编号，不靠失败计数猜。
- 失败有待处理清单：死源自动生成 Recovery Case 清单（源、原因、最后成功时间）。
- 运行绑定版本：启动时快照注册表哈希，运行中途改配置不影响本次运行。

## Admin 的关键做法

| 做法 | 出处 |
|---|---|
| 工作流版本不可变、每次运行显式绑定一个版本 | skill `opencli-admin` 的 Domain Language（Workflow Version / Run） |
| Source State 是一等对象（游标、上次见到、健康度） | skill 的 Data 节 |
| Capability Catalog + Capability Gap：缺能力显式阻塞，不静默失败 | skill 的 Nodes 节 |
| Record Candidate 先规范化，通过门后才成为 Record | skill 的 Data 节 |
| 失败进入 Recovery Case，人工可处理 | skill 的 Control 节 |
| Advisory（只建议）/ Automatic（可执行）双模 | skill 的 Control 节 |
| 受治理的浏览器池：端点从配置实时读取，不用进程启动时的旧环境变量 | `D:/projects/opencli-Razormind/backend/main.py:45-71` |
| 启动守卫：配置不安全时拒绝对外服务 | `backend/main.py:74-80`（ADR-0005 bind guard） |
| 锁定设计系统并留 ADR | `docs/DESIGN_SYSTEM.md`、`docs/adr/` |

## 差距与优先级

| 优先级 | Admin 做法 | tgb 现状证据 |
|---|---|---|
| P0 | 浏览器端点池 | 9222 硬编码在 `opencli_run.py` 的 `ensure_cdp` 与 `browser_fetch.py` 两处；`OPENCLI_CDP_ENDPOINT` 只有 OpenCLI 路径认；探不到 Kaze 时静默另起无登录态的临时 Chrome |
| P1 | Source State 一等对象 | 健康在 `data/health.json`（175 源、44 死）、已见在 `state.db`、文章版本在 `acquisition-cache.sqlite3`，三处分散 |
| P1 | Capability Gap 显式失败 | 解析分支硬编码在 `news.py` 的 `parse_web_html`（如深交所脚本变量分支），抓不到时只在健康里记失败计数 |
| P2 | Recovery Case | 死源没有待处理清单，靠人工翻 `health.json` |
| P2 | 版本化运行 | `sources.json` 原地修改，每次运行不绑定注册表版本 |
| P3 | Advisory 干跑 | 小时采集直接自动跑；单源 `--source` 算半个干跑 |
| P3 | 启动守卫 | `hot/crawler.py` 的 :8787 服务没有绑定守卫 |
| P3 | ADR / 设计锁定 | 决策只留在会话记录里，SSoT design 已建、补位进行中 |

## 实施切片（按序，含依赖）

- P0 浏览器端点池单一配置（进行中）：`opencli_run.py` 新增 `registered_cdp()`（读 `TGB_BROWSER_CDP`，缺省 `http://127.0.0.1:9222`），`browser_fetch.py`、`cookie_pump.py`、`social/xhs_search.py` 三处硬编码改读同一函数；临时 Chrome 兜底时向 stderr 打点写明已登记端点不可达。验收：全仓无第二处默认端点字面量；改 env 后三处与 OpenCLI 兜底同走新端点。
- P1（已完成）Source State 合并视图：`python news.py --status` 只读输出注册表哈希与源数、健康条目、已见条数、采集批次、死源数，不改写入路径。
- P1（已完成）Capability Gap：`parse_web_html` 选择器命中条目但一条都抽不出时抛 `CapabilityGap`，健康原因记 `capability gap: <源编号>`；选择器零命中仍是合法零新闻（`empty`）。
- P2（已完成）Recovery Case 清单：`--status` 输出死源待办（源、失败次数、原因、最后成功时间，按失败次数降序）。依赖上一项的状态视图，同命令落地。
- P2（已完成）注册表版本化：每次运行启动行输出 `注册表 sha256:<12位> 源 N`；`registry_sha()` 可测。
- P3 其余项（Advisory 干跑、启动守卫、ADR）按需再排。
