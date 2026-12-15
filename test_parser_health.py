"""Replay publisher bytes through the public, no-date dialogue in an empty workspace."""

import json
from urllib.parse import quote, quote_plus, urlsplit

import pytest

from nmd_runtime import history_download
from test_undated_dialog import ask
from test_undated_market import report, report_page
from test_undated_official import EMPTY, HIT, bucket, notice, policy, statement
from test_undated_paper import DOC, ITEM, edition, news


def _json(doc):
    return json.dumps(doc, ensure_ascii=False).encode()


def _examples(source, question, index, pages, fields, count, rows, *, malformed,
              no_match_pages=None, no_match_question=None):
    """Keep the public route fixed. Native searches return their own empty page;
    locally filtered collections can instead replay the same pages for another term.
    """
    def example(label, prompt, bodies, matched, expected, bad_url=None):
        return pytest.param(source, prompt, index, bodies, fields, matched, expected,
                            bad_url, id=f"{source}-{label}")

    yield example("matches", question, pages, count, rows)
    yield example("no-match", no_match_question or question,
                  pages if no_match_pages is None else no_match_pages, 0, [])
    url, bad_body = malformed
    yield example("malformed", question, {**pages, url: bad_body}, None, None, url)


def _reports():
    industry = "eastmoney-industry"
    url = "https://reportapi.eastmoney.com/report/list?qType=1&pageNo=1&pageSize=20&beginTime=&endTime="
    rows = [report(industry, 11, "2024-03-01", "芯片设备月报"),
            report(industry, 12, "2024-03-04", "芯片材料跟踪"),
            report(industry, 13, "2024-03-05", "汽车周报")]
    fields = ("source_id", "date", "title", "url")
    yield from _examples(
        industry, "查源站 行业研报：芯片？", url, {url: _json(report_page(rows))}, fields, 2,
        [("AP12", "2024-03-04", "芯片材料跟踪", "https://data.eastmoney.com/report/zw_industry.jshtml?infocode=AP12"),
         ("AP11", "2024-03-01", "芯片设备月报", "https://data.eastmoney.com/report/zw_industry.jshtml?infocode=AP11")],
        no_match_question="查源站 行业研报：医药？",
        malformed=(url, _json(report_page([*rows[:2], dict(rows[2], reportType=1)]))),
    )

    strategy = "eastmoney-strategy"
    url = "https://reportapi.eastmoney.com/report/jg?qType=2&pageNo=1&pageSize=20&beginTime=&endTime="
    rows = [report(strategy, 51, "2024-04-02", "春季资产配置策略"),
            report(strategy, 52, "2024-04-03", "行业轮动观察")]
    yield from _examples(
        strategy, "查源站 策略研报：资产配置？", url, {url: _json(report_page(rows))}, fields, 1,
        [("51", "2024-04-02", "春季资产配置策略", "https://data.eastmoney.com/report/zw_strategy.jshtml?encodeUrl=a+b/51=")],
        no_match_question="查源站 策略研报：债券久期？",
        malformed=(url, _json(report_page([rows[0], dict(rows[1], encodeUrl="")]))),
    )


def _policies():
    url = ("https://sousuo.www.gov.cn/search-gov/data?t=zhengcelibrary&q="
           + quote_plus("养老 & 服务") + "&n=10&p=1&searchfield=title")
    unrelated = dict(HIT, title="医疗服务试点", url="https://www.gov.cn/zhengce/zhengceku/2022-04/21/content_5686403.htm")
    doc = policy(gongwen=bucket("gongwen", HIT, unrelated), bumenfile=bucket("bumenfile", HIT))
    yield from _examples(
        "cn-gov-policy", "查源站 政策文件：养老 & 服务？", url, {url: _json(doc)},
        ("key", "date", "title", "url"), 1,
        [("5686402", "2022-04-21", "关于养老 & 服务的通知",
          "https://www.gov.cn/zhengce/zhengceku/2022-04/21/content_5686402.htm")],
        no_match_pages={url: _json(EMPTY)},
        malformed=(url, _json(dict(EMPTY, msg="服务不可用"))),
    )


