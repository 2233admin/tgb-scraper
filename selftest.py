"""一键自测：离线全量 pytest，无需记 flags。

用法：
    python selftest.py              # 全量，约 15 秒
    python selftest.py test_news_body.py   # 只跑指定文件（透传 pytest 参数）
"""
import sys

sys.dont_write_bytecode = True  # 等价于 python -B：不写 .pyc

import pytest


if __name__ == "__main__":
    args = sys.argv[1:] or ["."]
    raise SystemExit(pytest.main(["-p", "no:cacheprovider", "-q", *args]))
