"""Provider credentials: explicit terminal entry and per-consumer resolution."""

import getpass
import os
import sys
import warnings

TARGET = {
    "fmp": "news-and-market-data/fmp",
    "tushare-pro": "news-and-market-data/tushare-pro",
}
ENV = {
    "fmp": ("OPENALICE_FMP_API_KEY",),
    "tushare-pro": ("TUSHARE_TOKEN",),
}
LABEL = {
    "fmp": "FMP 美股标的资料",
    "tushare-pro": "TuShare Pro 官方联播样本",
}


def _backend():
    if os.name != "nt":
        raise ValueError(
            "Secure saving requires Windows Credential Manager; use a provider environment variable on this platform."
        )
    try:
        from win32ctypes.pywin32 import pywintypes, win32cred
    except ImportError:
        raise ValueError(
            "Windows key storage requires pywin32-ctypes==0.2.3 in this Python environment."
        ) from None
    return win32cred, pywintypes.error


def read_saved(provider):
    return read_target(TARGET[provider])


def read_target(target):
    cred, error = _backend()
    try:
        row = cred.CredRead(target, cred.CRED_TYPE_GENERIC)
        return row["CredentialBlob"].decode("utf-16-le") if row is not None else None
    except error as exc:
        if exc.winerror == 1168:  # ERROR_NOT_FOUND, not an inaccessible vault
            return None
        raise ValueError(
            "Unable to read Windows Credential Manager for this user."
        ) from None
    except UnicodeError:
        raise ValueError(
            "The stored credential is not a valid Windows Unicode credential."
        ) from None


def write_saved(provider, value):
    return write_target(TARGET[provider], provider, value)


def write_target(target, provider, value):
    cred, error = _backend()
    try:
        cred.CredWrite(
            dict(
                Type=cred.CRED_TYPE_GENERIC,
                TargetName=target,
                Persist=cred.CRED_PERSIST_LOCAL_MACHINE,
                CredentialBlob=value,
                UserName=provider,
            )
        )
    except error:
        raise ValueError("Unable to save in Windows Credential Manager.") from None


def environment(provider):
    return first_environment(ENV[provider])


def first_environment(names):
    return next((v for k in names if (v := os.environ.get(k, "").strip())), None)


def resolve(provider):
    return environment(provider) or (read_saved(provider) if os.name == "nt" else None)


def terminal():
    return sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty()


def enter(provider=None, *, after_save=None):
    return enter_key(provider, LABEL, read_saved, write_saved, environment, after_save)


def enter_key(provider, labels, read_saved, write_saved, environment, after_save):
    if not terminal():
        raise ValueError(
            "Key entry requires an interactive terminal; do not pipe a key or pass it on the command line."
        )
    try:
        if provider is None:
            options = tuple(labels)
            for i, name in enumerate(options, 1):
                print(f"{i}. {labels[name]}")
            selection = input("选择编号（回车退出）：").strip()
            if not selection:
                return "未更改。"
            if selection not in {str(i) for i in range(1, len(options) + 1)}:
                raise ValueError("请选择菜单中的编号。")
            provider = options[int(selection) - 1]
        print(f"{labels[provider]} → 当前 Windows 用户凭据（此账户的工作区共用）")
        if (
            read_saved(provider) is not None
            and input("已有凭据。替换会影响同一账户的调用。覆盖？[y/N] ").lower() != "y"
        ):
            return "未更改。"
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            value = getpass.getpass("输入 Key（不回显；回车取消）：")
    except (EOFError, KeyboardInterrupt):
        return "已取消，未更改。"
    except getpass.GetPassWarning:
        raise ValueError(
            "Hidden terminal input unavailable; no credential saved."
        ) from None
    if not value.strip():
        return "未更改。"
    if (
        len(value) > 1280
        or not value.isascii()
        or not value.isprintable()
        or any(c.isspace() for c in value)
    ):
        raise ValueError(
            "Key must be 1–1280 printable ASCII characters without whitespace; not saved."
        )
    write_saved(provider, value)
    override = (
        " 当前环境变量优先，将覆盖已保存的 Key。" if environment(provider) else ""
    )
    if after_save is None:
        return "已保存到 Windows 凭据管理器；未联网验证。" + override
    print("已保存到 Windows 凭据管理器。" + override)
    return after_save(provider, value)
