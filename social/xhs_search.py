"""Capture Xiaohongshu keyword search cards through OpenCLI."""
import argparse
import json
import os
import re
import subprocess
from datetime import datetime

import pyarrow as pa
import pyarrow.parquet as pq

from nmd_runtime.opencli_run import cdp_ready, ensure_cdp, registered_cdp, run as run_opencli
from social.xhs_index import ROOT, SCHEMA

OUT = ROOT / "data/index/xiaohongshu-search"
# 搜索结果页的笔记链接；只取路径里的 24 位 id，不保存带 token 的链接。
NOTE_PATH = re.compile(r"/(?:search_result|explore|note)/([0-9a-f]{24})/?$")
# Kaze 是本机登录态浏览器（见 browser_fetch.py）；它开着就用它的登录态。
LOGGED_IN_CDP = registered_cdp()


def browser_endpoint():
    """优先用 Kaze 的登录态浏览器，否则起一个本地 Chrome。"""
    if cdp_ready(LOGGED_IN_CDP):
        return LOGGED_IN_CDP
    return ensure_cdp()


def topic_rows(payload, keyword, taken_at):
    """关键词搜索结果，只留 id/标题/互动数，不留作者和签名链接。

    只接受 search 适配器的行：它带 rank，feed（探索页）不带。没有 rank 的
    行一律不收，免得把探索页当成关键词结果。
    """
    rows = []
    seen = set()
    for item in payload.get("data") or []:
        if item.get("rank") is None:
            continue
        url = (item.get("url") or "").split("?")[0]
        match = NOTE_PATH.search(url)
        if not match:
            continue
        note_id = match.group(1)
        title = (item.get("title") or "").strip()
        if not title or note_id in seen:
            continue
        seen.add(note_id)
        likes = item.get("likes")
        rows.append({
            "keyword": keyword,
            "note_id": note_id,
            "title": title[:120],
            "likes": str(likes) if likes is not None else "",
            "taken_at": taken_at,
        })
    if not rows:
        raise ValueError("搜索页没有可保存的可见笔记")
    return rows


def failure_reason(process):
    """OpenCLI 失败的原因；适配器把错误放在 stdout 的 JSON 里。"""
    text = (process.stderr.strip() or process.stdout.strip()).decode("utf-8", "replace")
    try:
        error = (json.loads(text) or {}).get("error") or {}
    except ValueError:
        error = {}
    if error.get("message"):
        return f"{error.get('code', 'ERROR')}：{error['message']}"
    return text[:400] or "无错误输出"


def search_topic(keyword, stamp):
    """跑一次关键词搜索并取回可见笔记。"""
    process = run_opencli(
        ["xiaohongshu", "search", keyword, "--limit", "20", "-f", "json"],
        timeout=180,
        cdp_fallback=False,
    )
    if process.returncode != 0:
        raise ValueError(f"OpenCLI 退出码 {process.returncode}：{failure_reason(process)}")
    payload = json.loads(process.stdout.decode("utf-8"))
    if payload.get("ok") is not True:
        raise ValueError(f"OpenCLI 未返回成功结果：{failure_reason(process)}")
    return topic_rows(payload, keyword, stamp)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("keywords", nargs="*", default=["投资", "创业", "AI创业"])
    args = parser.parse_args()
    now = datetime.now().astimezone()
    stamp = now.isoformat(timespec="seconds")
    endpoint = browser_endpoint()
    if not endpoint:
        raise SystemExit("没有可用的浏览器：Kaze 未开，也起不了本地 Chrome")
    os.environ["OPENCLI_CDP_ENDPOINT"] = endpoint
    rows = []
    for keyword in dict.fromkeys(args.keywords):
        try:
            batch = search_topic(keyword, stamp)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise SystemExit(f"{keyword}：{exc}") from exc
        rows.extend(batch)
        print(f"{keyword}：{len(batch)} 条可见笔记", flush=True)
    folder = OUT / now.strftime("%Y-%m-%d")
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / f"part-{now.strftime('%H%M%S%f')}.parquet"
    schema = SCHEMA.insert(0, pa.field("keyword", pa.string()))
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), file, compression="snappy")
    print(f"{len(rows)} 条观察 -> {file}")


if __name__ == "__main__":
    main()
