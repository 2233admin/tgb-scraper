"""Maintenance-only configuration; never exported or loaded from a user's workspace."""

from nmd_runtime import api_setup
import operator_config.keys as operator_keys

PRIVATE = {"jin10": "金十 MCP", "tushare-replay": "TuShare Replay 中继"}
USAGE = "维护端专用：config set jin10 / config set tushare-replay；用 config test 替换 config set 即可单次取样。"


def check(name, saved=None):
    if saved is not None and not api_setup.confirm(
        f"立即测试刚保存的 {name} Key？可能消耗一次额度。"
    ):
        return "已跳过测试，Key 已保留。"
    if name == "jin10":
        if saved is not None and operator_keys.environment(name) not in (None, saved):
            return "未测试：当前环境变量覆盖新 Key。"
        try:
            from jin10.mcp import probe_connection
        except ImportError:
            raise ValueError(
                "未测试：请在维护端安装 requirements-jin10.txt。"
            ) from None
        return probe_connection()
    from operator_config.sample import sample

    key = saved if saved is not None else operator_keys.resolve(name)
    if not key:
        raise ValueError("未测试：没有该来源的 Key。")
    return sample(name, key)


def configure(root, selection):
    if not selection or selection == ["set"]:
        print(USAGE)
    if len(selection) == 1 and selection[0] in (*PRIVATE, "operator"):
        return USAGE
    if len(selection) == 2 and selection[1] in PRIVATE:
        if selection[0] == "set":
            return operator_keys.enter(selection[1], after_save=check)
        if selection[0] == "test":
            return check(selection[1])
    return api_setup.configure(root, selection)
