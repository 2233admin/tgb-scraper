# 架构优化清单：参照 OpenCLI Admin

参照源：`opencli-admin` skill（仓库 2233admin/opencli-admin）、本地仓 `D:/projects/opencli-Razormind`。目标架构已写进 `ssot/` design（browser 资源池容器 + REQ-3），本清单是后续逐片实施的依据。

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
| P3 | 启动守卫 | `hot_crawler.py` 的 :8787 服务没有绑定守卫 |
| P3 | ADR / 设计锁定 | 决策只留在会话记录里，SSoT design 已建、补位进行中 |

## 实施切片（按序）

- P0 浏览器端点池单一配置：两处 9222 改读同一配置（环境变量 `TGB_BROWSER_CDP`，默认 `http://127.0.0.1:9222`）；实际使用的端点写进采集日志；临时 Chrome 兜底保留但必须显式打点。验收：改环境变量后 OpenCLI 兜底与 CDP 源走同一个新端点。
- P1 Source State 合并视图：把健康、已见、版本合成一个只读状态输出，不改现有写入路径。
- P1 Capability Gap：`parse_web_html` 遇未知版式时显式报错并带源编号进健康明细，不再静默累计失败。
- P2 Recovery Case 清单：状态命令输出死源待办清单（源、失败原因、最后成功时间）。
- P2 注册表版本化：每次运行启动时快照 `sources.json` 的哈希写进运行日志。
- P3 其余项按需再排。
