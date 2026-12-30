import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import nmd_runtime.prepare as prepare
from nmd_runtime.scrape import SCHEMA as SCRAPE_SCHEMA


def _write_parquet(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    defaults = {
        "code": "",
        "url": "",
        "board": "",
        "title": "关于公司重大投资项目的进展公告",
        "floor": 1,
        "uid": "",
        "author": "",
        "created_at": "2026-11-27",
        "text": "",
        "n_img": 0,
        "source": "json",
    }
    full_rows = [{**defaults, **r} for r in rows]
    pq.write_table(pa.Table.from_pylist(full_rows, schema=SCRAPE_SCHEMA), path)


@pytest.fixture
def isolated_prepare(tmp_path, monkeypatch):
    src = tmp_path / "data" / "parquet"
    cninfo = tmp_path / "data" / "staging" / "cninfo"
    dst = tmp_path / "data" / "prepared"
    state = tmp_path / "data" / "prep_state.db"
    src.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(prepare, "SRC", src)
    monkeypatch.setattr(prepare, "CNINFO", cninfo)
    monkeypatch.setattr(prepare, "DST", dst)
    monkeypatch.setattr(prepare, "STATE", state)

    def run(*args: str) -> list[dict]:
        monkeypatch.setattr(sys, "argv", ["prepare.py", *args])
        prepare.main()
        out = []
        if dst.exists():
            for f in sorted(dst.rglob("*.parquet")):
                out.extend(pq.ParquetFile(f).read().to_pylist())
        return out

    return src, cninfo, dst, run


def test_missing_cninfo_staging_dir_is_handled_gracefully(isolated_prepare):
    src, cninfo, _dst, run = isolated_prepare
    assert not cninfo.exists()
    _write_parquet(
        src / "board=news" / "2026-11" / "part-1.parquet",
        [{
            "code": "news-1",
            "url": "https://example.test/a1",
            "board": "cn-ndrc-news",
            "title": "国家发展改革委发布最新政策通知",
            "text": "国家发展改革委今天正式印发关于基础设施领域不动产投资信托基金的最新通知文件。",
            "source": "web",
        }],
    )
    rows = run()
    assert len(rows) == 1
    assert rows[0]["code"] == "news-1"


def test_cninfo_staging_pdf_preserves_url_issuer_asset_and_sha(isolated_prepare):
    _src, cninfo, _dst, run = isolated_prepare
    url = "http://static.cninfo.com.cn/finalpage/2026-11-27/1225694301.PDF"
    body = "董事会审议通过本年度产能扩张及资本支出计划，项目总投资规模预计达十亿元人民币。"
    _write_parquet(
        cninfo / "2026-11" / "part-1.parquet",
        [{
            "code": "1225694301",
            "url": url,
            "board": "cn-sse-announcements",
            "title": "关于年度资本支出计划的公告",
            "uid": "600519",
            "created_at": "2026-11-27",
            "text": body,
            "source": "pdf",
        }],
    )
    rows = run()
    assert len(rows) == 1
    r = rows[0]
    assert r["url"] == url
    assert r["created_at"] == "2026-11-27"
    assert "600519" in (r["assets"] or "")
    assert isinstance(r["content_sha256"], str) and len(r["content_sha256"]) == 64


def test_cninfo_latest_stub_is_dropped_while_staging_pdf_is_kept(isolated_prepare):
    src, cninfo, _dst, run = isolated_prepare
    _write_parquet(
        src / "board=news" / "2026-11" / "part-stub.parquet",
        [{
            "code": "stub-hash-1",
            "url": "https://static.cninfo.com.cn/finalpage/2026-11-27/1225694301.PDF",
            "board": "cn-cninfo-latest",
            "title": "关于重大资产重组的公告",
            "text": "贵州茅台（600519）",
            "source": "json",
        }],
    )
    body = "公司拟以现金方式收购标的公司股权，交易完成后将进一步完善上游供应链布局。"
    _write_parquet(
        cninfo / "2026-11" / "part-pdf.parquet",
        [{
            "code": "1225694301",
            "url": "http://static.cninfo.com.cn/finalpage/2026-11-27/1225694301.PDF",
            "board": "cn-sse-announcements",
            "title": "关于重大资产重组的公告",
            "uid": "600519",
            "text": body,
            "source": "pdf",
        }],
    )
    rows = run()
    assert len(rows) == 1
    assert rows[0]["source"] == "pdf"
    assert rows[0]["text"] == body


def test_pdfx_text_in_board_news_is_kept_and_deduped_against_staging(isolated_prepare):
    src, cninfo, _dst, run = isolated_prepare
    body = "经独立董事专门会议审核，公司拟向全体股东派发现金红利并回购部分社会公众股份。"
    # pdfx/text.py writes source="pdf" under data/parquet/board=news with URL-hash code and https URL
    _write_parquet(
        src / "board=news" / "2026-11" / "part-20261127-abc-pdf.parquet",
        [{
            "code": "url-hash-xyz",
            "url": "https://static.cninfo.com.cn/finalpage/2026-11-27/1225694301.pdf",
            "board": "cn-sse-announcements",
            "title": "利润分配及回购股份方案公告",
            "text": body,
            "source": "pdf",
        }],
    )
    # backfill/cninfo.py writes to data/staging/cninfo with announcementId code and http URL
    _write_parquet(
        cninfo / "2026-11" / "part-backfill.parquet",
        [{
            "code": "1225694301",
            "url": "http://static.cninfo.com.cn/finalpage/2026-11-27/1225694301.PDF",
            "board": "cn-sse-announcements",
            "title": "利润分配及回购股份方案公告",
            "uid": "600519",
            "text": body,
            "source": "pdf",
        }],
    )
    rows = run()
    assert len(rows) == 1
    assert rows[0]["code"] == "1225694301"
    # Forced replay must remain deduplicated
    rows_after_force = run("--force")
    assert len(rows_after_force) == 1


def test_pdfx_text_only_in_board_news_is_not_dropped(isolated_prepare):
    src, _cninfo, _dst, run = isolated_prepare
    body = "公司已完成向特定对象发行股票的募集资金专户设立及三方监管协议签署工作。"
    _write_parquet(
        src / "board=news" / "2026-11" / "part-20261127-only-pdf.parquet",
        [{
            "code": "url-hash-only",
            "url": "https://static.cninfo.com.cn/finalpage/2026-11-27/1225699999.pdf",
            "board": "cn-szse-announcements",
            "title": "关于签署募集资金三方监管协议的公告",
            "text": body,
            "source": "pdf",
        }],
    )
    rows = run()
    assert len(rows) == 1
    assert rows[0]["source"] == "pdf"
    assert rows[0]["url"].endswith("1225699999.pdf")


def test_staging_pdf_takes_precedence_over_eastmoney_stub_regardless_of_file_order(isolated_prepare):
    src, cninfo, _dst, run = isolated_prepare
    _write_parquet(
        src / "board=news" / "2026-11" / "a_stub.parquet",
        [{
            "code": "em-stub-1",
            "url": "https://static.cninfo.com.cn/finalpage/2026-11-27/1225694302.pdf",
            "board": "oc-eastmoney-announcement",
            "title": "关于中标重大工程项目的公告",
            "text": "中国建筑（601668）重大工程中标列表摘要信息。",
            "source": "opencli",
        }],
    )
    full_body = "本公司近期获得多项重大房屋建筑与基础设施项目施工总承包中标通知书，合计金额超过三百亿元。"
    _write_parquet(
        cninfo / "2026-11" / "z_pdf.parquet",
        [{
            "code": "1225694302",
            "url": "http://static.cninfo.com.cn/finalpage/2026-11-27/1225694302.PDF",
            "board": "cn-sse-announcements",
            "title": "关于中标重大工程项目的公告",
            "uid": "601668",
            "text": full_body,
            "source": "pdf",
        }],
    )
    rows = run()
    assert len(rows) == 1
    assert rows[0]["source"] == "pdf"
    assert rows[0]["text"] == full_body
