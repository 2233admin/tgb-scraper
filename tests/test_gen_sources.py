import pytest

from newsroom.gen_sources import labels, render, route


@pytest.mark.parametrize(
    ("kind", "config", "expected"),
    [
        ("json_list", {"via": "opencli", "itemSelector": ".row"}, "HTTP JSON"),
        ("web_list", {"via": "opencli"}, "HTTP JSON"),
        ("web_list", {"via": "opencli", "itemSelector": ".row"}, "OpenCLI 网页"),
        ("cdp_json", {"via": "opencli"}, "浏览器 CDP"),
        ("x_search", {}, "跳过"),
    ],
)
def test_route_uses_dispatch_precedence(kind, config, expected):
    assert route({"kind": kind, "config": config}) == expected


def test_market_labels_reject_multiple_markets_for_one_entry():
    groups = {"china": {"news": ["feed"]}, "global": {"news": ["feed"]}}
    with pytest.raises(ValueError, match="duplicate classification"):
        labels(groups, {"news": {"feed": {}}})


def test_cross_market_feed_is_not_grouped_by_id_prefix():
    global_section = render().split("## 全球与跨市场\n", 1)[1].split("\n## ", 1)[0]
    assert "`cn-tencent-724`" in global_section


def test_unscoped_feed_is_distinct_from_a_feed_with_unverified_coverage():
    catalog = render()
    unscoped = catalog.split("## 无固定市场\n", 1)[1].split("\n## ", 1)[0]
    unknown = catalog.split("## 待核对\n", 1)[1]

    assert "`x-following`" in unscoped
    assert "`x-following`" not in unknown
    assert "`cn-mceindex-related`" in unknown
    assert "`cn-mceindex-related`" not in unscoped


def test_source_region_is_independent_of_market_coverage():
    catalog = render()
    global_section = catalog.split("## 全球与跨市场\n", 1)[1].split("\n## ", 1)[0]
    rows = {line.split(" | ")[0]: line.split(" | ") for line in global_section.splitlines() if line.startswith("| `")}

    assert "中国大陆" in rows["| `eastmoney-us-kline`"]
    assert "英国" in rows["| `x-reuters`"]
    assert "待核对" in rows["| `x-akitabtc`"]
