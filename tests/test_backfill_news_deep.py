import backfill_news_deep as deep


def test_csrc_row_keeps_full_body_and_normalises_the_url():
    item = {
        "channelCodeName": "c100028",
        "url": "//www.csrc.gov.cn/csrc/c100028/c1002405/content.shtml",
        "title": "中国证监会发布办法",
        "content": "正文内容足够长，用于判断正文是否被保留下来。",
        "publishedTimeStr": "2012-10-14 15:25:00",
        "manuscriptId": "1002405",
    }
    row = deep.csrc_row(item)
    assert row["board"] == "cn-csrc-news"
    assert row["url"] == "https://www.csrc.gov.cn/csrc/c100028/c1002405/content.shtml"
    assert row["created_at"] == "2012-10-14"
    assert row["text"].startswith("正文内容")
    assert row["code"] == "1002405"


def test_csrc_row_skips_other_channels_and_broken_dates():
    assert deep.csrc_row({"channelCodeName": "c100030", "url": "//x", "title": "t",
                           "publishedTimeStr": "2020-01-01"}) is None
    assert deep.csrc_row({"channelCodeName": "c100028", "url": "//x", "title": "t",
                           "publishedTimeStr": "not-a-date"}) is None
    assert deep.csrc_row({"channelCodeName": "c100028", "url": "", "title": "t",
                           "publishedTimeStr": "2020-01-01"}) is None


def test_eastmoney_row_keeps_timestamp_and_digest():
    item = {
        "newsid": "202611293942497484",
        "url_w": "http://finance.eastmoney.com/a/202611293942497484.html",
        "title": "创业板指涨超11%",
        "digest": "【创业板指涨超11%】11月29日，市场情绪明显回暖。",
        "showtime": "2026-11-29 09:31:02",
        "editor_name": "编辑",
    }
    row = deep.eastmoney_row(item)
    assert row["board"] == "cn-eastmoney-kuaixun"
    assert row["created_at"] == "2026-11-29 09:31:02"
    assert row["text"].startswith("【创业板指")
    assert row["author"] == "编辑"


def test_eastmoney_row_needs_title_and_time():
    assert deep.eastmoney_row({"title": "", "showtime": "2026-11-29 09:00:00"}) is None
    assert deep.eastmoney_row({"title": "t", "showtime": ""}) is None


def test_gov_row_keeps_date_summary_and_publisher():
    item = {
        "id": "18076713",
        "title": "关于进一步完善新能源汽车推广应用财政补贴政策的通知",
        "url": "https://www.gov.cn/zhengce/zhengceku/2020-12/31/content_5575906.htm",
        "pubtimeStr": "2020.12.31",
        "puborg": "财政部",
        "summary": "为支持新能源汽车产业高质量发展。",
    }
    row = deep.gov_row(item)
    assert row["board"] == "cn-gov-policy"
    assert row["created_at"] == "2020-12-31"
    assert row["uid"] == "财政部"
    assert row["text"].startswith("为支持新能源汽车")
    assert row["url"].endswith("content_5575906.htm")


def test_gov_row_skips_items_without_url_title_or_date():
    assert deep.gov_row({"title": "t", "pubtimeStr": "2020-01-01"}) is None
    assert deep.gov_row({"url": "u", "pubtimeStr": "2020-01-01"}) is None
    assert deep.gov_row({"url": "u", "title": "t", "pubtimeStr": "bad"}) is None


def test_summary_counts_months_and_bodies():
    rows = [
        {"url": "a", "created_at": "2026-01-05 10:00:00", "text": "长正文内容" * 10},
        {"url": "b", "created_at": "2026-01-05 11:00:00", "text": "短"},
        {"url": "c", "created_at": "2026-02-06 11:00:00", "text": "另一条正文" * 10},
    ]
    result = deep.summary(rows)
    assert result["rows"] == 3
    assert result["unique_urls"] == 3
    assert result["earliest"] == "2026-01-05"
    assert result["latest"] == "2026-02-06"
    assert result["months"] == {"2026-01": 2, "2026-02": 1}
    assert result["with_body"] == 2
