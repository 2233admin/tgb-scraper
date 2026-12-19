from pathlib import Path

import pytest

from openalice.feeds import entry


def test_missing_or_replaced_local_tool_never_runs(tmp_path):
    with pytest.raises(ValueError, match='not installed'):
        entry('eastmoney', root=tmp_path)
    feed = tmp_path / 'default/datafeeds/eastmoney.ts'
    feed.parent.mkdir(parents=True)
    feed.write_text('different script', encoding='utf-8')
    with pytest.raises(ValueError, match='differs'):
        entry('eastmoney', root=tmp_path)
    with pytest.raises(ValueError, match='unknown'):
        entry('../eastmoney', root=tmp_path)
