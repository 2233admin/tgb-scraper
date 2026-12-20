import finance.national_team as team


def test_normalize_keeps_the_public_date_and_the_entity():
    row = {
        "SECURITY_CODE": "601398",
        "SECURITY_NAME_ABBR": "工商银行",
        "HOLDER_NAME": "中央汇金投资有限责任公司",
        "HOLD_NUM": 124004660940,
        "FREE_HOLDNUM_RATIO": 34.79,
        "HOLD_NUM_CHANGE": "不变",
        "END_DATE": "2026-09-30 00:00:00",
    }
    item = team.normalize(row)
    assert item["security_code"] == "601398"
    assert item["entity"] == "中央汇金投资"
    assert item["report_date"] == "2026-09-30"
    assert item["publish_date"] == "2026-11-14"
    assert item["hold_num"] == 124004660940
    assert item["ratio"] == 34.79


def test_build_drops_duplicate_rows_of_the_same_owner():
    rows = [
        {"SECURITY_CODE": "601398", "SECURITY_NAME_ABBR": "工商银行",
         "HOLDER_NAME": "香港中央结算有限公司", "HOLD_NUM": 10,
         "FREE_HOLDNUM_RATIO": 1.0, "HOLD_NUM_CHANGE": "不变",
         "END_DATE": "2026-09-30 00:00:00"},
        {"SECURITY_CODE": "601398", "SECURITY_NAME_ABBR": "工商银行",
         "HOLDER_NAME": "香港中央结算(代理人)有限公司", "HOLD_NUM": 5,
         "FREE_HOLDNUM_RATIO": 0.5, "HOLD_NUM_CHANGE": "不变",
         "END_DATE": "2026-09-30 00:00:00"},
    ]
    built = team.build(rows)
    assert len(built) == 1
    assert built[0]["entity"] == "香港中央结算"
