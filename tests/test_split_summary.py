"""split.summarize 回归：列内 source=None 不崩，按 `-` 计数（F3）。"""
import pyarrow as pa

from newsroom.split import summarize


def test_none_source_counts_as_dash():
    t = pa.table({"board": ["news", "news"], "source": ["rss", None]})
    n, boards = summarize(t)
    assert n == 2
    assert boards[("news", "rss")] == 1
    assert boards[("news", "-")] == 1


def test_missing_source_column_defaults_to_dash():
    t = pa.table({"board": ["news"]})
    n, boards = summarize(t)
    assert (n, boards[("news", "-")]) == (1, 1)
