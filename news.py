"""新闻源采集入口兼容层：核心实现已拆入 newsroom/news_{constants,storage,parsers,runner}.py。

保留根目录 ``news`` 模块的全部符号与 ``monkeypatch.setattr(news, ...)`` 兼容语义。
"""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import threading
import time
import types
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

import feedparser
import httpx
import pyarrow as pa
import pyarrow.parquet as pq
from lxml import html as LH

import jin10.mcp_poll as jin10_mcp_poll
from newsroom import news_constants as _news_constants
from newsroom import news_parsers as _news_parsers
from newsroom import news_runner as _news_runner
from newsroom import news_storage as _news_storage
from newsroom.host_policy import Deferred, HostPolicy, retry_deadline
from newsroom.news_constants import (
    EXTRA,
    EXACT_DEDUP_SOURCES,
    FASTBULL,
    FASTBULL_ARTICLE,
    HEALTH,
    HKEX_REGULATORY,
    INCOMPLETE_ARTICLE,
    MCP_FLASH_SCHEMA,
    METADATA_FEEDS,
    MICROSOFT,
    MICROSOFT_ARTICLE,
    MICROSOFT_FEED,
    MKTNEWS,
    NEWS_BASE_SCHEMA,
    NEWS_SCHEMA,
    OBSERVATION_COLUMNS,
    PARALLEL_KINDS,
    PROBE_SECONDS,
    ROOT,
    SCRIPT_ASSIGNMENT,
    SEC_10K,
    SEC_ACCESSION,
    SEC_INDEX,
    SEC_UPDATED,
    SKIP,
    TENCENT,
    TENCENT_ARTICLE,
    UA,
    UTC_EPOCH,
    VERSIONED_KINDS,
    WALL_CLOCK,
    WIRE_FEEDS,
    X_WATCH,
    CapabilityGap,
    NonJson,
    SourceUnavailable,
    _OKX,
    _VALID_MONTH,
)
from newsroom.news_parsers import (
    _CHINA_IDS,
    _china_ids,
    _mark_discovery,
    _null_publication,
    _raw_field,
    _source_offset,
    _stable_url_key,
    _now_observed_at,
    add_microsoft_details,
    already_observed_microsoft_rss,
    ce_publication_time,
    configured_list,
    dig,
    embedded_payload,
    fetch_article_body,
    fetch_rss,
    fetch_text,
    fill_rss_bodies,
    load_payload,
    map_items,
    metadata_timestamp,
    microsoft_detail,
    microsoft_rss_code,
    microsoft_rss_history,
    named_values,
    parse_10jqka_time,
    parse_cdp_html,
    parse_cdp_json,
    parse_fastbull,
    parse_json,
    parse_metadata_rss,
    parse_miit,
    parse_opencli,
    parse_opencli_web,
    parse_rss,
    parse_tencent,
    parse_web,
    parse_web_html,
    row,
    script_values,
    sec_user_agent,
)
from newsroom.news_runner import (
    _auto_pipeline,
    _capture_parse,
    _db_count,
    _guarded_parse,
    _parallel_safe,
    failure_details,
    load_health,
    load_sources,
    main,
    mark,
    print_status,
    registry_sha,
    retry_time,
    run_snapshot,
    save_health,
    source_state,
)
from newsroom.news_storage import (
    RssFeedCache,
    SeenSet,
    _coarser_replay,
    _history_index,
    _obs_keys,
    _replayed_content,
    code_of,
    dedup_mktnews,
    frozen_version_code,
    has_legacy_url,
    legacy_history,
    new_observations,
    news_month_bucket,
    observation,
    partition_rows_by_month,
    publish_versioned_news,
    recover_versioned_news,
    seen_code,
    seen_frozen_version,
    version_code,
    write_part,
)
from newsroom.temporal import TIME_FIELDS, publication, record_observations
from nmd_runtime.acquisition_cache import capture
from nmd_runtime.opencli_run import run as run_opencli
from nmd_runtime.scrape import SCHEMA, dedup_rows, open_state

_SUBMODULES = (_news_constants, _news_storage, _news_parsers, _news_runner)


class _NewsFacade(types.ModuleType):
    """Propagate monkeypatch/setattr overrides on ``news`` into ``newsroom.news_*``."""

    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        for mod in _SUBMODULES:
            if name in mod.__dict__:
                setattr(mod, name, value)

    def __delattr__(self, name):
        super().__delattr__(name)
        for mod in _SUBMODULES:
            if name in mod.__dict__:
                delattr(mod, name)


sys.modules[__name__].__class__ = _NewsFacade


if __name__ == "__main__":
    main()
