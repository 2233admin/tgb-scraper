import shutil
import subprocess
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import news


FORUM = dict(code="post", board="bbs", floor=1, text="reply", n_img=0,
             source="html", author="reader", created_at="2026-11-26 12:00")


def article():
    return news.row("example-source", "https://example.invalid/article", "title", "article", "", "html")


def shard(tmp_path, board, name, *rows):
    path = tmp_path / "data" / "parquet" / f"board={board}" / "2026-11" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(list(rows)), path)


def cli(tmp_path, *args):
    script = tmp_path / "scripts" / "verify.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile((Path(__file__).resolve().parents[1] / "scripts" / "verify.py"), script)
    return subprocess.run([sys.executable, "-I", "-X", "utf8", str(script), *args],
                          capture_output=True, encoding="utf-8", timeout=30)


def test_unsigned_html_news_is_not_a_forum_floor(tmp_path):
    shard(tmp_path, "bbs", "forum.parquet", FORUM)
    shard(tmp_path, "news", "news.parquet", article())
    result = cli(tmp_path, "--check")
    assert result.returncode == 0, result.stderr
    assert "check ok" in result.stdout.splitlines()
    assert "文件 2 个  行 2" in result.stdout


@pytest.mark.parametrize("board,field,value,diagnostic", [
    ("news", "code", "", "code"), ("news", "floor", None, "floor"),
    ("bbs", "author", "", "作者"), ("bbs", "created_at", "", "时间"),
])
def test_check_rejects_bad_earlier_shard_but_default_only_samples(tmp_path, board, field, value, diagnostic):
    row = article() if board == "news" else FORUM.copy()
    if board == "bbs":
        del row["source"]  # Older forum shards predate the source column.
    shard(tmp_path, board, "a.parquet", row, row | {field: value})
    shard(tmp_path, "zongban", "z.parquet", FORUM | {"board": "zongban"})
    failure = cli(tmp_path, "--check")
    assert failure.returncode != 0, failure.stdout
    assert "a.parquet" in failure.stderr and diagnostic in failure.stderr
    assert "check ok" not in failure.stdout
    sample = cli(tmp_path)
    assert sample.returncode == 0, sample.stderr
    assert "file: z.parquet" in sample.stdout
    assert "文件 2 个  行 3" in sample.stdout and "check ok" not in sample.stdout
