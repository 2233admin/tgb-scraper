"""淘股吧抓取解析：列表 -> 正文 -> sqlite 去重 -> parquet。

浏览器只用来续 cookie（cookie_pump.py），抓取全走 httpx。
"""

import argparse
import http.cookiejar
import json
import re
import os
import random
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pyarrow as pa
import pyarrow.parquet as pq
from lxml import html as LH
from rensa import RMinHashDeduplicator

BASE = "https://www.tgb.cn"
BOARDS = ["bbs", "zongban", "jinghua", "shenghuoba"]
UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
]
UA = UA_POOL[0]

SCHEMA = pa.schema(
    [
        ("code", pa.string()),
        ("url", pa.string()),
        ("board", pa.string()),
        ("title", pa.string()),
        ("floor", pa.int32()),
        ("uid", pa.string()),
        ("author", pa.string()),
        ("created_at", pa.string()),
        ("text", pa.string()),
        ("n_img", pa.int32()),
        ("source", pa.string()),
    ]
)

TOP = 'contains(concat(" ", normalize-space(@class), " "), " comment-data ")'
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
BLOCKED = re.compile(r"CertPage|AccessBlock|BlockError|Captcha")


class WafBlocked(RuntimeError):
    """被阿里云 WAF 跳到验证页，必须停手而不是记死信。"""


class LoginRequired(RuntimeError):
    """列表页被站点跳到登录页：匿名能读的页到此为止。"""


class Limiter:
    """令牌桶：每个请求间隔 interval 秒。"""

    def __init__(self, interval: float) -> None:
        self.interval = interval
        self.lock = threading.Lock()
        self.next = 0.0

    def wait(self) -> None:
        with self.lock:
            t = max(time.monotonic(), self.next)
            self.next = t + self.interval * random.uniform(0.75, 1.35)
        d = t - time.monotonic()
        if d > 0:
            time.sleep(d)


