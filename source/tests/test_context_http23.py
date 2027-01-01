"""Desktop HTTP -> saved plan -> actual compatible SSE endpoint acceptance.

All inference is a local fixture; this does not certify a physical model.
"""
import hashlib
import json
import threading
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from braid_client.channel_protocol import canonical
from tests.test_workspace20 import desktop


CHAT = '/api/messenger/chat'


@pytest.fixture
def capture_endpoint():
    captured = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers['Content-Length']))
            captured.append({'path': self.path, 'raw': raw,
                             'body': json.loads(raw),
                             'authorization': self.headers.get('Authorization')})
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            event = {'choices': [{'index': 0, 'delta': {'content': 'Fixture response 🧶.'},
                                  'finish_reason': 'stop'}]}
            self.wfile.write(('data: ' + json.dumps(event) + '\n\ndata: [DONE]\n\n').encode())
            self.wfile.flush()

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f'http://127.0.0.1:{server.server_port}/v1', captured
    server.shutdown()
    server.server_close()
    thread.join(3)


def configured(desktop, capture_endpoint):
    service, _, base, request = desktop
    endpoint, captured = capture_endpoint
    service.save_inference_settings({'default_backend': 'openai', 'model': 'context-fixture',
                                    'openai_base_url': endpoint,
                                    'openai_api_key': 'private-fixture-key'})
    channel = service.create_channel('HTTP context acceptance')
    thread = service.new_thread(channel['id'])
    data = {'thread': thread['id'], 'request_id': uuid.uuid4().hex,
            'question': 'Continue <script>literal</script> 日本語 🧶.',
            'model': 'context-fixture', 'backend': 'openai', 'use_shared': False,
            'stream': True, 'allow_suggestions': False, 'allow_automatic': False}
    headers = {'X-Braid-CSRF': service.csrf}
    return service, base, request, captured, channel, data, headers


