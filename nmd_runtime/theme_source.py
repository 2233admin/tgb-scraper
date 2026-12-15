"""Public jiuyangongshe article fetch for theme work.

The public page server-renders an empty ``text-box``; the full article lives
in the embedded ``window.__NUXT__`` payload. This module binds to that
payload literally (article_id + routePath must match the URL), decodes the
``content`` HTML with :class:`html.parser.HTMLParser` only (no JS execution),
and never falls back to ``<title>``/meta/preview text.
"""
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.client import HTTPException, HTTPSConnection
from urllib.parse import urlsplit

HOST = "www.jiuyangongshe.com"
URL_RE = re.compile(r"https://www\.jiuyangongshe\.com/a/[a-z0-9]{1,64}")
LIMIT = 4 * 1024 * 1024
_UA = "news-and-market-data/0.1 (public history)"

_NUXT = "window.__NUXT__="
_PARAMS_RE = re.compile(
    r"window\.__NUXT__=\(function\((?P<params>[A-Za-z_$][\w$]*(?:\s*,\s*[A-Za-z_$][\w$]*)*)\)\s*\{\s*return"
)
_FIELD_RE_CACHE: dict[str, re.Pattern] = {}


def _field_re(name: str) -> re.Pattern:
    pat = _FIELD_RE_CACHE.get(name)
    if pat is None:
        pat = _FIELD_RE_CACHE[name] = re.compile(re.escape(name) + r"\s*:")
    return pat


def _check_url(url: str) -> str:
    if not isinstance(url, str) or not URL_RE.fullmatch(url):
        raise ValueError("expected a public https://www.jiuyangongshe.com/a/ article URL")
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc != HOST or parts.query or parts.fragment:
        raise ValueError("expected a public https://www.jiuyangongshe.com/a/ article URL")
    return url.rsplit("/", 1)[1]


def _get(article_id: str) -> bytes:
    try:
        conn = HTTPSConnection(HOST, timeout=12)
        try:
            conn.request(
                "GET",
                "/a/" + article_id,
                headers={"User-Agent": _UA, "Accept-Encoding": "identity"},
            )
            response = conn.getresponse()
            try:
                if response.status != 200:
                    raise ValueError(f"{HOST}: HTTP {response.status}")
                data = response.read(LIMIT + 1)
                if len(data) > LIMIT:
                    raise ValueError(f"{HOST}: oversized response")
                return data
            finally:
                response.close()
        finally:
            conn.close()
    except HTTPException as exc:
        raise ValueError(f"{HOST}: incomplete HTTP response") from exc
    except OSError as exc:
        raise ValueError(f"{HOST}: request failed") from exc


def _scan_quoted(src: str, i: int) -> tuple[str, int]:
    # src[i] == '"'; return (literal slice, index past closing quote).
    j = i + 1
    n = len(src)
    while j < n:
        ch = src[j]
        if ch == "\\":
            j += 2
            continue
        if ch == '"':
            return src[i : j + 1], j + 1
        j += 1
    raise ValueError("unterminated string in page payload")


def _decode_literal(literal: str) -> str:
    try:
        value = json.loads(literal)
    except ValueError as exc:
        raise ValueError("unsupported page payload") from exc
    if not isinstance(value, str):
        raise ValueError("unsupported page payload")
    return value


def _split_args(argstr: str) -> list[str]:
    parts, depth, i, start = [], 0, 0, 0
    n = len(argstr)
    while i < n:
        ch = argstr[i]
        if ch == '"':
            _, i = _scan_quoted(argstr, i)
            continue
        if ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(argstr[start:i])
            start = i + 1
        i += 1
    parts.append(argstr[start:])
    return parts


def _const_value(expr: str, env: dict[str, object]) -> object:
    expr = expr.strip()
    if not expr:
        raise ValueError("unsupported page payload")
    if expr.startswith('"'):
        literal, end = _scan_quoted(expr, 0)
        if expr[end:].strip():
            raise ValueError("unsupported page payload")
        return _decode_literal(literal)
    if expr == 'Array(0)':
        return []
    if re.fullmatch(r"[A-Za-z_$][\w$]*", expr):
        if expr == "null":
            return None
        if expr == "true":
            return True
        if expr == "false":
            return False
        if expr not in env:
            raise ValueError("unsupported page payload")
        return env[expr]
    if re.fullmatch(r"-?\d+(?:\.\d+)?", expr):
        num = float(expr) if "." in expr else int(expr)
        return num
    raise ValueError("unsupported page payload")



def _build_env(script: str) -> dict[str, object]:
    m = _PARAMS_RE.search(script)
    if not m:
        raise ValueError("unsupported page structure: NUXT payload not found")
    params = [p.strip() for p in m.group("params").split(",")]
    # Call args follow the factory body: }}}(<args>)); at the script end.
    # Quoted-string aware so parens inside payload strings cannot confuse it.
    m2 = re.search(
        r'\}\s*\((?P<args>(?:"(?:[^"\\]|\\.)*"|Array\(0\)|[^()"])*)\)\s*\)\s*;?\s*$',
        script,
        re.DOTALL,
    )
    if not m2:
        raise ValueError("unsupported page structure: NUXT payload not found")
    raw_args = _split_args(m2.group("args"))
    if len(raw_args) != len(params):
        raise ValueError("unsupported page structure: NUXT payload not found")
    env: dict[str, object] = {}
    for name, raw in zip(params, raw_args):
        env[name] = _const_value(raw, {})
    return env