def open_state(db: Path) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(db, timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute(
        "CREATE TABLE IF NOT EXISTS seen(code TEXT, floor INT, PRIMARY KEY(code, floor))"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS dead(code TEXT PRIMARY KEY, reason TEXT, ts REAL)"
    )
    c.execute("CREATE TABLE IF NOT EXISTS cooldown(until_ts REAL)")
    cols = {r[1] for r in c.execute("PRAGMA table_info(seen)")}
    if "board" not in cols:
        c.execute("ALTER TABLE seen ADD COLUMN board TEXT DEFAULT 'bbs'")
    return c


def cooldown_until(db: sqlite3.Connection) -> float:
    """冷却截止（unix 秒）；无记录返回 0。"""
    row = db.execute("SELECT until_ts FROM cooldown LIMIT 1").fetchone()
    return float(row[0]) if row else 0.0


def set_cooldown(db: sqlite3.Connection, hours: float) -> float:
    """熔断后写入冷却截止，返回 until_ts。单行表，有则更新。"""
    until = time.time() + hours * 3600
    if db.execute("SELECT COUNT(*) FROM cooldown").fetchone()[0]:
        db.execute("UPDATE cooldown SET until_ts=?", (until,))
    else:
        db.execute("INSERT INTO cooldown(until_ts) VALUES (?)", (until,))
    db.commit()
    return until


def load_cookies(path: Path) -> http.cookiejar.CookieJar:
    cks = json.loads(path.read_text(encoding="utf-8"))
    policy = http.cookiejar.DefaultCookiePolicy(
        strict_ns_domain=http.cookiejar.DefaultCookiePolicy.DomainStrictNonDomain
    )
    jar = http.cookiejar.CookieJar(policy=policy)
    for c in cks:
        domain = c["domain"]
        session = bool(c.get("session"))
        expires = None if session else c.get("expires")
        cookie = http.cookiejar.Cookie(
            version=0,
            name=c["name"],
            value=c["value"],
            port=None,
            port_specified=False,
            domain=domain,
            domain_specified=domain.startswith("."),
            domain_initial_dot=domain.startswith("."),
            path=c.get("path") or "/",
            path_specified=bool(c.get("path")),
            secure=bool(c.get("secure")),
            expires=expires,
            discard=session or not expires,
            comment=None,
            comment_url=None,
            rest={"HttpOnly": c.get("httpOnly")},
        )
        jar.set_cookie(cookie)
    return jar


def cookie_event_hooks(cookies: http.cookiejar.CookieJar) -> dict:
    scoped = httpx.Cookies(cookies)

    def scope_request(request: httpx.Request) -> None:
        request.headers.pop("Cookie", None)
        scoped.set_cookie_header(request)

    def store_response(response: httpx.Response) -> None:
        scoped.extract_cookies(response)

    return {"request": [scope_request], "response": [store_response]}


def _jinghua_terminal_page(doc, page: int) -> bool:
    last_page = doc.xpath('//a[normalize-space(.)="末页"]/@data-page-no')
    disabled_next = doc.xpath(
        '//a[contains(concat(" ", normalize-space(@class), " "), " next-page ") '
        'and contains(concat(" ", normalize-space(@class), " "), " pageDisabled ")]'
    )
    if not last_page or not disabled_next:
        return False
    try:
        return page > int(last_page[0])
    except ValueError:
        return False


def list_codes(
    board: str,
    page: int,
    client: httpx.Client,
    limiter: Limiter,
    *,
    strict: bool = False,
    stats: dict | None = None,
) -> list | None:
    if page == 1:
        urls = [f"{BASE}/{board}/"]
    elif board == "bbs":
        urls = [f"{BASE}/{board}/{page}/0"]
    else:
        urls = [f"{BASE}/{board}/{page}-0", f"{BASE}/{board}/{page}/0"]
    r = None
    used = -1
    first_error = None
    for index, u in enumerate(urls):
        limiter.wait()
        for attempt in range(2):  # a dropped connection is not the page's fault
            try:
                r = client.get(u, timeout=20)
                break
            except httpx.HTTPError as exc:
                if first_error is None:
                    first_error = exc
                if strict and index == len(urls) - 1:
                    raise first_error
                if attempt == 0 and stats is not None:
                    stats["retry"] += 1
                time.sleep(1.0)
        if r is not None:
            used = index
            break
    if r is None:
        if strict and first_error is not None:
            raise first_error
        return []
    if BLOCKED.search(str(r.url)):
        raise WafBlocked(f"列表页被跳转到 {str(r.url).rsplit('/', 1)[-1]}")
    if "sso.tgb.cn" in str(r.url) and "/web/login" in str(r.url):
        raise LoginRequired(f"列表页被重定向到登录页 {str(r.url)}")
    if r.status_code == 404 and not strict:
        return []
    if r.status_code == 404 and used > 0 and first_error is not None:
        raise first_error
    r.raise_for_status()
    if not r.content.strip():
        return []
    doc = LH.fromstring(r.text)
    out = []
    for href in doc.xpath('//a[contains(@href, "/a/")]/@href'):
        code = href.split("/")[2]
        if code and code not in out:
            out.append(code)
    if not out and strict and board == "jinghua" and _jinghua_terminal_page(doc, page):
        return None
    return out


def parse_post(code: str, board: str, body: str) -> tuple:
    doc = LH.fromstring(body)
    title = (doc.xpath("//title/text()") or [""])[0].split("_")[0].strip()
    rows = []
    for it in doc.xpath(f"//div[{TOP}][not(ancestor::div[{TOP}])]"):
        m = re.match(r"reply_(\d+)_(\d+)$", it.get("id") or "")
        if not m:
            continue
        uid, floor = m.group(1), int(m.group(2))
        user = it.xpath('.//div[contains(@class, "comment-data-user")]')
        lines = [
            x.strip()
            for x in (user[0].text_content().splitlines() if user else [])
            if x.strip()
        ]
        box = it.xpath('.//div[contains(@class, "comment-data-text")]')
        text = re.sub(r"\s+", " ", box[0].text_content()).strip() if box else ""
        rows.append(
            {
                "code": code,
                "url": f"{BASE}/a/{code}",
                "board": board,
                "title": title,
                "floor": floor,
                "uid": uid,
                "author": next(
                    (
                        x
                        for x in lines
                        if not DATE.match(x) and x not in ("楼主", "只看TA")
                    ),
                    "",
                ),
                "created_at": next((x for x in lines if DATE.match(x)), ""),
                "text": text,
                "n_img": len(box[0].xpath(".//img")) if box else 0,
                "source": "html",
            }
        )
    return title, rows


def parse_article(code: str, board: str, body: str) -> list:
    """老版博文模板：.article-tittle 标题 + .article-data 作者时间 + .article-content 正文。"""
    doc = LH.fromstring(body)
    title = (doc.xpath("//*[@id='stockTitle']/text()") or [""])[0].strip()
    data = (
        doc.xpath("//*[contains(@class, 'article-data')]")[0]
        if doc.xpath("//*[contains(@class, 'article-data')]")
        else None
    )
    uid = (
        (data.xpath(".//*[@data-userid]/@data-userid") or [""])[0]
        if data is not None
        else ""
    )
    lines = [
        x.strip()
        for x in (data.text_content().splitlines() if data is not None else [])
        if x.strip()
    ]
    box = doc.xpath("//*[contains(@class, 'article-content')]")
    text = re.sub(r"\s+", " ", box[0].text_content()).strip() if box else ""
    if not text:
        return []
    return [
        {
            "code": code,
            "url": f"{BASE}/a/{code}",
            "board": board,
            "title": title,
            "floor": 1,
            "uid": uid,
            "author": next(
                (x for x in lines if not DATE.match(x) and "原创" not in x), ""
            ),
            "created_at": next((x for x in lines if DATE.match(x)), ""),
            "text": text,
            "n_img": len(box[0].xpath(".//img")),
            "source": "html",
        }
    ]


def _is_waf(response: httpx.Response) -> bool:
    return response.status_code in (403, 429) or bool(BLOCKED.search(str(response.url)))


def _is_login_wall(response: httpx.Response) -> bool:
    url = str(response.url)
    return "sso.tgb.cn" in url and "/web/login" in url


def fetch_one(
    code: str,
    board: str,
    client: httpx.Client,
    limiter: Limiter,
    stats: dict | None = None,
) -> list:
    limiter.wait()
    reason = "unknown"
    for attempt in range(3):
        try:
            r = client.get(f"{BASE}/a/{code}", timeout=25)
        except httpx.HTTPError as e:
            # 只重试网络错
            reason = f"{type(e).__name__}: {e}"
            if attempt < 2:
                if stats is not None:
                    stats["retry"] += 1
                time.sleep(1.5 * (attempt + 1))
            continue
        if _is_waf(r):
            # WAF/封禁：不重试，整轮熔断
            raise WafBlocked(f"{code} 被拦下 {str(r.url).rsplit('/', 1)[-1]}（http {r.status_code}）")
        if _is_login_wall(r):
            # 登录墙：不重试，也不记 dead
            raise LoginRequired(f"{code} 被重定向到登录页 {str(r.url)}")
        if r.status_code == 200:
            # 200 但没有楼层 = 已删/无权限，不是失败，直接当空帖
            if "comment-data" in r.text:
                return parse_post(code, board, r.text)[1]
            return parse_article(code, board, r.text)
        reason = f"http {r.status_code}"
        if 400 <= r.status_code < 500:
            break  # 4xx 不重试
        # 只重试 5xx
        if attempt < 2:
            if stats is not None:
                stats["retry"] += 1
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(reason)


def flush(rows: list, outdir: Path) -> list:
    """按帖子月份分区落盘：outdir/<YYYY-MM>/part-*.parquet。

    按月不按日：一个列表页常横跨几十个日期，按日会产生大量小文件。
    要按天切片用 created_at 过滤即可。
    """
    groups = {}
    for r in rows:
        groups.setdefault((r["created_at"] or "")[:7] or "unknown", []).append(r)
    paths = []
    for d, rs in groups.items():
        sub = outdir / d
        sub.mkdir(parents=True, exist_ok=True)
        p = (
            sub
            / f"part-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{threading.get_ident()}.parquet"
        )
        pq.write_table(pa.Table.from_pylist(rs, schema=SCHEMA), p, compression="snappy")
        paths.append(p)
    return paths


def dedup_rows(rows):
    """MinHash 近重复去重，每个重复簇只留第一条。"""
    idx = [i for i, r in enumerate(rows) if r["text"]]
    if not idx:
        return rows
    dd = RMinHashDeduplicator(threshold=0.8, num_perm=128, use_lsh=True)
    keep = dd.add_pairs((str(i), rows[i]["text"].split()) for i in idx)
    drop = {i for i, k in zip(idx, keep) if not k}
    return [r for i, r in enumerate(rows) if i not in drop]


def doc_rows(md: str, url: str, board: str) -> list:
    """pagesift 的 md 输出 -> 同一套 schema；文档没有楼层，按段切。"""
    rows, cur = [], None
    for line in md.splitlines():
        s = line.strip()
        if s.startswith("## "):
            if cur and cur["text"]:
                rows.append(cur)
            cur = {"author": s[3:].strip(), "created_at": "", "text": [], "floor": 0}
        elif cur is not None and s and not s.startswith("--"):
            if DATE.match(s):
                cur["created_at"] = s
            else:
                cur["text"].append(s)
    if cur and cur["text"]:
        rows.append(cur)
    if not rows:
        body = re.sub(r"\s+", " ", md).strip()
        if body:
            rows = [{"author": "", "created_at": "", "text": [body], "floor": 1}]
    out = []
    for i, r in enumerate(rows):
        r["floor"] = i + 1
        r["text"] = re.sub(r"\s+", " ", " ".join(r.pop("text"))).strip()
        out.append(
            {
                "code": url.rsplit("/", 1)[-1],
                "url": url,
                "board": board,
                "title": r["author"],
                "floor": r["floor"],
                "uid": "",
                "author": r["author"],
                "created_at": r["created_at"],
                "text": r["text"],
                "n_img": 0,
                "source": "doc",
            }
        )
    return out


def run_doc(url: str, board: str, root: Path) -> None:
    import subprocess

    p = subprocess.run(
        ["pagesift", "scrape", url, "--format", "md"], capture_output=True, timeout=300
    )
    if p.returncode != 0:
        raise SystemExit(f"pagesift 失败: {p.stderr.decode('utf-8', 'replace')[:300]}")
    rows = dedup_rows(doc_rows(p.stdout.decode("utf-8", "replace"), url, board))
    outdir = root / "data" / "parquet" / f"board={board}"
    for p in flush(rows, outdir):
        print(f"  {p.parent.name}/{p.name}  {len(rows)} 段（source=doc）")


def run_board(board, pages, client, limiter, db, root, workers, page_from=1, cooldown_hours=6.0, stats=None):
    if stats is None:
        stats = {"list": 0, "article": 0, "retry": 0}
    until = cooldown_until(db)
    if until > time.time():
        ts = time.strftime("%m-%d %H:%M", time.localtime(until))
        print(f"[{board}] 冷却中，跳过（至 {ts}） list=0 article=0 retry=0")
        return stats
    outdir = root / "data" / "parquet" / f"board={board}"
    seen = {c for (c,) in db.execute("SELECT code FROM seen")}
    dead = {c for (c,) in db.execute("SELECT code FROM dead")}
    todo = []
    try:
        for page in range(page_from, page_from + pages):
            for code in list_codes(board, page, client, limiter, stats=stats):
                if code not in seen and code not in dead and code not in todo:
                    todo.append(code)
    except WafBlocked as e:
        set_cooldown(db, cooldown_hours)
        print(f"[{board}] 列表页被 WAF 拦下（{e}），整轮停止；冷却 {cooldown_hours}h")
        print(f"[{board}] 记账 list={stats['list']} article={stats['article']} retry={stats['retry']}")
        return stats
    except LoginRequired as e:
        print(f"[{board}] {e}，匿名可读的页到此为止，停止")
        print(f"[{board}] 记账 list={stats['list']} article={stats['article']} retry={stats['retry']}")
        return stats
    stats["list"] = len(todo)
    print(f"[{board}] 待抓 {len(todo)} 帖（已抓 {len(seen)}，死信 {len(dead)}）")

    buf, done, failed = [], 0, 0
    halt = threading.Event()

    def guarded(code):
        if halt.is_set():
            raise WafBlocked(f"{code} 整轮已熔断，未再抓")
        try:
            return fetch_one(code, board, client, limiter, stats)
        except (WafBlocked, LoginRequired):
            halt.set()
            raise

    try:
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(guarded, c) for c in todo]
            for f in futs:
                try:
                    rows = f.result()
                except (WafBlocked, LoginRequired):
                    for g in futs:
                        g.cancel()
                    raise
                done += 1
                if rows:
                    stats["article"] += 1
                    buf.extend(rows)
                    db.executemany(
                        "INSERT OR IGNORE INTO seen(code, floor, board) VALUES (?, ?, ?)",
                        [(r["code"], r["floor"], board) for r in rows],
                    )
                else:
                    failed += 1
                    db.execute(
                        "INSERT OR IGNORE INTO dead VALUES (?, ?, ?)",
                        (todo[done - 1], "empty", time.time()),
                    )
                db.commit()
    except WafBlocked as e:
        set_cooldown(db, cooldown_hours)
        print(f"[{board}] 被 WAF 拦下（{e}），已抓 {done} 帖后停止；冷却 {cooldown_hours}h")
        print(f"[{board}] 记账 list={stats['list']} article={stats['article']} retry={stats['retry']}")
        return stats
    except LoginRequired as e:
        print(f"[{board}] {e}，停止；登录墙不记死信")
        print(f"[{board}] 记账 list={stats['list']} article={stats['article']} retry={stats['retry']}")
        return stats
    db.commit()
    if buf:
        n0 = len(buf)
        buf = dedup_rows(buf)
        for p in flush(buf, outdir):
            print(f"  {p.parent.name}/{p.name}  {len(buf)} 行（去重前 {n0}）")
    print(f"[{board}] 完成 {done} 帖，空 {failed} 帖（list={stats['list']} article={stats['article']} retry={stats['retry']}）")
    return stats


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--board", default="bbs", choices=BOARDS + ["all"])
    ap.add_argument("--pages", type=int, default=1)
    ap.add_argument("--page-from", type=int, default=1)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--interval", type=float, default=1.5)
    ap.add_argument("--cooldown-hours", type=float, default=6.0, help="熔断后冷却小时数")
    ap.add_argument("--daily", action="store_true", help="四个板块各抓最新一页")
    ap.add_argument("--doc", help="用 pagesift 抓一个文档/PDF，落 source=doc")
    ap.add_argument("--root", default=str(Path(__file__).parent))
    a = ap.parse_args()

    root = Path(a.root)
    if a.doc:
        run_doc(a.doc, "doc", root)
        return
    cookies = load_cookies(root / "cookies.json")
    db = open_state(root / "data" / "state.db")
    limiter = Limiter(a.interval)
    client = httpx.Client(
        cookies={},
        event_hooks=cookie_event_hooks(cookies),
        headers={"User-Agent": UA},
        follow_redirects=True,
    )
    boards = BOARDS if (a.daily or a.board == "all") else [a.board]
    for b in boards:
        run_board(b, a.pages, client, limiter, db, root, a.workers, a.page_from, a.cooldown_hours)


if __name__ == "__main__":
    main()
