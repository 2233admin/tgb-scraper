"""Read one item from the publisher's current page. No archives, pagination or storage."""

from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlsplit

from .article_news import (
    ARTICLE_LIST,
    parse_article,
    select_article,
    select_listing,
    valid_detail,
)
from .flash_news import FLASH_LIST, parse_flash

MAX_BYTES = 2 * 1024 * 1024


def get(url):
    if url not in (ARTICLE_LIST, FLASH_LIST) and not valid_detail(url):
        raise ValueError("URL outside latest financial news sources")
    parts = urlsplit(url)
    target = parts.path + ("?" + parts.query if parts.query else "")
    try:
        with closing(HTTPSConnection(parts.hostname, timeout=12)) as connection:
            connection.request(
                "GET",
                target,
                headers={
                    "User-Agent": "news-and-market-data/0.1 (latest news reader)",
                    "Accept-Encoding": "identity",
                },
            )
            with connection.getresponse() as response:
                if response.status != 200:
                    raise ValueError(f"{parts.hostname}: HTTP {response.status}")
                expected = response.length
                data = response.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES or (
                    expected is not None and len(data) != expected
                ):
                    raise ValueError(
                        f"{parts.hostname}: incomplete or oversized response"
                    )
                return data
    except HTTPException as error:
        raise ValueError(f"{parts.hostname}: incomplete HTTP response") from error


def collect(kind):
    if kind == "headline":
        url, title, published = select_listing(get(ARTICLE_LIST))
        return dict(
            kind="headline",
            source_id="cn-chinanews-finance",
            publisher="中国新闻网",
            listing_url=ARTICLE_LIST,
            url=url,
            title=title,
            published_at=published,
            fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            use_status="reference_cache_only",
        )
    if kind == "article":
        listing = ARTICLE_LIST
        url, title = select_article(get(listing))
        if not valid_detail(url):
            raise ValueError("article link outside publisher detail pages")
        row = parse_article(get(url), url, title)
    elif kind == "flash":
        listing = FLASH_LIST
        row = parse_flash(get(listing))
    else:
        raise ValueError("choose article or flash")
    return dict(
        row,
        kind=kind,
        listing_url=listing,
        use_status="reference_cache_only",
        fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        text_sha256=sha256(row["text"].encode("utf8")).hexdigest(),
    )
