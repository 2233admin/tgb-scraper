"""从 Kaze(CDP) 读 tgb.cn cookie，落 cookies.json 供 httpx 复用。

Kaze 必须带 --remote-debugging-port=9222 启动，且开着 www.tgb.cn 标签。
"""
import json
import sys
import urllib.request
from pathlib import Path
from tempfile import NamedTemporaryFile

from websockets.sync.client import connect

from nmd_runtime.opencli_run import registered_cdp

CDP = registered_cdp()


def find_page(domain: str) -> str:
    with urllib.request.urlopen(f"{CDP}/json/list", timeout=5) as r:
        pages = json.load(r)
    cands = [p for p in pages
             if p.get("type") == "page" and domain in (p.get("url") or "")
             and "CertPage" not in p["url"]]
    if cands:
        return cands[0]["webSocketDebuggerUrl"]
    raise SystemExit(f"Kaze 里没有 {domain} 标签；先打开并登录")


def main(domain: str = "tgb.cn", out: str = "cookies.json") -> None:
    with connect(find_page(domain), max_size=2**24) as ws:
        ws.send(json.dumps({"id": 1, "method": "Network.getAllCookies"}))
        while True:
            msg = json.loads(ws.recv())
            if msg.get("id") != 1:
                continue
            if "error" in msg:
                raise SystemExit(f"CDP 失败: {msg['error']}")
            cks = [c for c in msg["result"]["cookies"] if c["domain"].endswith(domain)]
            if not cks:
                raise SystemExit(f"没有 {domain} cookie，Kaze 里登录一下")
            target = Path(out)
            with NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as f:
                staged = Path(f.name)
            try:
                with staged.open("w", encoding="utf-8") as f:
                    json.dump(cks, f, ensure_ascii=False)
                staged.replace(target)
            finally:
                staged.unlink(missing_ok=True)
            print(f"{len(cks)} cookies -> {out}")
            return


if __name__ == "__main__":
    main(*sys.argv[1:])