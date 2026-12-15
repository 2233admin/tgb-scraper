import json
import unittest
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

from nmd_runtime.undated_market import HOSTS, MODES, query


INDUSTRY, STRATEGY = "eastmoney-industry", "eastmoney-strategy"
TRADE, GLD = "eastmoney-longhu", "yahoo-gld"


def report(source, n=1, day="2024-03-01", title="市场 AI"):
    row = dict(publishDate=day + " 00:00:00.000", title=title, orgSName="证券公司")
    if source == INDUSTRY:
        return dict(row, infoCode="AP" + str(n), reportType=3)
    return dict(row, id=n, encodeUrl=f"a+b/{n}=")


def report_page(rows, hits=None):
    hits = len(rows) if hits is None else hits
    return dict(data=rows, hits=hits, pageNo=1, size=20, TotalPage=(hits + 19) // 20)


def trade(n, day="2024-02-26"):
    return dict(
        SECURITY_CODE="301337",
        SECURITY_NAME_ABBR="亚华电子",
        EXPLANATION=f"上榜原因{n}",
        TRADE_DATE=day + " 00:00:00",
        TRADE_ID=n,
        BILLBOARD_NET_AMT=-100,
    )


def trade_page(rows, count=None):
    count = len(rows) if count is None else count
    return dict(
        success=True,
        code=0,
        result=dict(count=count, pages=(count + 19) // 20, data=rows),
    )


def chart(n=1):
    start = datetime(2024, 1, 2, 14, 30, tzinfo=timezone.utc)
    stamps = [int((start + timedelta(days=i)).timestamp()) for i in range(n)]
    quote = {
        k: [v] * n for k, v in dict(open=2, high=4, low=1, close=3, volume=15).items()
    }
    meta = dict(
        symbol="GLD",
        dataGranularity="1d",
        range="1mo",
        exchangeTimezoneName="America/New_York",
    )
    return dict(
        chart=dict(
            error=None,
            result=[dict(meta=meta, timestamp=stamps, indicators=dict(quote=[quote]))],
        )
    )


class UndatedMarket(unittest.TestCase):
    def lookup(self, source, term, doc):
        calls = []

        def get(url):
            calls.append(url)
            self.assertEqual(
                len(calls), 1, "lookup must not fetch another page or detail"
            )
            self.assertEqual(urlsplit(url).scheme, "https")
            self.assertIn(urlsplit(url).netloc, HOSTS)
            return json.dumps(doc).encode()

        result = query(source, term, get)
        self.assertEqual(calls, [result["url"]])
        self.assertIsInstance(result["rows"], list)
        self.assertRegex(result["scope"], "[一-龥]")
        dates = [r["date"] for r in result["rows"]]
        self.assertEqual(dates, sorted(dates, reverse=True))
        for row in result["rows"]:
            self.assertEqual(date.fromisoformat(row["date"]).isoformat(), row["date"])
            self.assertIn(urlsplit(row["url"]).hostname, HOSTS | {"data.eastmoney.com"})
        return result

    def test_public_contract_and_failures(self):
        self.assertEqual(set(MODES), {INDUSTRY, STRATEGY, TRADE, GLD})
        self.assertIsInstance(HOSTS, frozenset)
        self.assertEqual(
            HOSTS,
            {
                "reportapi.eastmoney.com",
                "datacenter-web.eastmoney.com",
                "query1.finance.yahoo.com",
            },
        )
        for source in MODES:
            self.assertRegex(MODES[source], "[一-龥]")
            for raw in [b"<html>denied</html>", b"null", b"[]", b"{}", "{}"]:
                with (
                    self.subTest(source=source, raw=raw),
                    self.assertRaises(ValueError),
                ):
                    query(source, "", lambda url: raw)
        for source, term in [
            ("other", ""),
            (TRADE, "12"),
            (TRADE, "３０１３３７"),
            (TRADE, 'a")'),
            (GLD, "SLV"),
            (INDUSTRY, None),
            (STRATEGY, "a" * 1000),
        ]:
            with self.subTest(source=source, term=term), self.assertRaises(ValueError):
                query(source, term, self.fail)

        def blocked(url):
            raise OSError("blocked")

        with self.assertRaisesRegex(OSError, "blocked"):
            query(GLD, "", blocked)

    def test_reports_search_only_first_page_titles(self):
        for source, endpoint, qtype in [(INDUSTRY, "list", "1"), (STRATEGY, "jg", "2")]:
            rows = [
                report(source, 1),
                report(source, 2, "2024-03-02"),
                report(source, 3, title="其他"),
            ]
            rows.extend(report(source, i, title="其他") for i in range(4, 21))
            payload = report_page(rows, 901)
            result = self.lookup(source, "ai", payload)
            url = urlsplit(result["url"])
            self.assertEqual(url.path, "/report/" + endpoint)
            self.assertEqual(
                parse_qs(url.query, keep_blank_values=True),
                dict(
                    qType=[qtype],
                    pageNo=["1"],
                    pageSize=["20"],
                    beginTime=[""],
                    endTime=[""],
                ),
            )
            self.assertEqual(
                [r["date"] for r in result["rows"]], ["2024-03-02", "2024-03-01"]
            )
            self.assertEqual(result["rows"][0]["title"], "市场 AI")
            self.assertIn("zw_" + source.split("-")[1], result["rows"][0]["url"])
            self.assertIn("标题", result["scope"])
            self.assertIn("20", result["scope"])
            self.assertIn("901", result["scope"])
            self.assertEqual(self.lookup(source, "证券公司", payload)["rows"], [])
            self.assertEqual(len(self.lookup(source, "", payload)["rows"]), 20)

    def test_reports_reject_malformed_even_if_title_does_not_match(self):
        for source in (INDUSTRY, STRATEGY):
            row = report(source)
            page = report_page([row])
            for bad in [
                dict(page, pageNo=True),
                dict(page, TotalPage=2),
                dict(page, hits="1"),
                dict(page, data={}),
                dict(page, data=[]),
                report_page([row] * 21),
                report_page([row, row]),
                report_page([42]),
                report_page([dict(row, title=2)]),
                report_page([dict(row, publishDate="2024-02-30")]),
                report_page([dict(row, publishDate="2024-03-01 not a timestamp")]),
                report_page(
                    [dict(row, infoCode="http://evil.test", encodeUrl="../bad")]
                ),
            ]:
                with (
                    self.subTest(source=source, bad=bad),
                    self.assertRaises(ValueError),
                ):
                    self.lookup(source, "absent", bad)

    def test_trade_filters_and_distinct_reasons(self):
        rows = [trade(i) for i in range(1, 20)] + [trade(20, "2024-08-26")]
        for term, field in [
            ("301337", "SECURITY_CODE"),
            ("亚华电子", "SECURITY_NAME_ABBR"),
            ("", None),
        ]:
            result = self.lookup(TRADE, term, trade_page(rows, 37))
            q = parse_qs(urlsplit(result["url"]).query)
            self.assertEqual(
                q.get("filter"), [f'({field}="{term}")'] if field else None
            )
            self.assertEqual(q["sortColumns"], ["TRADE_DATE,TRADE_ID"])
            self.assertEqual(q["sortTypes"], ["-1,-1"])
            self.assertEqual(q["pageNumber"], ["1"])
            self.assertEqual(q["pageSize"], ["20"])
            self.assertIn("37", result["scope"])
            self.assertEqual(result["rows"][0]["date"], "2024-08-26")
            self.assertEqual(
                {r["reason"] for r in result["rows"]}, {v["EXPLANATION"] for v in rows}
            )
            self.assertTrue(
                all(
                    r["name"] == "亚华电子"
                    and r["security_code"] == "301337"
                    and r["billboard_net_amt"] == -100
                    for r in result["rows"]
                )
            )

    def test_trade_no_match_not_an_upstream_failure(self):
        none = dict(success=False, code=9201, result=None, message="返回数据为空")
        self.assertEqual(self.lookup(TRADE, "000000", none)["rows"], [])
        row = trade(1)
        for term, bad in [
            ("其他", trade_page([row])),
            ("301338", trade_page([row])),
            ("", dict(none, code=9501)),
            ("", dict(none, result={})),
            ("", trade_page([row], 37)),
            ("", trade_page([row] * 21)),
            ("", trade_page([row, row])),
            ("", dict(trade_page([row]), success=1)),
            ("", trade_page([dict(row, TRADE_DATE="2024-01-01junk")])),
            ("", trade_page([dict(row, SECURITY_CODE=301337)])),
            ("", trade_page([dict(row, EXPLANATION=" ")])),
            ("", trade_page([dict(row, TRADE_ID=True)])),
        ]:
            with self.subTest(term=term, bad=bad), self.assertRaises(ValueError):
                self.lookup(TRADE, term, bad)

    def test_one_month_chart_preserves_whole_window(self):
        doc = chart(23)
        for term in ["", "GLD"]:
            result = self.lookup(GLD, term, doc)
            self.assertEqual(
                parse_qs(urlsplit(result["url"]).query),
                dict(range=["1mo"], interval=["1d"]),
            )
            rows = result["rows"]
            self.assertEqual(len(rows), 23)
            self.assertEqual(
                (rows[0]["date"], rows[-1]["date"]), ("2024-01-24", "2024-01-02")
            )
            self.assertEqual(
                rows[0],
                dict(
                    date="2024-01-24",
                    url=result["url"],
                    symbol="GLD",
                    open=2,
                    high=4,
                    low=1,
                    close=3,
                    volume=15,
                ),
            )

    def test_bad_chart_is_not_partial_or_empty_success(self):
        for node, changes in [
            ("chart", {"error": "denied"}),
            ("chart", {"result": []}),
            ("meta", {"symbol": "SLV"}),
            ("meta", {"dataGranularity": "1h"}),
            ("meta", {"exchangeTimezoneName": "UTC"}),
            ("meta", {"range": "1y"}),
            ("quote", {"volume": [True, 2]}),
            ("quote", {"high": [1, 4]}),
            ("quote", {"close": [3]}),
            ("quote", {"close": [None, 3]}),
            ("quote", {"close": [float("inf"), 3]}),
            ("bar", {"timestamp": [1, 1]}),
            ("bar", {"timestamp": [1704205800, 1704205800]}),
            ("bar", {"timestamp": [1704205800, 1712000000]}),
            ("bar", {"timestamp": [2**80, 2**81]}),
        ]:
            doc = chart(2)
            bar = doc["chart"]["result"][0]
            {
                "chart": doc["chart"],
                "bar": bar,
                "quote": bar["indicators"]["quote"][0],
                "meta": bar["meta"],
            }[node].update(changes)
            with (
                self.subTest(node=node, changes=changes),
                self.assertRaises(ValueError),
            ):
                self.lookup(GLD, "", doc)
        for n in [0, 33]:
            with self.assertRaises(ValueError):
                self.lookup(GLD, "", chart(n))
