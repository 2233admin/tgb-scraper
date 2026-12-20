"""OpenCLI 调用：守护进程不可用时改走 Chrome CDP 直连。

OpenCLI 默认靠本机守护进程(127.0.0.1:19825)连浏览器扩展。Windows 的保留
端口段(WSL/Hyper-V 动态占用)可能盖住这个端口，守护进程 bind 失败，所有站点
适配器一起报 BROWSER_CONNECT。此时改用 CDP 直接驱动一个本地 Chrome，不依赖
扩展，也不依赖固定端口。

需要登录态的站点(douyin search)拿不到登录态，调用方要关掉这个回退。
"""
from __future__ import annotations

import atexit
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

EXE = Path.home() / "AppData/Roaming/npm/opencli.cmd"
# 守护进程起不来，或者浏览器桥接失败，两种情况都能换 CDP 再试。
BRIDGE_ERRORS = (
    "BROWSER_CONNECT",
    "Failed to start opencli daemon",
    "Cannot access a chrome-extension:// URL of different extension",
)
CHROME_PATHS = (
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
)
CDP_READY_TIMEOUT = 30
DEFAULT_CDP = "http://127.0.0.1:9222"


def registered_cdp() -> str:
    """已登记的浏览器端点：TGB_BROWSER_CDP 优先，缺省本机 Kaze 端口。"""
    return os.environ.get("TGB_BROWSER_CDP", "").strip() or DEFAULT_CDP


def chrome_path() -> str | None:
    """Chrome 可执行文件路径。"""
    for path in CHROME_PATHS:
        if path.exists():
            return str(path)
    return shutil.which("chrome")


def free_port() -> int:
    """一个当前没人占的本地端口。"""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def cdp_ready(endpoint: str) -> bool:
    """CDP 端点是否已经能应答。"""
    try:
        with urllib.request.urlopen(f"{endpoint}/json/version", timeout=2) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError):
        return False


def is_bridge_failure(output: str) -> bool:
    """这次失败是不是浏览器桥接本身坏了。"""
    return any(marker in output for marker in BRIDGE_ERRORS)


_chrome: subprocess.Popen | None = None
_profile: str | None = None
_endpoint: str | None = None


def _cleanup() -> None:
    global _chrome, _profile
    if _chrome is not None:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(_chrome.pid), "/T", "/F"],
                capture_output=True,
                check=False,
            )
        else:
            _chrome.terminate()
        _chrome = None
    if _profile:
        shutil.rmtree(_profile, ignore_errors=True)
        _profile = None


def _spawn_chrome() -> str | None:
    """起一个带调试端口的本地 Chrome，返回它的 CDP 端点。"""
    global _chrome, _profile
    executable = chrome_path()
    if executable is None:
        return None
    port = free_port()
    _profile = tempfile.mkdtemp(prefix="opencli-cdp-")
    # 必须是有界面的 Chrome：headless 会被小红书的风控页拦下，页面不 hydrate，
    # 适配器读不到 Pinia store，只会报 no_pinia。窗口放到屏幕外，避免打扰用户。
    _chrome = subprocess.Popen(
        [
            executable,
            f"--remote-debugging-port={port}",
            f"--user-data-dir={_profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--window-position=-32000,-32000",
            "--window-size=1280,900",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    endpoint = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + CDP_READY_TIMEOUT
    while time.monotonic() < deadline:
        if cdp_ready(endpoint):
            return endpoint
        if _chrome.poll() is not None:
            break
        time.sleep(0.5)
    _cleanup()
    return None


def ensure_cdp() -> str | None:
    """一个能用的 CDP 端点：先用已有的，再自己起一个 Chrome。

    端点写进 OPENCLI_CDP_ENDPOINT，后面的调用直接走 CDP，不再先撞守护进程。
    """
    global _endpoint
    if _endpoint and cdp_ready(_endpoint):
        return _endpoint
    configured = os.environ.get("OPENCLI_CDP_ENDPOINT", "").strip()
    if configured and cdp_ready(configured):
        _endpoint = configured
        return _endpoint
    # 已登记端点（默认 Kaze）：优先用它，别启无登录态的临时 Chrome。
    kaze = registered_cdp()
    if cdp_ready(kaze):
        _endpoint = kaze
        os.environ["OPENCLI_CDP_ENDPOINT"] = kaze
        print(f"浏览器端点：已登记 {kaze}", file=sys.stderr)
        return _endpoint
    _endpoint = _spawn_chrome()
    print(f"浏览器端点：已登记 {kaze} 不可达，临时 Chrome 兜底", file=sys.stderr)
    if _endpoint:
        os.environ["OPENCLI_CDP_ENDPOINT"] = _endpoint
    return _endpoint


def _invoke(
    args: list[str],
    timeout: float,
    stdout,
    stderr,
    env: dict | None = None,
) -> subprocess.CompletedProcess:
    for stream in (stdout, stderr):
        if hasattr(stream, "seek"):
            stream.seek(0)
        if hasattr(stream, "truncate"):
            stream.truncate(0)
    command = [str(EXE) if EXE.exists() else "opencli", *args]
    extra = {"env": env} if env else {}
    if stdout is None and stderr is None:
        return subprocess.run(command, capture_output=True, timeout=timeout, **extra)
    return subprocess.run(command, stdout=stdout, stderr=stderr, timeout=timeout, **extra)


def _peek(stream, captured: bytes | None) -> str:
    """读出这次调用的输出，不动调用方自己的流。"""
    if stream is None:
        data = captured or b""
    else:
        position = stream.tell()
        stream.seek(0)
        data = stream.read()
        stream.seek(position)
    if isinstance(data, bytes):
        return data.decode("utf-8", "replace")
    return data if isinstance(data, str) else ""


def run(
    args: list[str],
    timeout: float = 180,
    stdout=None,
    stderr=None,
    cdp_fallback: bool = True,
) -> subprocess.CompletedProcess:
    """跑一条 opencli 命令；浏览器桥接坏了就换 CDP 再试一次。

    CDP 再试也失败时，返回第一次的结果，调用方看到的仍是根因。
    """
    process = _invoke(args, timeout, stdout, stderr)
    output = _peek(stderr, process.stderr) + _peek(stdout, process.stdout)
    if process.returncode == 0 or not is_bridge_failure(output) or not cdp_fallback:
        return process
    endpoint = ensure_cdp()
    if endpoint is None:
        return process
    retry = _invoke(args, timeout, stdout, stderr, {**os.environ, "OPENCLI_CDP_ENDPOINT": endpoint})
    if retry.returncode == 0:
        return retry
    return process


atexit.register(_cleanup)