def _decisions():
    fed = "https://www.federalreserve.gov/newsevents/pressreleases/monetary"
    pages = {}
    for stamp in ("20180131", "20180321", "20180502", "20180613", "20180801", "20180926", "20181108", "20181219"):
        url = fed + stamp + "a.htm"
        pages[url] = statement(url)
    yield from _examples(
        "history_fomc_2018", "查源站 美联储决议：加息？",
        "https://www.federalreserve.gov/monetarypolicy/fomchistorical2018.htm", pages,
        ("date", "decision", "target_low_pct", "target_high_pct", "url"), 1,
        [("2018-05-02", "raise", 2, 2.5, "https://www.federalreserve.gov/newsevents/pressreleases/monetary20180502a.htm")],
        no_match_question="查源站 美联储决议：降息？",
        malformed=(fed + "20180131a.htm", pages[fed + "20180321a.htm"]),
    )

    register = "https://www.federalregister.gov/api/v1/documents/"
    pages = {}
    for number in ("2018-00849", "2018-08153", "2018-17392", "2018-21901", "2018-26735"):
        url = register + number + ".json"
        pages[url] = _json(notice(url))
    yield from _examples(
        "history_etf_orders", "查源站 ETF批准令：NYSE Arca？",
        register + "2018-00849,2018-08153,2018-17392,2018-21901,2018-26735.json", pages,
        ("document_number", "date", "fund", "venue", "event_kind", "url"), 2,
        [("2018-21901", "2018-10-10", "Amplify BlackSwan Growth & Treasury Core ETF", "NYSE Arca", "listing_rule_approval",
          "https://www.federalregister.gov/documents/2018/10/10/2018-21901/verified-order"),
         ("2018-00849", "2018-01-19", "JPMorgan Long/Short ETF", "NYSE Arca", "listing_rule_approval",
          "https://www.federalregister.gov/documents/2018/01/19/2018-00849/verified-order")],
        no_match_question="查源站 ETF批准令：London Stock Exchange？",
        malformed=(register + "2018-00849.json", pages[register + "2018-08153.json"]),
    )


def _press_searches():
    fields = ("date", "title", "url")
    term = "供应链融资"
    url = "https://sou.chinanews.com.cn/search.do?q=" + quote(term)
    doc = dict(DOC, content_without_tag=term)
    yield from _examples(
        "cn-chinanews-index", "查源站 中新网：供应链融资？", url, {url: news([doc], term=term).encode()}, fields, 1,
        [("2024-02-29", "融资动态", "https://www.chinanews.com.cn/cj/2024/02-29/123.shtml")],
        no_match_pages={url: news([], term=term).encode()},
        malformed=(url, news([], total=1, term=term).encode()),
    )

    term = "基金募集"
    url = "https://psearch.cnstock.com/News_Search.aspx?q=" + quote(term)
    item = ITEM.replace("只在摘要匹配", "基金募集时间表")
    yield from _examples(
        "cnstock-paper", "查源站 上海证券报：基金募集？", url,
        {url: edition(item, "<b>[1]</b>", term).encode()}, fields, 1,
        [("2024-02-29", "发售公告", "https://paper.cnstock.com/html/2024-02/29/content_123.htm")],
        no_match_pages={url: edition(term=term).encode()},
        malformed=(url, edition(item.replace("content_123.htm", "content_999.htm"), "<b>[1]</b>", term).encode()),
    )


def _digest():
    index = "https://readhub.cn/daily"
    pages = {index: ('<title>Readhub 每日早报</title><a href="/daily/2024-02-27">往期</a>'
                     '<a href="/daily/2024-02-28">往期</a><a href="/daily/2024-03-01">往期</a>'
                     '<a href="/daily/2024-02-29">往期</a></html>').encode()}
    for stamp, topic, title in [("2024-03-01", "tech71", "机器人订单增长"),
                                ("2024-02-29", "tech72", "电池研发进展"),
                                ("2024-02-28", "tech73", "工业机器人交付")]:
        pages[f"{index}/{stamp}"] = (f"<title>Readhub 每日早报 {stamp}</title>"
                                    f'<h2><a href="/topic/{topic}">{title}</a></h2></html>').encode()
    yield from _examples(
        "readhub-digest", "查源站 Readhub：机器人？", index, pages, ("date", "title", "url"), 2,
        [("2024-03-01", "机器人订单增长", "https://readhub.cn/topic/tech71"),
         ("2024-02-28", "工业机器人交付", "https://readhub.cn/topic/tech73")],
        no_match_question="查源站 Readhub：量子通信？",
        malformed=(index + "/2024-02-28", pages[index + "/2024-02-29"]),
    )


@pytest.mark.parametrize(
    "source,question,index,pages,fields,matched,expected,bad_url",
    [*_reports(), *_policies(), *_decisions(), *_press_searches(), *_digest()],
)
def test_undated_parser_health(tmp_path, monkeypatch, source, question, index, pages,
                               fields, matched, expected, bad_url):
    requested = set()

    def get(url, hosts):
        assert url in pages, f"Unexpected request: {url}"
        assert url not in requested, f"Repeated request: {url}"
        assert urlsplit(url).hostname in hosts
        requested.add(url)
        return pages[url]

    monkeypatch.setattr(history_download, "_get", get)
    rc, result = ask(tmp_path, question)
    assert (result["domain"], result["kind"], result["source"]) == ("history", "online", source)
    assert not list(tmp_path.iterdir())
    if bad_url is not None:
        assert bad_url in requested
        assert rc != 0 and result["status"] == "error"
        assert "matched" not in result and "rows" not in result
        return

    assert rc == 0 and result["status"] == "ok", result["message"]
    assert requested == pages.keys()
    assert result["url"] == index
    assert type(result["matched"]) is int
    assert result["matched"] == matched
    assert isinstance(result["rows"], list)
    assert [tuple(row[field] for field in fields) for row in result["rows"]] == expected
