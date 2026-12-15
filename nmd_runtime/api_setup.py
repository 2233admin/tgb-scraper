"""Offline setup guidance for public providers; live samples require consent."""

import os

from . import credentials
from .openalice_feeds import bridge_needs

SIGNUP = {
    "fmp": (
        "FMP 美股标的资料",
        "https://site.financialmodelingprep.com/register",
        "登录 FMP 后在 Dashboard 复制自己的 API Key：https://site.financialmodelingprep.com/developer/docs/dashboard",
        "测试只查 AAPL 标的资料，不验证实时价格或 K 线权限。",
    ),
    "tushare-pro": (
        "TuShare Pro 官方联播样本",
        "https://tushare.pro/weborder/#/login",
        "登录后到「个人中心 → 账号与TOKEN」复制 Token：https://tushare.pro/document/1?doc_id=39",
        "测试只查一个播出日；注册不等于已开通 cctv_news 新闻资讯权限。",
    ),
}
MENU = {
    "fmp": SIGNUP["fmp"][0],
    "sec": "SEC 美股公司公告（免 Key）",
    "us": "美股名单与公开行情（免 Key）",
    "tushare-pro": SIGNUP["tushare-pro"][0],
}
US = """美股名单与公开行情不需注册或填写 Key。以下命令按需联网，并刷新本地快照：
  Nasdaq 名单：news-and-market-data market refresh-us
  CNBC 报价与 Nasdaq 盘后数据：news-and-market-data market refresh us MSFT AAPL
免 Key 不保证实时性、可用性或再分发权。本向导未发起请求。"""
SEC = """SEC issuer filings / SEC 公司公告：免注册，免 API Key。
Contact: {} (SEC_USER_AGENT; presence only)
安装版直接问季度财报：news-and-market-data research（首次联网需真实的机构或姓名及联系邮箱）。
读本地 filings manifest 无需配置。单独使用 8-K 公告采集脚本时，从源码包根目录执行：
1. python -m pip install -r collectors/sec/requirements.txt
2. 设置自己的机构名和联系邮箱（ASCII），不是账户密码：
   PowerShell: $env:SEC_USER_AGENT = Read-Host 'Organization and contact email'
   Bash:       IFS= read -r -p 'Organization and contact email: ' SEC_USER_AGENT; export SEC_USER_AGENT
3. python collectors/sec/sec_filing.py --help
官方说明：https://www.sec.gov/search-filings/edgar-application-programming-interfaces"""
HELP = """API setup / API 配置引导（离线）
终端运行 news-and-market-data config，按用途选择。美股官方 Key：config fmp；公告：config sec；公开报价：config us；官方联播：config tushare-pro。
Windows 保存：config set fmp；单次取样：config test fmp。勿在命令行传入 Key。"""


def can_save():
    return os.name == "nt"


def enrollment(name):
    label, url, location, scope = SIGNUP[name]
    return f"{label}\n官方申请：{url}\n{location}\n{scope}"


def guide(root, topic=None):
    if topic is None:
        return HELP
    if topic == "sec":
        return SEC.format(
            "set" if os.environ.get("SEC_USER_AGENT", "").strip() else "not set"
        )
    if topic == "us":
        return US
    if topic == "coinglass":
        return "只读归档，免 Key。news-and-market-data data query coinglass_replay --limit 1"
    if topic == "tushare":
        topic = "tushare-pro"
    env = credentials.ENV[topic][0]
    text = (
        f"{enrollment(topic)}\nWindows：news-and-market-data config set {topic}（当前 Windows 用户凭据管理器）；"
        f"其他系统请通过自己的环境管理工具设置 {env}。\n"
        f"Environment: {'set' if credentials.environment(topic) else 'not set'} ({env}; saved key not inspected)\n"
        f"重测：news-and-market-data config test {topic}；未发起请求。"
    )
    if topic == "fmp":
        needs = bridge_needs(topic, root=root / ".tools/openalice-01919e97")
        text += (
            "\nBridge: "
            + (
                "; ".join(needs)
                if needs
                else "pinned script found; node found (version unchecked)"
            )
            + "\n标的连接测试不需要桥接脚本。market feed fmp 另需 Node 22.19+ 及 README 指定版本的 fmp.ts。"
        )
    return text


def confirm(message):
    try:
        return input(message + " [y/N] ").strip().lower() == "y"
    except (EOFError, KeyboardInterrupt):
        return False


def _sample(name, key=None):
    from .provider_sample import sample

    value = credentials.resolve(name) if key is None else key
    if not value:
        raise ValueError(
            f"没有该来源的 Key；请运行 news-and-market-data config {name} 查看申请方法。"
        )
    return sample(name, value)


def _after_save(name, key):
    if not confirm(f"立即测试刚保存的 {name} Key？仅取一个样本，可能消耗额度。"):
        return "已跳过测试，Key 已保留。"
    return _sample(name, key)


def _choose(root):
    for i, label in enumerate(MENU.values(), 1):
        print(f"{i}. {label}")
    choice = input("选择用途（回车退出）：").strip()
    if not choice:
        return "未更改。"
    if choice not in {str(i) for i in range(1, len(MENU) + 1)}:
        raise ValueError("请选择菜单中的编号。")
    name = tuple(MENU)[int(choice) - 1]
    if name not in SIGNUP:
        return guide(root, name)
    print(enrollment(name))
    action = input("1. 已有 Key　2. 去官网申请　回车跳过：").strip()
    if not action:
        return "已跳过，未保存、未测试。"
    if action not in {"1", "2"}:
        raise ValueError("请选择 1、2 或回车跳过。")
    if action == "2":
        print("请在浏览器打开上面的官方申请地址；工具不会代你开户或订阅。")
        if not confirm("已取得自己的 Key，继续配置？"):
            return "已跳过，未保存、未测试。"
    if not can_save():
        return guide(root, name)
    return credentials.enter(name, after_save=_after_save)


def configure(root, selection):
    if not selection or selection == ["set"]:
        if not credentials.terminal():
            if selection:
                raise ValueError("Key entry requires an interactive terminal.")
            return HELP
        try:
            return _choose(root)
        except (EOFError, KeyboardInterrupt):
            return "已取消，未更改。"
    if len(selection) == 1 and selection[0] in (*MENU, "tushare", "coinglass"):
        return guide(root, selection[0])
    if len(selection) == 2 and selection[1] in SIGNUP:
        action, name = selection
        if action == "test":
            return _sample(name)
        if action == "set":
            if not credentials.terminal():
                raise ValueError("Key entry requires an interactive terminal.")
            if not can_save():
                return guide(root, name)
            print(enrollment(name))
            return credentials.enter(name, after_save=_after_save)
    raise ValueError(
        "Use config to select a supported source; enter a key only at the hidden prompt."
    )