def stream(base, data, csrf):
    request = urllib.request.Request(
        base + CHAT + '/stream', data=json.dumps(data).encode(),
        headers={'Content-Type': 'application/json', 'X-Braid-CSRF': csrf},
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        assert response.status == 200
        assert response.headers.get_content_type() == 'text/event-stream'
        raw = response.read().decode()
    events = []
    for block in raw.split('\n\n'):
        lines = block.splitlines()
        name = next((line[7:] for line in lines if line.startswith('event: ')), None)
        payload = next((line[6:] for line in lines if line.startswith('data: ')), None)
        if name and payload:
            events.append((name, json.loads(payload)))
    return events


def seed_history(service, channel, thread_id, count):
    scope = service.channel_scope(channel['id'], False)[1]
    payload = canonical({'scope_hash': hashlib.sha256(canonical(scope)).hexdigest(),
                         'result': {'response': 'Saved earlier answer.',
                                    'supplied_notes': [], 'supplied_memory_capsules': []}}).decode()
    identities = [f'{number + 1:032x}' for number in range(count)]
    with service._db() as db:
        db.executemany('INSERT INTO c6_turns VALUES (?,?,?,?,?,?)',
                       [(ident, thread_id, 'Saved earlier question.', 'done', 100.0, payload)
                        for ident in identities])
    return identities


def test_plan_inspection_and_wire_body_match_without_completion_during_plan(desktop, capture_endpoint):
    service, base, request, captured, _, data, headers = configured(desktop, capture_endpoint)
    status, plan = request(CHAT, {'action': 'plan', **data}, headers)
    assert status == 200 and plan['status'] == 'prepared'
    assert captured == []
    assert service.thread(data['thread'])['turns'] == []
    assert plan['context_manifest']['history']['omitted_turns'] == []
    assert plan['messages'][-1]['content'].endswith(data['question'])
    assert plan['outgoing_request']['body']['messages'] == plan['messages']
    assert 'private-fixture-key' not in json.dumps(plan)
    status, inspected = request(CHAT, {'action': 'request', 'request_id': data['request_id']}, headers)
    assert status == 200 and inspected == plan
    assert captured == []

    events = stream(base, {**data, 'plan_id': plan['plan_id']}, service.csrf)
    assert not [payload for name, payload in events if name == 'error']
    turn = next(payload['turn'] for name, payload in events if name == 'result')
    assert turn['state'] == 'done' and len(captured) == 1
    actual = captured[0]
    assert actual['path'] == '/v1/chat/completions'
    assert actual['authorization'] == 'Bearer private-fixture-key'
    assert actual['body'] == plan['outgoing_request']['body']
    assert actual['body']['messages'] == plan['messages']
    assert actual['raw'] == plan['outgoing_request']['body_json'].encode('utf-8')
    assert len(actual['raw']) == plan['outgoing_request']['body_utf8_bytes']
    assert hashlib.sha256(actual['raw']).hexdigest() == plan['outgoing_request']['body_sha256']
    assert turn['payload']['result']['exact_messages'] == plan['messages']
    status, saved = request(CHAT, {'action': 'request', 'request_id': data['request_id']}, headers)
    assert status == 200 and saved['status'] == 'completed'
    assert saved['messages'] == plan['messages']
    assert saved['context_manifest'] == plan['context_manifest']
    assert saved['outgoing_request'] == plan['outgoing_request']
    assert 'private-fixture-key' not in json.dumps(saved)


def test_http_omissions_require_acknowledged_exact_plan_before_inference(desktop, capture_endpoint):
    service, base, request, captured, channel, data, headers = configured(desktop, capture_endpoint)
    identities = seed_history(service, channel, data['thread'], 25)
    status, plan = request(CHAT, {'action': 'plan', **data}, headers)
    assert status == 200 and captured == []
    history = plan['context_manifest']['history']
    assert history['included_turn_ids'] == identities[1:]
    assert history['omitted_turns'][0]['id'] == identities[0]
    assert history['omitted_turns'][0]['reason'] == 'turn_limit'
    assert history['omitted_turns'][0]['explanation']

    denied = stream(base, {**data, 'plan_id': plan['plan_id']}, service.csrf)
    assert any('Review context' in payload['error'] for name, payload in denied if name == 'error')
    assert not any(name == 'result' for name, _ in denied)
    assert captured == [] and len(service.thread(data['thread'])['turns']) == 25
    assert request(CHAT, {'action': 'request', 'request_id': data['request_id']}, headers)[1]['status'] == 'prepared'

    approved = stream(base, {**data, 'plan_id': plan['plan_id'],
                             'acknowledge_omissions': True}, service.csrf)
    turn = next(payload['turn'] for name, payload in approved if name == 'result')
    assert turn['payload']['context_manifest']['history'] == history
    assert len(captured) == 1 and captured[0]['body']['messages'] == plan['messages']
    assert len(service.thread(data['thread'])['turns']) == 26


def test_http_transcript_pages_cover_more_than_100_with_stable_snapshot(desktop, capture_endpoint):
    service, _, request, captured, channel, data, headers = configured(desktop, capture_endpoint)
    identities = seed_history(service, channel, data['thread'], 205)
    status, page = request(CHAT, {'action': 'view', 'thread': data['thread'], 'limit': 100}, headers)
    assert status == 200 and page['pagination']['total'] == 205
    assert len(page['turns']) == 100 and page['pagination']['has_more']
    gathered = [turn['id'] for turn in page['turns']]
    # A later append cannot shift or duplicate pages from the original snapshot.
    with service._db() as db:
        db.execute('INSERT INTO c6_turns VALUES (?,?,?,?,?,?)',
                   (uuid.uuid4().hex, data['thread'], 'New append.', 'done', 100.0, '{}'))
    while page['pagination']['has_more']:
        status, page = request(CHAT, {'action': 'view', 'thread': data['thread'], 'limit': 100,
                                     'before': page['pagination']['next_before']}, headers)
        assert status == 200 and page['pagination']['total'] == 205
        assert len(page['turns']) <= 100
        gathered = [turn['id'] for turn in page['turns']] + gathered
    assert gathered == identities and len(set(gathered)) == 205
    assert captured == []
    assert request(CHAT, {'action': 'view', 'thread': data['thread'], 'limit': 101}, headers)[0] == 400
    assert request(CHAT, {'action': 'view', 'thread': data['thread'], 'before': 'bad-cursor'}, headers)[0] == 400


@pytest.mark.parametrize('action', ['plan', 'request', 'view'])
def test_context_http_actions_require_human_browser_capability(desktop, capture_endpoint, action):
    service, _, request, captured, channel, data, headers = configured(desktop, capture_endpoint)
    grant = service.approval_grant_client('MCP fixture', tools=['discover_authorized'],
                                          channels=[channel['id']], confirmed=True)
    payload = {**data, 'action': action}
    assert request(CHAT, payload)[0] == 403
    assert request(CHAT, payload, {'X-Braid-CSRF': 'wrong-capability'})[0] == 403
    assert request(CHAT, payload, {**headers, 'Origin': 'https://other.example'})[0] == 403
    assert request(CHAT, payload, {**headers, 'Sec-Fetch-Site': 'cross-site'})[0] == 403
    assert request(CHAT, payload, {'Authorization': 'Bearer ' + grant['token']})[0] == 403
    assert captured == [] and service.thread(data['thread'])['turns'] == []
    with service._db() as db:
        assert db.execute('SELECT COUNT(*) FROM c23_chat_plans').fetchone()[0] == 0


def test_legacy_http_inspection_reports_unavailable_without_guessing_messages(desktop, capture_endpoint):
    service, _, request, captured, channel, data, headers = configured(desktop, capture_endpoint)
    ident = seed_history(service, channel, data['thread'], 1)[0]
    status, record = request(CHAT, {'action': 'request', 'request_id': ident}, headers)
    assert status == 200 and record['available'] is False
    assert 'cannot reconstruct' in record['explanation']
    assert 'messages' not in record and 'outgoing_request' not in record
    assert captured == []
