# 在助手里直接问财报、新闻和历史数据

把完整 ZIP 解压到一个新的研究目录（保留隐藏目录 `.agents`）。用支持本机终端的 Codex 打开这个目录，把下面这句话发给它：

> 请读取这个目录里的 README，把随包的财经查询工具安装到这个项目的 Python 3.15 虚拟环境。不要改全局设置。先离线列出不用填日期的来源，再帮我联网查亚华电子以前为什么上龙虎榜，给我日期和出处，不下载日档。

助手需要本机执行权限；联网查源需要相应的网络权限。技能目录是 `.agents/skills/news-and-market-data/`。Codex 中可用 `$news-and-market-data` 显式指定。Claude Code 用户可将这个技能目录复制到当前项目的 `.claude/skills/`（已有同名技能不要覆盖），再从项目打开 Claude Code，用 `/news-and-market-data` 调用。

## 安装本地接口

需要 Python 3.15。以下命令在解压目录执行。已安装 uv 时，以下两条命令只创建并使用本项目的 `.venv`，不改系统 Python：

```console
uv venv --python 3.15 .venv
uv pip install --python .venv wheels/news_and_market_data-0.1.0a19-py3-none-any.whl
```

Windows 上依赖 `pywin32-ctypes==0.2.3`，没有本地缓存时安装器需要从软件源下载。没有 uv 也可用 Python 3.15 的 `venv` 创建并激活独立环境，再执行 `python -m pip install wheels/news_and_market_data-0.1.0a19-py3-none-any.whl`。

Windows 首次检查（macOS/Linux 将命令开头换成 `.venv/bin/news-and-market-data`）：

```console
.venv/Scripts/news-and-market-data.exe --workspace my-data research --offline --json "哪些来源不用日期"
```

返回 11 个来源及示例问法，证明本机接口可调用，不证明源站此时在线。用「看一条最新财经新闻」或「亚华电子以前为什么上龙虎榜？」查源站。「查本地历史：301337」只查已下载的日档。联网查 SEC 财报需要你自己的真实联系标识；可以跳过，不影响其他查询。没有助手时，去掉 `--offline --json` 和问题文本，直接在终端对话。

本包不启动服务器，不收集安装者凭证，不附历史数据库。软件许可见 LICENSE 和 NOTICE；查询到的第三方资料仍受其原有使用条件约束。
