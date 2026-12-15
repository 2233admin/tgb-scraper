"""Checkout-only provider credentials for operator jobs."""
import os

from nmd_runtime import credentials

TARGET = {
    "jin10": "cn-corpus-kit/jin10-mcp",
    "tushare-replay": "cn-corpus-kit/history/tushare-news-replay",
}
ENV = {
    "jin10": ("JIN10_MCP_TOKEN", "JIN10_MCP_BEARER_TOKEN"),
    "tushare-replay": ("TUSHARE_REPLAY_KEY",),
}
LABEL = {
    "jin10": "金十 MCP（维护端）",
    "tushare-replay": "TuShare Replay 中继（维护端）",
}


def environment(provider):
    return credentials.first_environment(ENV[provider])


def _read_saved(provider):
    return credentials.read_target(TARGET[provider])


def _write_saved(provider, value):
    credentials.write_target(TARGET[provider], provider, value)


def resolve(provider):
    return environment(provider) or (_read_saved(provider) if os.name == "nt" else None)


def enter(provider, *, after_save=None):
    return credentials.enter_key(provider, LABEL, _read_saved, _write_saved, environment, after_save)
