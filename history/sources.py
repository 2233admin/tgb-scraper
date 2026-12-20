"""Date-addressable sources admitted to the local reference job. No model client."""

from contextlib import closing, contextmanager
from operator_config.keys import resolve
from pathlib import Path
import sqlite3
import time

import httpx
from protego import Protego

from nmd_runtime.acquisition_cache import replay
from cnnews.cctv_news import segments
from newsroom.host_policy import HostPolicy
from newsroom.relay_news import BASE, DB

REPLAY = BASE + "/tushare/pro/news_cctv"
REPLAY_GET = {REPLAY, BASE + "/tushare/pro/news"}
UA = "CNCorpusHistory/1.0"
TRAIN_HOST = "www.openeuler.org"
TRAIN_UA = "CNCorpusHistory/1.0 (AI training corpus crawler)"
import re
from history.cnstock_paper import HOST as CNSTOCK

WEB = {
    CNSTOCK,
    "www.safe.gov.cn",
    "www.federalregister.gov",
    "www.federalreserve.gov",
    "www.chinanews.com",
    "sousuo.www.gov.cn",
    "www.gov.cn",
    "unpkg.com",
    "www.cninfo.com.cn",
    "static.cninfo.com.cn",
    "www.chiefgroup.com.hk",
    "research.cyberquote.com.hk",
    "reportapi.eastmoney.com",
    "raw.githubusercontent.com",
    "globalvoices.org",
    "zht.globalvoices.org",
    "np-weblist.eastmoney.com",
    "www.voachinese.com",
    "zh.wikipedia.org",
    TRAIN_HOST,
}


def _rules(client, host):
    url = httpx.URL(f"https://{host}/robots.txt")
    for _ in range(6):
        response = client.get(
            url,
            headers={"User-Agent": TRAIN_UA if host == TRAIN_HOST else UA},
            follow_redirects=False,
        )
        if response.status_code in (404, 410) and host != TRAIN_HOST:
            return Protego.parse("")
        if response.is_redirect:
            url = url.join(response.headers["location"])
            if (
                url.scheme != "https"
                or url.host not in WEB
                or url.userinfo
                or url.port not in (None, 443)
            ):
                raise PermissionError(f"unapproved robots redirect: {host}")
            continue
        response.raise_for_status()
        if (
            "<html" in response.text[:1024].lower()
            or "<!doctype html" in response.text[:1024].lower()
        ):
            raise ValueError(f"unrecognized robots response: {host}")
        if host == TRAIN_HOST:
            import re

            signals = re.findall(r"(?im)^Content-Signal:\s*([^\r\n]+)", response.text)
            if (
                len(signals) != 1
                or "ai-train=yes" not in signals[0].lower().replace(" ", "").split(",")
                or "ai-train=no" in response.text.lower()
            ):
                raise PermissionError(
                    "training permission not established by publisher"
                )
        return Protego.parse(response.text)
    raise ValueError(f"robots redirects not resolved: {host}")


def checked_request(robots_client):
    cache = {}
    last = {}

    def check(request):
        u = request.url
        if u.scheme != "https" or u.userinfo or u.port not in (None, 443):
            raise PermissionError("unapproved URL")
        if str(u).split("?")[0] in REPLAY_GET and request.method == "GET":
            return
        if u.host == httpx.URL(BASE).host:
            raise PermissionError("unapproved Replay product or method")
        if u.host in ("dataverse.harvard.edu", "dvn-cloud-iqss.s3.amazonaws.com"):
            from history.bilipicks import url_is_data_access

            if any(
                h in request.headers
                for h in ("x-api-key", "authorization", "proxy-authorization", "cookie")
            ) or not url_is_data_access(request):
                raise PermissionError("unapproved dataset file or credentials")
            return
        if "x-api-key" in request.headers or u.host not in WEB:
            raise PermissionError("unapproved history destination")
        if u.host == "www.safe.gov.cn":
            from history.safe_qa import allowed

            if (
                request.method != "GET"
                or not allowed(u)
                or any(
                    h in request.headers
                    for h in ("authorization", "proxy-authorization")
                )
            ):
                raise PermissionError("unapproved SAFE archive request")
            request.headers.pop("Cookie", None)
        if u.host == CNSTOCK:
            if (
                request.method != "GET"
                or not re.fullmatch(
                    r"https://paper\.cnstock\.com/html/2018-\d{2}/\d{2}/node_3\.htm",
                    str(u),
                )
                or any(
                    h in request.headers
                    for h in ("authorization", "proxy-authorization")
                )
            ):
                raise PermissionError("unapproved market archive request")
            request.headers.pop("Cookie", None)
        if u.host == "www.federalreserve.gov":
            from history.fomc_2018 import allowed_url

            if (
                request.method != "GET"
                or not allowed_url(u)
                or any(
                    h in request.headers
                    for h in ("authorization", "proxy-authorization")
                )
            ):
                raise PermissionError("unapproved FOMC archive request")
            request.headers.pop("Cookie", None)
        if u.host == "www.federalregister.gov":
            from history.etf_orders import URLS

            if (
                request.method != "GET"
                or str(u) not in URLS.values()
                or any(
                    h in request.headers
                    for h in ("authorization", "proxy-authorization")
                )
            ):
                raise PermissionError("unapproved Federal Register API request")
            request.headers.pop("Cookie", None)
        if u.host == "zh.wikipedia.org":
            from history.qiuwen import ALLOWED_URLS

            if (
                request.method != "GET"
                or str(u) not in ALLOWED_URLS
                or any(
                    h in request.headers
                    for h in ("authorization", "proxy-authorization")
                )
            ):
                raise PermissionError("unapproved periodical request")
            request.headers.pop("Cookie", None)
            request.headers["User-Agent"] = TRAIN_UA
        ua = TRAIN_UA if u.host in (TRAIN_HOST, "zh.wikipedia.org") else UA
        if u.host == TRAIN_HOST:
            if request.method != "GET" or "authorization" in request.headers:
                raise PermissionError("training requests must be public GETs")
            request.headers.pop(
                "Cookie", None
            )  # Do not replay site-set cookies on subsequent public GETs.
            request.headers["User-Agent"] = ua
        if u.host not in cache or cache[u.host][0] <= time.monotonic():
            cache[u.host] = (time.monotonic() + 86400, _rules(robots_client, u.host))
        rules = cache[u.host][1]
        if not rules.can_fetch(str(u), ua):
            raise PermissionError(f"robots disallow: {u.host}{u.path}")
        pause = rules.crawl_delay(ua) or 0
        if pause:
            time.sleep(max(0, last.get(u.host, 0) + pause - time.monotonic()))
        last[u.host] = time.monotonic()

    return check