def _resolve_field(scope: str, name: str, env: dict[str, object]) -> tuple[object, int, int]:
    m = _field_re(name).search(scope)
    if not m:
        raise ValueError(f"unsupported page structure: {name} not found")
    pos = m.end()
    while pos < len(scope) and scope[pos] in " \t\r\n":
        pos += 1
    if pos >= len(scope):
        raise ValueError("unsupported page payload")
    if scope[pos] == '"':
        literal, end = _scan_quoted(scope, pos)
        return _decode_literal(literal), m.start(), end
    m2 = re.match(r"[A-Za-z_$][\w$]*|null|true|false|-?\d+(?:\.\d+)?", scope[pos:])
    if not m2:
        raise ValueError("unsupported page payload")
    return _const_value(m2.group(0), env), m.start(), pos + m2.end()


def _balanced(src: str, i: int, open_ch: str, close_ch: str) -> tuple[str, int]:
    # src[i] == open_ch; return (inner text, index past close_ch).
    depth, j, n = 0, i, len(src)
    while j < n:
        ch = src[j]
        if ch == '"':
            _, j = _scan_quoted(src, j)
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return src[i + 1 : j], j + 1
        j += 1
    raise ValueError("unsupported page payload")


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "br" and not self._skip:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            if self._skip:
                self._skip -= 1
        elif tag in ("p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article"):
            if not self._skip:
                self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def _html_to_text(content_html: str) -> str:
    parser = _Text()
    parser.feed(content_html)
    parser.close()
    lines = [line.strip() for line in "".join(parser.parts).splitlines()]
    return "\n".join(line for line in lines if line)


def _parse_article(url: str, article_id: str, html: str, fetched_at: str) -> dict:
    idx = html.find(_NUXT)
    if idx < 0:
        raise ValueError("unsupported page structure: NUXT payload not found")
    end = html.find("</script>", idx)
    script = html[idx:end if end >= 0 else len(html)]
    env = _build_env(script)

    route, _, _ = _resolve_field(script, "routePath", env)
    if route != "/a/" + article_id:
        raise ValueError("article payload does not match URL")

    m = _field_re("article_id").search(script)
    if not m:
        raise ValueError("unsupported page structure: article_id not found")
    block_start = script.rfind("{data:{", 0, m.start())
    if block_start < 0:
        raise ValueError("unsupported page structure: article block not found")
    block_end = script.find("},commendPage", m.end())
    if block_end < 0:
        raise ValueError("unsupported page structure: article block not found")
    block = script[block_start : block_end + 1]

    found_id, _, _ = _resolve_field(block, "article_id", env)
    if found_id != article_id:
        raise ValueError("article payload does not match URL")

    title, _, _ = _resolve_field(block, "title", env)
    content, _, _ = _resolve_field(block, "content", env)
    created, _, _ = _resolve_field(block, "create_time", env)
    if not isinstance(title, str) or not title.strip():
        raise ValueError("unsupported page structure: title not found")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("unsupported page structure: content not found")
    if not isinstance(created, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}.*", created.strip()):
        raise ValueError("unsupported page structure: create_time not found")

    um = _field_re("user").search(block)
    if not um:
        raise ValueError("unsupported page structure: user not found")
    pos = um.end()
    while pos < len(block) and block[pos] in " \t\r\n":
        pos += 1
    if pos >= len(block) or block[pos] != "{":
        raise ValueError("unsupported page structure: user not found")
    inner, _ = _balanced(block, pos, "{", "}")
    author, _, _ = _resolve_field(inner, "nickname", env)
    if not isinstance(author, str) or not author.strip():
        raise ValueError("unsupported page structure: nickname not found")

    sm = _field_re("stock_list").search(block)
    if not sm:
        raise ValueError("unsupported page structure: stock_list not found")
    pos = sm.end()
    while pos < len(block) and block[pos] in " \t\r\n":
        pos += 1
    tags: list[str] = []
    if pos < len(block) and block[pos] == "[":
        inner_list, _ = _balanced(block, pos, "[", "]")
        for nm in _field_re("name").finditer(inner_list):
            q = nm.end()
            while q < len(inner_list) and inner_list[q] in " \t\r\n":
                q += 1
            if q >= len(inner_list):
                continue
            if inner_list[q] == '"':
                literal, _ = _scan_quoted(inner_list, q)
                value = _decode_literal(literal)
            else:
                m2 = re.match(r"[A-Za-z_$][\w$]*|null|true|false", inner_list[q:])
                if not m2:
                    continue
                resolved = _const_value(m2.group(0), env)
                if not isinstance(resolved, str):
                    continue
                value = resolved
            value = value.strip()
            if value and value not in tags:
                tags.append(value)
        if inner_list.strip() and not tags:
            raise ValueError("unsupported page structure: stock_list names not found")
    else:
        resolved_list = _const_value(
            re.match(r"[A-Za-z_$][\w$]*|null|true|false", block[pos:]).group(0)
            if re.match(r"[A-Za-z_$][\w$]*|null|true|false", block[pos:])
            else "",
            env,
        )
        if resolved_list is None:
            tags = []
        else:
            raise ValueError("unsupported page structure: stock_list not found")

    text = _html_to_text(content)
    if not text:
        raise ValueError("unsupported page structure: article body is empty")
    return {
        "url": url,
        "title": title.strip(),
        "author": author.strip(),
        "published_at_raw": created.strip(),
        "text": text,
        "tags": tags,
        "fetched_at": fetched_at,
    }


def fetch_article(url: str) -> dict:
    """Fetch one public article page and return its evidence fields."""
    article_id = _check_url(url)
    raw = _get(article_id)
    try:
        html = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{HOST}: undecodable response") from exc
    return _parse_article(
        url, article_id, html, datetime.now(timezone.utc).isoformat(timespec="seconds")
    )
