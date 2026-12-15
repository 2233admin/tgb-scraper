"""Read a pinned openEuler news header. A source date is not a grant to use the article."""
from datetime import date
from hashlib import sha256
import re
from urllib.parse import quote, unquote

import httpx
import yaml

from history_openeuler import COMMIT, HOST

PREFIX_BYTES = 1024
NEWS = HOST + '/zh/news/'
RAW = f'https://raw.githubusercontent.com/openeuler-mirror/openEuler-portal/{COMMIT}/app/zh/news/'
BLOG = HOST + '/zh/blog/'
BLOG_RAW = f'https://raw.githubusercontent.com/openeuler-mirror/openEuler-portal/{COMMIT}/app/zh/blog/'

# The pinned Git tree has these two routes as directories with index.md, not sibling .md files.
DATE_REVIEW_COMMIT = '1efbf64ab86becc757ab860ab3f8cf220303f30b'
INDEX_PREFIXES = {
    '4237cbbddbc681dd1bf563b0b5f51c3b1c536d191d4ff313aeed0286037f4bf4': '41cda3c087fa4714c140ab5f7ab2ff9a1023911346ef1f55ac24c6559608c2dd',
    'e89719a10b17db3e4cbb43d28ffb3a5287627fb05ea7c5fd07fa4344b29aa66a': '9f0ec53688d55cf6ac1178c67490930ad15f05d6be5068d39af9dd19f8744677',
}


def _verified_index(url: str) -> bool:
    return COMMIT == DATE_REVIEW_COMMIT and sha256(url.encode()).hexdigest() in INDEX_PREFIXES


def _canonical_source(url: str, prefix: str, raw: str, allow_index: bool) -> str:
    if not isinstance(url, str) or not url.startswith(prefix):
        raise ValueError('Expected a canonical openEuler Chinese locator')
    segments = []
    for raw_part in url[len(prefix):].split('/'):
        part = unquote(raw_part, errors='strict')
        if (not part.strip() or part in ('.', '..') or not part.isprintable()
                or any(char in part for char in '/\\%?#') or re.search(r'%(?![0-9a-fA-F]{2})', raw_part)):
            raise ValueError('Invalid openEuler path')
        segments.append(quote(part, safe=''))
    if segments[-1].lower().endswith(('.md', '.html')):
        raise ValueError('Expected the extensionless publisher locator')
    suffix = '/index.md' if allow_index and _verified_index(url) else '.md'
    return raw + '/'.join(segments) + suffix


def _source_url(url: str) -> str:
    return _canonical_source(url, NEWS, RAW, True)


def _blog_source_url(url: str) -> str:
    return _canonical_source(url, BLOG, BLOG_RAW, False)


def _publication_day(prefix: bytes, eof: bool, expected: str = 'news') -> str | None:
    # A date before the byte cap isn't enough: the rest of the header can contain a duplicate.
    end_line = rb'(?:\r?\n|\Z)' if eof else rb'\r?\n'
    match = re.match(rb'(?:\xef\xbb\xbf)?---\r?\n(.*?)^---[ \t]*' + end_line, prefix, re.S | re.M)
    if not match:
        return None
    try:
        root = yaml.compose(match[1].decode('utf-8'), Loader=yaml.BaseLoader)
        if not isinstance(root, yaml.MappingNode) or root.flow_style:
            return None
        seen = set()
        fields = {}
        for key, value in root.value:
            if (not isinstance(key, yaml.ScalarNode) or key.start_mark.column != 0
                    or key.value in seen or key.value == '<<'):
                return None
            seen.add(key.value)
            if key.value in ('category', 'date'):
                if not isinstance(value, yaml.ScalarNode) or value.tag != 'tag:yaml.org,2002:str':
                    return None
                fields[key.value] = value.value
        day = fields.get('date', '')
        match = re.fullmatch(r'([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})', day)
        if fields.get('category') == expected and match:
            return date(*map(int, match.groups())).isoformat()
    except (ValueError, yaml.YAMLError, RecursionError):
        pass  # Parser diagnostics can contain unreviewed text; never log them.
    return None


def _resolve(client: httpx.Client, source: str, bound: int, expected: str) -> dict:
    result = {'state': 'unknown', 'day': None, 'source_commit': COMMIT}
    # Building the Request directly avoids merging client params, cookies or custom secrets.
    request = httpx.Request('GET', source, headers={
        'User-Agent': 'CNCorpusHistory/1.0 (AI training corpus metadata crawler)',
        'Range': f'bytes=0-{bound - 1}', 'Accept-Encoding': 'identity',
    })
    response = client.send(request, stream=True, follow_redirects=False, auth=None)
    try:
        if response.status_code in (404, 410, 416):
            return result
        if response.is_error:
            response.raise_for_status()
        if response.status_code != 206:
            return result
        headers = response.headers
        if any(key in headers for key in ('x-robots-tag', 'content-signal', 'tdm-reservation', 'tdm-policy')):
            raise PermissionError('Unreviewed source access directive')
        interval = re.fullmatch(r'bytes 0-([0-9]{1,10})/([1-9][0-9]{0,18})', headers.get('content-range', ''))
        if not interval or headers.get('content-encoding', 'identity').lower() != 'identity':
            return result
        end, total = map(int, interval.groups())
        size = end + 1
        if (size != min(total, bound) or headers.get('content-length', str(size)) != str(size)
                or headers.get('content-type', '').split(';')[0].lower() != 'text/plain'):
            return result
        prefix = bytearray()
        for chunk in response.iter_bytes(chunk_size=bound):
            if len(prefix) + len(chunk) > size:
                return result
            prefix.extend(chunk)
        if len(prefix) == size:
            result['prefix_sha256'] = sha256(prefix).hexdigest()
            day = _publication_day(bytes(prefix), size == total, expected)
            if day is not None:
                result.update(state='dated', day=day)
        return result
    finally:
        response.close()


def date_candidate(client: httpx.Client, url: str) -> dict:
    """Resolve an exact URL already confirmed listed by the caller, using its guarded client.

    `dated`: the pinned source day normalized to YYYY-MM-DD. `unknown`: no usable proof.
    Both include source_commit; prefix_sha256 covers only a validated, fully received
    byte range. No redirects, retries, writes or rights inference. HTTP denials and
    temporary failures propagate; an absent source at this revision is unknown.
    """
    source = _source_url(url)
    bound = 512 if _verified_index(url) else PREFIX_BYTES
    return _resolve(client, source, bound, 'news')


def date_blog_candidate(client: httpx.Client, url: str) -> dict:
    """Resolve an exact /zh/blog/ URL already confirmed listed by the caller.

    Same contract as date_candidate with category 'blog'. The caller checks sitemap
    and tree equality; the locator maps directly to /app/zh/blog/<path>.md.
    """
    return _resolve(client, _blog_source_url(url), PREFIX_BYTES, 'blog')