@contextmanager
def client_for_job():
    gate = HostPolicy()
    opts = dict(headers={"User-Agent": UA}, timeout=20, follow_redirects=False)
    with httpx.Client(**opts, event_hooks=gate.hooks()) as robots:
        with httpx.Client(
            **opts,
            event_hooks={
                "request": [checked_request(robots), gate.before],
                "response": [gate.after],
            },
        ) as client:
            yield client


def _replay_key():
    key = resolve("tushare-replay")
    if not key:
        raise PermissionError("missing TUSHARE_REPLAY_KEY")
    return key


def broadcast(client, day, *, prior=DB):
    batch = None
    if Path(prior).is_file():
        with closing(
            sqlite3.connect(Path(prior).resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            batch = db.execute(
                "SELECT id FROM batches WHERE source='news:replay-news_cctv' AND stage='parsed_rows' AND scope=? AND count>0 ORDER BY rowid DESC LIMIT 1",
                (str(day),),
            ).fetchone()
    if batch:
        rows = replay(prior, batch[0])["rows"]
        if not all(
            r.get("broadcast_date") == day.strftime("%Y%m%d")
            and r.get("material_role") == "broadcast_segment"
            and r.get("text")
            for r in rows
        ):
            raise ValueError("cached broadcast scope mismatch")
    else:
        key = _replay_key()
        response = client.get(
            REPLAY,
            params={"date": day.strftime("%Y%m%d"), "fields": "date,title,content"},
            headers={"X-API-Key": key},
            follow_redirects=False,
        )
        response.raise_for_status()
        p = response.json()
        if not isinstance(p, dict) or p.get("api_name") != "news_cctv":
            raise ValueError("wrong Replay product")
        rows = segments(p, day, key)
        if type(p.get("count")) is not int or len(rows) != p["count"]:
            raise ValueError("Replay count mismatch")
    return [
        dict(
            r,
            key=r["observation_key"],
            date=str(day),
            material="broadcast_segment",
            url=REPLAY + "?date=" + day.strftime("%Y%m%d"),
            url_role="dated_query",
            prior_batch=batch[0] if batch else None,
        )
        for r in rows
    ]


def domestic_reports(client, day):
    from history.openeuler import fetch

    return fetch(client, day)


def registry():
    import history.gov, history.press, history.bilibili, history.financial, history.charts
    import history.openbody, history.bilipicks, history.wire
    import history.eastmoney_wire, history.voa_original
    import history.cnstock_paper
    import history.fomc_2018
    import history.etf_orders
    from history.openeuler import DATES

    domestic_reports.reviewed_dates = DATES
    return {
        "broadcast": broadcast,
        "state-documents": history.gov.fetch,
        "mainland-press": history.press.news,
        "openeuler-domestic": domestic_reports,
        "bili-hot-search": history.charts.fetch,
        "policy-files": history.gov.fetch_policy,
        "globalvoices-china": history.openbody.fetch,
        "bili-weekly-picks": history.bilipicks.fetch,
        "bili-engagement-release": history.bilipicks.discussion,
        "sina-wire": history.wire.sina,
        "eastmoney-wire-102": history.eastmoney_wire.fetch,
        "cnstock-paper": history.cnstock_paper.fetch,
        "chinanews-stock": history.press.stock,
        "fomc-2018": history.fomc_2018.fetch,
        "us-etf-orders": history.etf_orders.fetch,
        "voa-original": history.voa_original.fetch,
        "entertainment": history.press.entertainment,
        "bilibili-schedule": history.bilibili.fetch,
        "company-disclosures": history.financial.disclose,
        "broker-research": history.financial.research,
    }
