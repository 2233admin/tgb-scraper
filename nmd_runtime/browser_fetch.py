"""用 Kaze（CDP）抓页面 HTML：过 WAF、带登录态，返回渲染后的 outerHTML。"""
import json
import time
import urllib.request

from websockets.sync.client import connect

from nmd_runtime.opencli_run import registered_cdp

CDP = registered_cdp()


def page_ws(domain: str = "tgb.cn") -> str:
    with urllib.request.urlopen(f"{CDP}/json/list", timeout=5) as r:
        pages = json.load(r)
    for p in pages:
        if p.get("type") == "page" and domain in (p.get("url") or ""):
            return p["webSocketDebuggerUrl"]
    for p in pages:
        if p.get("type") == "page" and (p.get("url") or "").startswith("http"):
            return p["webSocketDebuggerUrl"]
    raise SystemExit("Kaze 里没有可用的 http 标签")


class Tab:
    def __init__(self, domain: str = "tgb.cn"):
        self.ws = connect(page_ws(domain), max_size=2**26)
        self.i = 0

    def call(self, method, params=None):
        self.i += 1
        self.ws.send(json.dumps({"id": self.i, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.i:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def html(self, url, wait=2.5) -> str:
        self.call("Page.enable")
        navigation = self.call("Page.navigate", {"url": url})
        if navigation.get("errorText"):
            raise RuntimeError(f"Page.navigate {url}: {navigation['errorText']}")
        time.sleep(wait)
        r = self.call("Runtime.evaluate",
                      {"expression": "document.documentElement.outerHTML", "returnByValue": True})
        return r["result"]["value"]

    def json(self, url, wait=1.5) -> str:
        """在真实页面里 fetch，绕开 WAF 的 JS 挑战。"""
        from urllib.parse import urlparse

        origin = urlparse(url)
        self.call("Page.enable")
        self.call("Page.navigate", {"url": f"{origin.scheme}://{origin.netloc}/"})
        time.sleep(wait)
        expr = (f"fetch({json.dumps(url)}, {{credentials:'include'}})"
                ".then(r => r.text())")
        r = self.call("Runtime.evaluate",
                      {"expression": expr, "awaitPromise": True, "returnByValue": True})
        value = r.get("result", {}).get("value")
        if not isinstance(value, str):
            raise RuntimeError(f"CDP fetch 非文本返回: {value!r:.200}")
        return value

    def close(self):
        self.ws.close()


def fetch(url: str, wait: float = 2.5, domain: str = "tgb.cn") -> str:
    t = Tab(domain)
    try:
        return t.html(url, wait)
    finally:
        t.close()


def fetch_json(url: str, domain: str = "xueqiu.com", wait: float = 1.5) -> str:
    t = Tab(domain)
    try:
        return t.json(url, wait)
    finally:
        t.close()


if __name__ == "__main__":
    import sys
    print(fetch(sys.argv[1])[:500])