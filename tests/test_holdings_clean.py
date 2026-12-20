import finance.holdings_clean as clean


def test_national_team_patterns_do_not_catch_fund_plans():
    assert clean.is_national_team("中央汇金投资有限责任公司")
    assert clean.is_national_team("中国证券金融股份有限公司")
    assert not clean.is_national_team("嘉实基金-农业银行-嘉实中证金融资产管理计划")
    assert not clean.is_national_team("工银瑞信基金-农业银行-工银瑞信中证金融资产管理计划")


def test_classify_splits_funds_insurers_and_people():
    assert clean.classify("中央汇金投资有限责任公司") == "国家队"
    assert clean.classify("中国人寿保险股份有限公司-传统-普通保险产品") == "保险"
    assert clean.classify("全国社保基金一一四组合") == "社保"
    assert clean.classify("香港中央结算有限公司") == "外资"
    assert clean.classify("中国工商银行股份有限公司") == "产业资本"
    assert clean.classify("付小铜") == "自然人"


def test_normalize_name_removes_spacing():
    assert clean.normalize_name("中央汇金 投资 有限责任公司") == "中央汇金投资有限责任公司"


def test_canonical_name_merges_the_same_owner():
    assert clean.canonical_name("香港中央结算有限公司") == "香港中央结算"
    assert clean.canonical_name("香港中央结算(代理人)有限公司") == "香港中央结算"
    assert clean.canonical_name("港股股东A") == "港股通投资者合计"
    assert clean.canonical_name("中央汇金投资有限责任公司") == "中央汇金投资"
    assert clean.canonical_name("中央汇金资产管理有限责任公司") == "中央汇金资产管理"
    assert clean.canonical_name("中国证券金融股份有限公司") == "中国证券金融"
    assert clean.canonical_name("中国人寿保险股份有限公司-传统-普通保险产品") == "中国人寿保险股份有限公司"


def test_aggregate_counts_distinct_owners():
    rows = [
        {"symbol": "601398", "holder": "香港中央结算有限公司", "entity": "香港中央结算",
         "report_date": "2026-09-30", "hold_num": 10, "ratio": 0.1, "change": "",
         "national_team": False, "publish_date": "2026-11-14", "category": "外资"},
        {"symbol": "601398", "holder": "香港中央结算(代理人)有限公司", "entity": "香港中央结算",
         "report_date": "2026-09-30", "hold_num": 5, "ratio": 0.05, "change": "",
         "national_team": False, "publish_date": "2026-11-14", "category": "外资"},
    ]
    summary = clean.aggregate(rows)
    assert summary[0]["holders"] == 2
    assert summary[0]["entities"] == 1


def test_publication_date_is_never_before_the_report_period():
    quarterly = clean.publication_date("2026-09-30")
    assert quarterly > "2026-09-30"
    assert clean.publication_date("2026-09-30") == "2026-11-14"
    assert clean.publication_date("2025-12-31") == "2026-04-30"


def test_aggregate_sums_the_team_and_flags_a_stale_period():
    rows = [
        {"symbol": "601398", "holder": "中央汇金投资有限责任公司", "report_date": "2026-09-30",
         "hold_num": 100, "ratio": 1.0, "change": "", "national_team": True,
         "publish_date": "2026-11-14", "category": "国家队"},
        {"symbol": "601398", "holder": "付小铜", "report_date": "2026-09-30", "hold_num": 5,
         "ratio": 0.1, "change": "", "national_team": False, "publish_date": "2026-11-14",
         "category": "自然人"},
        {"symbol": "600837", "holder": "中国证券金融股份有限公司", "report_date": "2024-09-30",
         "hold_num": 7, "ratio": 0.2, "change": "", "national_team": True,
         "publish_date": "2024-11-14", "category": "国家队"},
    ]
    summary = clean.aggregate(rows)
    by_symbol = {row["symbol"]: row for row in summary}
    assert by_symbol["601398"]["team_holders"] == 1
    assert by_symbol["601398"]["team_hold_num"] == 100
    assert by_symbol["601398"]["other_hold_num"] == 5
    assert by_symbol["601398"]["stale"] is False
    assert by_symbol["600837"]["stale"] is True
