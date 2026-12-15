"""Offline contracts for the Jin10 wire client (no gateway, cache, or credential lookup)."""
import json
import traceback

import httpx
import pytest

import jin10_wire as wire


URL = 'https://mcp.jin10.com/mcp'
VERSION = '2025-11-25'
TOKEN = 'synthetic-bearer'
PRIVATE = 'not-for-error-output'
LIMIT = '今日该工具调用次数已达上限，请明日再试'
CODES = 'quote://codes'
CATALOG = {'status': 200, 'data': [{'code': 'MOCK', 'name': '样品'}], 'message': 'ok'}
BODY = {'status': 200, 'data': {'headline': LIMIT, 'excerpt': 'one\u2028two'}, 'message': 'ok'}
START = ['initialize', 'notifications/initialized']


def resource(body=CATALOG, **changes):
    item = dict(uri=CODES, mimeType='application/json', text=json.dumps(body))
    return {'contents': [item | changes]}


def envelope(request, result):
    return {'jsonrpc': '2.0', 'id': request['id'], 'result': result}


def reply(request, result):
    return httpx.Response(200, json=envelope(request, result))


class Server:
    def __init__(self):
        self.events = []
        self.ids = set()
        self.overrides = {}
        self.session = None
        self.params = None
        self.sse = False

    def reserve(self):
        self.events.append('reserve')

    def __call__(self, request):
        assert request.method == 'POST' and str(request.url) == URL
        assert request.headers['Authorization'] == 'Bearer ' + TOKEN
        assert set(request.headers['Accept'].replace(' ', '').split(',')) == {'application/json', 'text/event-stream'}
        assert request.headers['Content-Type'] == 'application/json'
        msg = json.loads(request.content)
        assert msg['jsonrpc'] == '2.0'
        method = msg['method']
        self.events.append(method)
        if method == 'notifications/initialized':
            assert 'id' not in msg
        else:
            assert type(msg['id']) is int and msg['id'] not in self.ids
            self.ids.add(msg['id'])
        if method != 'initialize':
            assert request.headers['MCP-Protocol-Version'] == VERSION
            assert request.headers.get('Mcp-Session-Id') == self.session
        if method in self.overrides:
            return self.overrides[method](msg)
        if method == 'initialize':
            params = msg['params']
            assert params['protocolVersion'] == VERSION and params['capabilities'] == {}
            assert params['clientInfo']['name'] and params['clientInfo']['version']
            result = {'protocolVersion': VERSION, 'capabilities': {'tools': {}, 'resources': {}},
                      'serverInfo': {'name': 'fixture', 'version': '1'}}
        elif method == 'notifications/initialized':
            return httpx.Response(202)
        elif method == 'resources/read':
            assert msg['params'] == {'uri': CODES}
            result = resource()
        else:
            assert method == 'tools/call'
            self.params = msg['params']
            result = {'content': [{'type': 'text', 'text': PRIVATE}], 'structuredContent': BODY}
        headers = {'Mcp-Session-Id': self.session} if method == 'initialize' and self.session else {}
        if not self.sse:
            return httpx.Response(200, json=envelope(msg, result), headers=headers)
        # Priming event and notification precede a multiline reply; SSE id is not the RPC id.
        lines = [': fixture', 'id: prime', 'data:', '', 'event: message',
                 'data: {"jsonrpc":"2.0","method":"notifications/message"}', '', 'id: cursor']
        lines.extend('data: ' + line for line in json.dumps(envelope(msg, result), indent=1, ensure_ascii=False).split('\n'))
        payload = ('\r\n'.join(lines) + '\r\n\r\n').encode()
        def chunks():
            yield payload[:10]
            yield payload[10:]
            raise AssertionError('waited for EOF after receiving the reply')
        return httpx.Response(200, headers=headers | {'Content-Type': 'text/event-stream; charset=utf-8'},
                              content=chunks())


@pytest.fixture
def server(monkeypatch):
    peer = Server()
    client = httpx.Client
    def offline_client(**kwargs):
        assert kwargs['trust_env'] is False and kwargs['follow_redirects'] is False
        return client(transport=httpx.MockTransport(peer), **kwargs)
    monkeypatch.setattr(httpx, 'Client', offline_client)
    return peer


