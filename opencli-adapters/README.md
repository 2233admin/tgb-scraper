# OpenCLI 财经快讯适配器

这两个文件取自 `@jackwener/opencli` 2.0.2 的 `clis/`，保留上游 [Apache-2.0 许可](LICENSE)。本仓的东方财富适配器把快讯 `code` 加入输出；新浪财经适配器把 `docurl` 作为 `url` 输出。上游没有给值时均返回空字符串。

## 安装（PowerShell）

在仓库根目录，用**实际运行采集任务的账户**执行。只复制这两个文件到用户目录；重复运行会刷新这两个副本，如有自行修改请先备份。

```powershell
$ErrorActionPreference = 'Stop'
foreach ($file in 'eastmoney/kuaixun.js', 'sinafinance/news.js') {
    $dest = Join-Path "$HOME/.opencli/clis" $file
    New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
    Copy-Item -LiteralPath "opencli-adapters/$file" -Destination $dest -Force
}
```

2.0.2 启动时先加载内置命令，再加载用户同名命令，因此调用方不必改命令。安装位置不在 npm 全局包内，全局包升级不会替换仓库源文件；升级后仍应复核新版本的加载行为。要取消覆盖，只移走上述两个用户副本。

## 验证加载与输出

```powershell
opencli --version
opencli eastmoney kuaixun --help
opencli sinafinance news --help
opencli eastmoney kuaixun --limit 1 -f json
opencli sinafinance news --limit 1 -f json
```

在 2.0.2 下，两条帮助描述应分别出现 `tgb-scraper: code` 和 `tgb-scraper: url`，用于区分实际选中的用户命令与全局包里已有的补丁。最后两条需要联网：检查返回的新闻行分别含 `code` 和 `url` 键，不要求每条新闻的值都非空。
