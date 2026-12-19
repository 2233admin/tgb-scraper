"""Synchronous wire client for the official Jin10 MCP endpoint; no credential or quota storage."""
import codecs
import io
import json
from collections.abc import Callable
from contextlib import closing
from itertools import chain

import httpx


_ENDPOINT = 'https://mcp.jin10.com/mcp'
_VERSION = '2025-11-25'
_CODES = 'quote://codes'
_LIMIT = '今日该工具调用次数已达上限，请明日再试'
_TOOLS = frozenset(('get_kline', 'get_quote', 'get_news', 'list_news', 'list_flash',
                    'list_calendar', 'search_news', 'search_flash'))


class ProtocolError(RuntimeError):
    """HTTP, MCP negotiation, JSON-RPC, or malformed result failure."""


class BusinessError(RuntimeError):
    """Unsupported quote code, tool execution error, or unsuccessful business status."""


class DailyLimit(BusinessError):
    """The tool returned Jin10's exact daily-limit message."""


def invoke(token: str, name: str, args: dict, reserve: Callable[[], object]) -> dict:
    """Read quote://codes for free, or reserve once and dispatch a schema-validated tool call.

    The caller validates tool-specific arguments. A reservation exception propagates unchanged;
    after dispatch no failure is retried. Every invocation negotiates a fresh session.
    """
    if not isinstance(token, str) or not token or not all('!' <= c <= '~' for c in token):
        raise ValueError('Invalid Jin10 bearer credential')
    if not isinstance(args, dict) or not isinstance(name, str) or (name not in _TOOLS and not (name == _CODES and not args)):
        raise ValueError('Invalid Jin10 operation')
    if name != _CODES and not callable(reserve):
        raise ValueError('Paid Jin10 operation requires a reservation callback')
    args = args.copy()
    headers = {'Authorization': 'Bearer ' + token, 'Accept': 'application/json, text/event-stream'}
    with httpx.Client(headers=headers, trust_env=False, follow_redirects=False, timeout=30.0) as client:
        hello = _post(client, 'initialize', {'protocolVersion': _VERSION, 'capabilities': {},
                      'clientInfo': {'name': 'tgb-scraper', 'version': '1'}}, 1)
        if hello.get('protocolVersion') != _VERSION:
            raise ProtocolError('Unsupported MCP protocol version')
        client.headers['MCP-Protocol-Version'] = _VERSION
        _post(client, 'notifications/initialized')
        if name in (_CODES, 'get_quote', 'get_kline'):
            catalog = _catalog(_post(client, 'resources/read', {'uri': _CODES}, 2))
            if name == _CODES:
                return catalog
            if not any(row['code'] == args.get('code') for row in catalog['data']):
                raise BusinessError('Unknown Jin10 quote code')
        return _tool_result(_post(client, 'tools/call', {'name': name, 'arguments': args}, 3, reserve))


def _post(client, method, params=None, request_id=None, reserve=None):
    msg = {'jsonrpc': '2.0', 'method': method}
    if params is not None:
        msg['params'] = params
    if request_id is not None:
        msg['id'] = request_id
    request = client.build_request('POST', _ENDPOINT, json=msg)
    if reserve is not None:
        reserve()
    try:
        with closing(client.send(request, stream=True)) as response:
            if request_id is None:
                if response.status_code != 202 or response.read():
                    raise ProtocolError('MCP notification not acknowledged')
                return None
            if response.status_code != 200:
                raise ProtocolError('Jin10 MCP HTTP request failed')
            result = _result(response, request_id)
            if method == 'initialize' and 'Mcp-Session-Id' in response.headers:
                sid = response.headers['Mcp-Session-Id']
                if not sid or not all('!' <= c <= '~' for c in sid):
                    raise ProtocolError('Invalid MCP session header')
                client.headers['Mcp-Session-Id'] = sid
            return result
    except (httpx.HTTPError, httpx.InvalidURL):
        pass  # The underlying exception may carry request headers or server text.
    raise ProtocolError('Jin10 MCP transport failed')