@pytest.mark.parametrize('name,args', [
    ('get_quote', {'code': 'MOCK'}), ('get_kline', {'code': 'MOCK', 'count': 3}),
    ('get_news', {'id': 'article'}), ('list_news', {}), ('list_flash', {'cursor': 'cursor'}),
    ('list_calendar', {}), ('search_news', {'keyword': 'sample'}), ('search_flash', {'keyword': 'sample'}),
])
@pytest.mark.parametrize('sse', [False, True])
def test_one_reserved_call_returns_only_structured_content(server, name, args, sse):
    server.sse = sse
    server.session = 'assigned-id' if sse else None
    assert wire.invoke(TOKEN, name, args, server.reserve) == BODY
    preflight = ['resources/read'] if name in ('get_quote', 'get_kline') else []
    assert server.events == START + preflight + ['reserve', 'tools/call']
    assert server.params == {'name': name, 'arguments': args}


def test_catalog_is_a_free_resource(server):
    assert wire.invoke(TOKEN, CODES, {}, server.reserve) == CATALOG
    assert server.events == START + ['resources/read']


@pytest.mark.parametrize('name', ['get_quote', 'get_kline'])
def test_quote_code_requires_exact_current_catalog_match(server, name):
    with pytest.raises(wire.BusinessError):
        wire.invoke(TOKEN, name, {'code': 'mock'}, server.reserve)
    assert server.events == START + ['resources/read']


@pytest.mark.parametrize('result', [
    {}, {'contents': []}, {'contents': resource()['contents'] * 2}, resource(uri='quote://other'),
    resource(mimeType='text/plain'), resource(text=PRIVATE), resource([]), resource({'status': 200}),
    resource(CATALOG | {'status': '200'}), resource(CATALOG | {'message': None}),
    resource(CATALOG | {'data': {}}), resource(CATALOG | {'data': [{'code': 'MOCK'}]}),
    resource(CATALOG | {'data': [{'code': True, 'name': 'x'}]}),
])
def test_unverified_catalog_never_authorizes_a_quote(server, result):
    server.overrides['resources/read'] = lambda req: reply(req, result)
    with pytest.raises(wire.ProtocolError) as exc:
        wire.invoke(TOKEN, 'get_quote', {'code': 'MOCK'}, server.reserve)
    assert PRIVATE not in str(exc.value) and server.events == START + ['resources/read']


def test_catalog_business_failure_prevents_reservation(server):
    server.overrides['resources/read'] = lambda req: reply(req, resource({'status': 403, 'message': PRIVATE}))
    with pytest.raises(wire.BusinessError) as exc:
        wire.invoke(TOKEN, 'get_kline', {'code': 'MOCK'}, server.reserve)
    assert PRIVATE not in str(exc.value) and server.events == START + ['resources/read']


@pytest.mark.parametrize('overrides', [
    {'jsonrpc': '1.0'}, {'id': True}, {'id': 1.0}, {'id': '1'}, {'id': 999},
    {'id': None}, {'result': {'protocolVersion': '2025-03-26'}}, {'result': {}},
    {'error': {'code': -1, 'message': PRIVATE}},
])
def test_invalid_initialize_reply_never_reserves(server, overrides):
    server.overrides['initialize'] = lambda req: httpx.Response(
        200, json=envelope(req, {'protocolVersion': VERSION}) | overrides)
    with pytest.raises(wire.ProtocolError) as exc:
        wire.invoke(TOKEN, 'list_news', {}, server.reserve)
    assert PRIVATE not in str(exc.value) and server.events == ['initialize']


@pytest.mark.parametrize('method,status', [('initialize', 307), ('notifications/initialized', 401),
                                          ('tools/call', 307), ('tools/call', 429)])
def test_http_failures_do_not_redirect_retry_or_expose_response(server, method, status):
    server.overrides[method] = lambda req: httpx.Response(status, text=LIMIT + PRIVATE,
                                                          headers={'Location': 'https://invalid.example/elsewhere'})
    with pytest.raises(wire.ProtocolError) as exc:
        wire.invoke(TOKEN, 'list_news', {}, server.reserve)
    expected = START + ['reserve', 'tools/call']
    assert server.events == expected[:expected.index(method) + 1]
    assert PRIVATE not in str(exc.value) and LIMIT not in str(exc.value)


def test_refused_reservation_propagates_without_call(server):
    denied = RuntimeError('local budget closed')
    def refuse():
        server.events.append('denied')
        raise denied
    with pytest.raises(RuntimeError) as exc:
        wire.invoke(TOKEN, 'get_quote', {'code': 'MOCK'}, refuse)
    assert exc.value is denied and server.events == START + ['resources/read', 'denied']


