"""Wire and loopback-boundary tests for the opt-in MCP stdio adapter.

Subprocess tests use a deterministic local HTTP bridge fixture, not a vendor
client. No Codex/Claude Code/Cursor/OpenClaw compatibility is claimed here.
"""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from braid_client.mcp_server import (LocalBridge, BridgeError, StdioServer,
                                     MODERN, LEGACY, MAX_MESSAGE, TOOLS)


def modern(method, ident=1, **params):
    return {'jsonrpc': '2.0', 'id': ident, 'method': method, 'params': {
        **params, '_meta': {'io.modelcontextprotocol/protocolVersion': MODERN,
                           'io.modelcontextprotocol/clientCapabilities': {}}}}


class FixtureBridge:
    def __init__(self):
        self.invocations = []
        self.revoked = False

    def allowed_tools(self):
        if self.revoked:
            raise BridgeError('Client permission denied or revoked.')
        return [TOOLS[0], TOOLS[2]]

    def invoke(self, name, arguments):
        if self.revoked or name not in {'discover_authorized', 'propose_note'}:
            raise BridgeError('Client permission denied or revoked.')
        self.invocations.append((name, arguments))
        if name == 'discover_authorized':
            return {'rigs': [], 'channels': []}
        return {'id': 'e' * 32, 'state': 'awaiting_approval'}


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.bridge = FixtureBridge()
        self.server = StdioServer(self.bridge)

    def test_modern_discovery_and_stateless_tools(self):
        first = self.server.handle(modern('server/discover'))['result']
        self.assertEqual(first['resultType'], 'complete')
        self.assertEqual(first['supportedVersions'], [MODERN, LEGACY])
        result = StdioServer(self.bridge).handle(modern('tools/list'))['result']
        self.assertEqual([t['name'] for t in result['tools']], ['discover_authorized', 'propose_note'])
        self.assertNotIn('resources', first['capabilities'])

    def test_modern_version_and_capabilities_are_required_every_time(self):
        self.server.handle(modern('server/discover'))
        missing = self.server.handle({'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'})
        self.assertEqual(missing['error']['code'], -32602)
        invalid = modern('tools/list')
        invalid['params']['_meta'].pop('io.modelcontextprotocol/clientCapabilities')
        self.assertEqual(self.server.handle(invalid)['error']['code'], -32602)
        invalid['params']['_meta']['io.modelcontextprotocol/protocolVersion'] = '2099-01-01'
        result = self.server.handle(invalid)
        self.assertEqual(result['error']['code'], -32022)
        self.assertEqual(result['error']['data']['supported'], [MODERN, LEGACY])

    def test_legacy_handshake_and_notification(self):
        request = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
            'protocolVersion': LEGACY, 'clientInfo': {'name': 'test-client', 'version': '1'}, 'capabilities': {}}}
        result = self.server.handle(request)['result']
        self.assertEqual(result['protocolVersion'], LEGACY)
        self.assertNotIn('resultType', result)
        call = {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}
        self.assertEqual(self.server.handle(call)['error']['code'], -32602)
        self.assertIsNone(self.server.handle({'jsonrpc': '2.0', 'method': 'notifications/initialized'}))
        self.assertEqual(len(self.server.handle(call)['result']['tools']), 2)
        self.assertEqual(self.server.handle(request)['error']['code'], -32600)

    def test_ungranted_tool_is_error_and_no_effect(self):
        result = self.server.handle(modern('tools/call', name='request_status', arguments={'request_id': 'a'*32}))
        self.assertTrue(result['result']['isError'])
        self.assertEqual(self.bridge.invocations, [])

    def test_only_granted_catalog_and_revocation_rechecked(self):
        self.assertEqual(len(self.server.handle(modern('tools/list'))['result']['tools']), 2)
        self.bridge.revoked = True
        self.assertIn('error', self.server.handle(modern('tools/list')))
        result = self.server.handle(modern('tools/call', name='discover_authorized', arguments={}))
        self.assertTrue(result['result']['isError'])
        self.assertEqual(self.bridge.invocations, [])

    def test_proposal_returns_review_state_without_delivery(self):
        result = self.server.handle(modern('tools/call', name='propose_note', arguments={
            'channel_id': 'c'*64, 'text': 'Please review this note.', 'request_key': 'note-01'}))['result']
        self.assertFalse(result['isError'])
        self.assertEqual(result['structuredContent']['state'], 'awaiting_approval')
        self.assertEqual(len(self.bridge.invocations), 1)
        self.assertNotIn('sent', result['structuredContent'])

    def test_no_dangerous_or_unknown_tool(self):
        for name in ['send', 'publish', 'execute', 'read_file', 'approve', 'revoke']:
            result = self.server.handle(modern('tools/call', name=name, arguments={}))
            self.assertEqual(result['error']['code'], -32602)
        self.assertEqual(self.bridge.invocations, [])

    def test_invalid_tool_arguments_have_no_effect(self):
        for args in [{'channel_id': 'x', 'text': 'a', 'request_key': 'one'},
                     {'channel_id': 'c'*64, 'text': 'x'*6001, 'request_key': 'one'},
                     {'channel_id': 'c'*64, 'text': 'okay', 'request_key': '../bad'},
                     {'channel_id': 'c'*64, 'text': 'okay', 'request_key': 'one', 'confirmed': True},
                     {'channel_id': 'c'*64, 'text': 42, 'request_key': 'one'}]:
            self.assertEqual(self.server.handle(modern('tools/call', name='propose_note', arguments=args))['error']['code'], -32602)
        self.assertEqual(self.bridge.invocations, [])

    def test_tool_call_notification_never_has_effect_or_response(self):
        message = modern('tools/call', name='propose_note', arguments={
            'channel_id': 'c'*64, 'text': 'No acknowledgement', 'request_key': 'one'})
        message.pop('id')
        self.assertIsNone(self.server.handle(message))
        self.assertEqual(self.bridge.invocations, [])

    def test_framing_invalid_json_duplicates_and_size_recovery(self):
        source = io.BytesIO(b'{invalid}\n' + b'{"jsonrpc":"2.0","id":1,"id":2}\n' +
                            b'x'*(MAX_MESSAGE+20) + b'\n' + json.dumps(modern('ping', ident=9)).encode() + b'\n')
        sink = io.BytesIO()
        self.server.run(source, sink)
        replies = [json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertEqual([r.get('error', {}).get('code') for r in replies[:3]], [-32700]*3)
        self.assertEqual(replies[3]['id'], 9)
        self.assertEqual(len(replies), 4)

    def test_rejects_batch_null_boolean_id_and_invalid_metadata(self):
        for value in [[], None, 1, {'jsonrpc': '2.0', 'id': None, 'method': 'ping'},
                      {'jsonrpc': '2.0', 'id': True, 'method': 'ping'},
                      {'jsonrpc': '2.0', 'id': {'x': 1}, 'method': 'ping'},
                      {'jsonrpc': '2.0', 'id': 1.25, 'method': 'ping'}]:
            reply = self.server.handle(value)
            self.assertEqual(reply['error']['code'], -32600)
            self.assertIsNone(reply['id'])
        message = modern('ping')
        message['params']['_meta'] = 'wrong'
        self.assertEqual(self.server.handle(message)['error']['code'], -32602)

    def test_cancellation_during_dispatch_suppresses_late_response(self):
        started, cancellation_read = threading.Event(), threading.Event()
        class SlowBridge(FixtureBridge):
            def invoke(self, name, arguments):
                started.set()
                if not cancellation_read.wait(3):
                    raise AssertionError('Reader stopped while a request was in flight.')
                return super().invoke(name, arguments)
        frames = [json.dumps(modern('tools/call', name='discover_authorized', arguments={})).encode()+b'\n',
                  json.dumps({'jsonrpc': '2.0', 'method': 'notifications/cancelled', 'params': {'requestId': 1}}).encode()+b'\n',
                  json.dumps(modern('ping', ident=2)).encode()+b'\n']
        class Source:
            position = 0
            def readline(self, maximum):
                if self.position == 1:
                    if not started.wait(3):
                        raise AssertionError('Call was not dispatched.')
                if self.position == 2:
                    # This read occurs after the prior cancellation was handled.
                    cancellation_read.set()
                if self.position >= len(frames):
                    return b''
                frame = frames[self.position]
                self.position += 1
                return frame
        sink = io.BytesIO()
        StdioServer(SlowBridge()).run(Source(), sink)
        replies = [json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertEqual([r['id'] for r in replies], [2])

    def test_cancellation_unknown_id_does_not_cancel_later_request(self):
        cancel = {'jsonrpc': '2.0', 'method': 'notifications/cancelled', 'params': {'requestId': 1}}
        source = io.BytesIO(json.dumps(cancel).encode()+b'\n'+json.dumps(modern('ping')).encode()+b'\n')
        sink = io.BytesIO()
        self.server.run(source, sink)
        self.assertEqual(json.loads(sink.getvalue())['id'], 1)


class OriginTests(unittest.TestCase):
    def test_restricts_origin_and_secret_format(self):
        for url in ['http://localhost:8750', 'https://127.0.0.1:8750', 'http://example.com:8750',
                    'http://192.168.0.1:8750', 'http://127.0.0.1', 'http://127.0.0.1:8750/path',
                    'http://user@127.0.0.1:8750', 'http://127.0.0.1:8750/?secret=yes']:
            with self.assertRaises(ValueError):
                LocalBridge(url, 's'*48)
        for token in ['', 'short', 's'*40+'\nInjected: yes']:
            with self.assertRaises(ValueError):
                LocalBridge('http://127.0.0.1:8750', token)
        self.assertEqual(LocalBridge('http://[::1]:8750', 's'*48).host, '::1')

    def test_actual_stdio_discovery_needs_no_listener(self):
        env = dict(os.environ, BRAID_MCP_URL='http://127.0.0.1:1', BRAID_MCP_TOKEN='s'*48)
        requests = [modern('server/discover'), modern('ping', ident=2),
                    {'jsonrpc': '2.0', 'method': 'notifications/initialized'}]
        process = subprocess.run([sys.executable, '-m', 'braid_client.mcp_server'], env=env,
                                 input=b''.join(json.dumps(m).encode()+b'\n' for m in requests),
                                 capture_output=True, timeout=5, cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(process.returncode, 0, process.stderr)
        replies = [json.loads(line) for line in process.stdout.splitlines()]
        self.assertEqual([r['id'] for r in replies], [1, 2])
        self.assertEqual(replies[0]['result']['supportedVersions'], [MODERN, LEGACY])
        self.assertEqual(process.stderr, b'')

    def test_missing_credential_starts_no_protocol(self):
        env = dict(os.environ, BRAID_MCP_URL='http://127.0.0.1:1')
        env.pop('BRAID_MCP_TOKEN', None)
        process = subprocess.run([sys.executable, '-m', 'braid_client.mcp_server'], env=env,
                                 input=b'', capture_output=True, timeout=5,
                                 cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(process.returncode, 2)
        self.assertEqual(process.stdout, b'')


class SubprocessTests(unittest.TestCase):
    def setUp(self):
        self.token = 'test-credential-' + 'a'*40
        self.requests = []
        parent = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                parent.requests.append((self.path, self.headers.get('Authorization')))
                if self.headers.get('Authorization') != 'Bearer '+parent.token:
                    self.send_response(403)
                    self.end_headers()
                    return
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                if self.path == '/api/mcp/tools':
                    result = {'tools': ['discover_authorized', 'propose_note']}
                elif self.path == '/api/mcp/invoke' and body.get('tool') == 'propose_note':
                    result = {'id': 'e'*32, 'state': 'awaiting_approval'}
                else:
                    result = {'rigs': [], 'channels': []}
                raw = json.dumps(result).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
        self.http = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()
        self.url = 'http://127.0.0.1:'+str(self.http.server_port)

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(3)

    def run_process(self, messages, token=None):
        env = dict(os.environ, BRAID_MCP_URL=self.url, BRAID_MCP_TOKEN=token or self.token,
                   HTTP_PROXY='http://unreachable.invalid:1', HTTPS_PROXY='http://unreachable.invalid:1')
        return subprocess.run([sys.executable, '-m', 'braid_client.mcp_server'],
                              input=b''.join(json.dumps(message).encode()+b'\n' for message in messages),
                              capture_output=True, timeout=15, env=env,
                              cwd=Path(__file__).resolve().parents[1])

    def test_real_stdio_modern_and_legacy_over_live_http(self):
        messages = [modern('server/discover'), modern('tools/list', ident=2),
                    modern('tools/call', ident=3, name='propose_note', arguments={
                        'channel_id': 'c'*64, 'text': 'Review this', 'request_key': 'stdio-test'}),
                    {'jsonrpc': '2.0', 'id': 4, 'method': 'initialize', 'params': {
                        'protocolVersion': LEGACY, 'capabilities': {}, 'clientInfo': {'name': 'test', 'version': '1'}}},
                    {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
                    {'jsonrpc': '2.0', 'id': 5, 'method': 'tools/list'}]
        result = self.run_process(messages)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b'')
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([r['id'] for r in replies], [1, 2, 3, 4, 5])
        self.assertEqual(replies[2]['result']['structuredContent']['state'], 'awaiting_approval')
        self.assertEqual(len(self.requests), 3)
        self.assertTrue(all(auth == 'Bearer '+self.token for _, auth in self.requests))
        self.assertNotIn(self.token.encode(), result.stdout+result.stderr)

    def test_denial_stays_local_and_does_not_reveal_secret(self):
        result = self.run_process([modern('tools/list')], token='unknown-credential-'+'b'*40)
        reply = json.loads(result.stdout)
        self.assertEqual(reply['error']['code'], 1001)
        self.assertNotIn('unknown-credential', result.stdout.decode()+result.stderr.decode())
        self.assertEqual([path for path, _ in self.requests], ['/api/mcp/tools'])

    def test_no_grant_fails_before_protocol_stdout(self):
        env = dict(os.environ, BRAID_MCP_URL=self.url)
        env.pop('BRAID_MCP_TOKEN', None)
        result = subprocess.run([sys.executable, '-m', 'braid_client.mcp_server'], env=env,
                                input=b'', capture_output=True, timeout=5,
                                cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b'')
        self.assertEqual(self.requests, [])


class DesktopIntegrationTests(unittest.TestCase):
    def test_real_desktop_mcp_proposal_review_rejection_and_revocation(self):
        from tempfile import TemporaryDirectory
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from braid_client.messenger import MessengerService
        from braid_client.messenger_http import MessengerHTTPServer, MessengerHandler
        with TemporaryDirectory() as folder:
            root = Path(folder)
            desk = MessengerService(Ed25519PrivateKey.generate(), root/'inbox', home=root/'profile')
            http = MessengerHTTPServer(('127.0.0.1', 0), MessengerHandler)
            http.messenger = desk
            thread = threading.Thread(target=http.serve_forever, daemon=True)
            thread.start()
            try:
                channel = desk.create_channel('MCP review fixture')
                grant = desk.approval_grant_client('Wire fixture', tools=['discover_authorized', 'propose_note', 'request_status'],
                                                   channels=[channel['id']], confirmed=True)
                env = dict(os.environ, BRAID_MCP_URL='http://127.0.0.1:'+str(http.server_port),
                           BRAID_MCP_TOKEN=grant['token'])
                messages = [modern('tools/list'), modern('tools/call', ident=2, name='propose_note', arguments={
                    'channel_id': channel['id'], 'text': 'Human review must precede any draft.', 'request_key': 'actual-desktop-01'})]
                process = subprocess.run([sys.executable, '-m', 'braid_client.mcp_server'],
                                         input=b''.join(json.dumps(m).encode()+b'\n' for m in messages),
                                         capture_output=True, timeout=15, env=env,
                                         cwd=Path(__file__).resolve().parents[1])
                self.assertEqual(process.returncode, 0, process.stderr)
                replies = [json.loads(line) for line in process.stdout.splitlines()]
                self.assertEqual([t['name'] for t in replies[0]['result']['tools']],
                                 ['discover_authorized', 'propose_note', 'request_status'])
                proposed = replies[1]['result']['structuredContent']
                self.assertEqual(proposed['state'], 'awaiting_approval')
                with desk._db() as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM c6_notes').fetchone()[0], 0)
                approved = desk.approval_review(proposed['id'], 'approve', confirmed=True)
                self.assertEqual(approved['state'], 'approved_draft')
                self.assertEqual(desk.get_note(approved['note_id'])['state'], 'draft')
                bridge = LocalBridge(env['BRAID_MCP_URL'], grant['token'])
                rejected = bridge.invoke('propose_note', {'channel_id': channel['id'], 'text': 'Reject this.', 'request_key': 'reject-01'})
                desk.approval_review(rejected['id'], 'reject', confirmed=True)
                with desk._db() as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM c6_notes').fetchone()[0], 1)
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM deliveries').fetchone()[0], 0)
                own = bridge.invoke('request_status', {'request_id': rejected['id']})
                self.assertEqual(own['state'], 'rejected')
                desk.approval_revoke_client(grant['client']['id'], confirmed=True)
                with self.assertRaises(BridgeError):
                    bridge.allowed_tools()
                self.assertNotIn(grant['token'].encode(), process.stdout+process.stderr)
            finally:
                http.shutdown()
                http.server_close()
                thread.join(3)


if __name__ == '__main__':
    unittest.main()