def _unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ProtocolError('Duplicate JSON fields in MCP reply')
    return obj


def _json(text):
    try:
        return json.loads(text, object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        pass
    raise ProtocolError('Invalid JSON in MCP reply')


def _sse_lines(response):
    # Unlike str.splitlines() (used by HTTPX), SSE does not split on Unicode inside JSON strings.
    decoder = io.IncrementalNewlineDecoder(codecs.getincrementaldecoder('utf-8-sig')(), True)
    pending = ''
    try:
        for chunk in chain(response.iter_bytes(), (b'',)):
            lines = (pending + decoder.decode(chunk, final=not chunk)).split('\n')
            pending = lines.pop()
            yield from lines
    except UnicodeError:
        raise ProtocolError('Invalid UTF-8 in MCP event stream') from None


def _messages(response):
    media = response.headers.get('Content-Type', '').partition(';')[0].strip().lower()
    if media == 'application/json':
        yield _json(response.read())
        return
    if media != 'text/event-stream':
        raise ProtocolError('Unsupported MCP response type')
    data = []
    event = ''
    for line in _sse_lines(response):
        if not line:
            if event in ('', 'message') and data:
                payload = '\n'.join(data)
                if payload:  # MCP permits an empty priming event for resumable streams.
                    yield _json(payload)
            data.clear()
            event = ''
        else:
            field, _, value = line.partition(':')
            if field == 'data':
                data.append(value.removeprefix(' '))
            elif field == 'event':
                event = value.removeprefix(' ')


def _result(response, request_id):
    for msg in _messages(response):
        if not isinstance(msg, dict) or msg.get('jsonrpc') != '2.0':
            raise ProtocolError('Invalid MCP JSON-RPC version or envelope')
        if (isinstance(msg.get('method'), str) and 'id' not in msg
                and 'result' not in msg and 'error' not in msg):
            continue  # A server notification is not the response to this request.
        if type(msg.get('id')) is not int or msg['id'] != request_id or 'method' in msg:
            raise ProtocolError('Unexpected MCP response identity')
        if 'error' in msg:
            raise ProtocolError('MCP JSON-RPC error')
        if not isinstance(msg.get('result'), dict):
            raise ProtocolError('Invalid MCP JSON-RPC result')
        return msg['result']
    raise ProtocolError('Missing MCP response')


def _status(body):
    if not isinstance(body, dict) or type(body.get('status')) is not int:
        raise ProtocolError('Invalid Jin10 structured status')
    return body['status']


def _catalog(result):
    contents = result.get('contents')
    if not isinstance(contents, list) or len(contents) != 1:
        raise ProtocolError('Expected one Jin10 quote resource')
    item = contents[0]
    if (not isinstance(item, dict) or item.get('uri') != _CODES or item.get('mimeType') != 'application/json'
            or not isinstance(item.get('text'), str)):
        raise ProtocolError('Unexpected Jin10 quote resource')
    body = _json(item['text'])
    if _status(body) != 200:
        raise BusinessError('Jin10 quote resource request failed')
    rows = body.get('data')
    if (not isinstance(body.get('message'), str) or not isinstance(rows, list)
            or not all(isinstance(row, dict) and all(isinstance(row.get(k), str) and row[k].strip()
                       for k in ('code', 'name')) for row in rows)):
        raise ProtocolError('Invalid Jin10 quote catalog')
    return body


def _tool_result(result):
    failed = result.get('isError', False)
    if not isinstance(failed, bool):
        raise ProtocolError('Invalid MCP tool error flag')
    body = result.get('structuredContent')
    if failed or _status(body) != 200:
        if isinstance(body, dict) and body.get('message') == _LIMIT:
            raise DailyLimit(_LIMIT)
        blocks = result.get('content')
        if failed and isinstance(blocks, list) and any(
                isinstance(b, dict) and b.get('type') == 'text' and b.get('text') == _LIMIT for b in blocks):
            raise DailyLimit(_LIMIT)
        raise BusinessError('Jin10 tool request failed')
    return body