def test_timeout_after_dispatch_is_redacted_and_not_retried(server):
    def timeout(req):
        raise httpx.ReadTimeout(PRIVATE + TOKEN)
    server.overrides['tools/call'] = timeout
    with pytest.raises(wire.ProtocolError) as exc:
        wire.invoke(TOKEN, 'list_flash', {}, server.reserve)
    formatted = ''.join(traceback.format_exception(exc.value))
    assert PRIVATE not in str(exc.value) and exc.value.__context__ is None and exc.value.__cause__ is None
    assert (PRIVATE + TOKEN) not in formatted
    assert server.events == START + ['reserve', 'tools/call']


@pytest.mark.parametrize('result,kind', [
    ({'isError': True, 'content': [{'type': 'text', 'text': PRIVATE}]}, wire.BusinessError),
    ({'isError': True, 'content': [{'type': 'text', 'text': LIMIT}]}, wire.DailyLimit),
    ({'isError': True, 'content': [{'type': 'text', 'text': LIMIT + ' '}]}, wire.BusinessError),
    ({'structuredContent': {'status': 429, 'message': LIMIT}}, wire.DailyLimit),
    ({'structuredContent': {'status': 429, 'message': LIMIT + PRIVATE}}, wire.BusinessError),
    ({'isError': True, 'structuredContent': BODY}, wire.BusinessError),
    ({'isError': 'false', 'structuredContent': BODY}, wire.ProtocolError),
    ({'content': [{'type': 'text', 'text': json.dumps(BODY)}]}, wire.ProtocolError),
    ({'structuredContent': []}, wire.ProtocolError), ({'structuredContent': {}}, wire.ProtocolError),
    ({'structuredContent': {'status': True}}, wire.ProtocolError),
])
def test_tool_error_taxonomy_and_exact_quota_signal(server, result, kind):
    server.overrides['tools/call'] = lambda req: reply(req, result)
    with pytest.raises(kind) as exc:
        wire.invoke(TOKEN, 'list_calendar', {}, server.reserve)
    assert exc.type is kind and PRIVATE not in str(exc.value)
    if kind is wire.DailyLimit:
        assert str(exc.value) == LIMIT and isinstance(exc.value, wire.BusinessError)
    assert server.events == START + ['reserve', 'tools/call']


@pytest.mark.parametrize('bad', ['rpc-error', 'wrong-sse-id', 'empty-sse', 'bad-json', 'wrong-type', 'duplicate-id'])
def test_unusable_paid_reply_cannot_become_a_success_or_a_daily_limit(server, bad):
    def response(req):
        if bad == 'rpc-error':
            return httpx.Response(200, json={'jsonrpc': '2.0', 'id': req['id'],
                                             'error': {'code': -32000, 'message': LIMIT}})
        if bad == 'duplicate-id':
            payload = json.dumps(envelope(req, {'structuredContent': BODY})).replace('{', '{"id":999,', 1)
            return httpx.Response(200, headers={'Content-Type': 'application/json'}, text=payload)
        if bad == 'wrong-sse-id':
            body = json.dumps(envelope(req, {'structuredContent': BODY}) | {'id': 999})
            return httpx.Response(200, headers={'Content-Type': 'text/event-stream'},
                                  text=f'id: {req["id"]}\ndata: {body}\n\n')
        if bad == 'empty-sse':
            return httpx.Response(200, headers={'Content-Type': 'text/event-stream'}, text=': keep-alive\n\n')
        return httpx.Response(200, headers={'Content-Type': 'application/json' if bad == 'bad-json' else 'text/html'},
                              text=PRIVATE)
    server.overrides['tools/call'] = response
    with pytest.raises(wire.ProtocolError) as exc:
        wire.invoke(TOKEN, 'list_calendar', {}, server.reserve)
    assert PRIVATE not in str(exc.value) and LIMIT not in str(exc.value)
    assert server.events == START + ['reserve', 'tools/call']


@pytest.mark.parametrize('name,args', [('https://invalid.example/mcp', {}), (CODES, {'uri': 'other'})])
def test_rejects_unknown_operation_before_io(server, name, args):
    with pytest.raises(ValueError):
        wire.invoke(TOKEN, name, args, server.reserve)
    assert server.events == []


def test_invalid_credential_is_not_echoed_or_sent(server):
    with pytest.raises(ValueError) as exc:
        wire.invoke(TOKEN + '\r\n' + PRIVATE, 'list_flash', {}, server.reserve)
    assert PRIVATE not in str(exc.value) and TOKEN not in str(exc.value) and server.events == []


def test_missing_callback_cannot_dispatch_a_paid_call(server):
    with pytest.raises(ValueError):
        wire.invoke(TOKEN, 'list_calendar', {}, None)
    assert server.events == []
