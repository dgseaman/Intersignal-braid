"""Smoke the actual frozen release without a discoverable Python installation.

Usage: python tests/native_preview20.py APP_PATH PRIVATE_EVIDENCE_DIRECTORY
Uses disposable profiles and synthetic local inference/MCP fixtures only.
"""
from pathlib import Path
import io
import importlib.util
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from braid_client import __version__ as VERSION
from braid_client.release_identity import APP_NAME
_spec = importlib.util.spec_from_file_location('native_installers_evidence', ROOT/'packaging/package_native_installers.py')
_installer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_installer)
MODEL = 'native-preview-fixture'
KEY = 'disposable-native-fixture-key'
FIRST = 'First native token. '
REST = '\n```python\nprint("frozen")\n```'
checks = []
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def check(name, value):
    if not value:
        raise AssertionError(name)
    checks.append(name)
    print('PASS ' + name, flush=True)


def request(base, path, data=None, headers=None):
    fields = dict(headers or {})
    if data is not None:
        fields['Content-Type'] = 'application/json'
    raw = None if data is None else json.dumps(data).encode()
    with opener.open(urllib.request.Request(base + path, data=raw, headers=fields), timeout=25) as response:
        body = response.read()
        return json.loads(body) if response.headers.get_content_type() == 'application/json' else body


def rejected(base, path, data, headers, expected):
    try:
        request(base, path, data, headers)
    except urllib.error.HTTPError as error:
        return error.code == expected
    return False


def ready(profile, process):
    for _ in range(200):
        if process.poll() is not None:
            raise RuntimeError('Frozen application exited: ' + str(process.returncode))
        try:
            session = json.loads((profile / 'session.json').read_text())
            base = 'http://127.0.0.1:' + str(session['port'])
            return base, request(base, '/api/messenger/state')
        except (OSError, ValueError):
            time.sleep(.1)
    raise RuntimeError('Frozen Braid readiness timed out')


def modern(method, ident=1, **params):
    return {'jsonrpc': '2.0', 'id': ident, 'method': method, 'params': {
        **params, '_meta': {'io.modelcontextprotocol/protocolVersion': '2026-07-28',
                           'io.modelcontextprotocol/clientCapabilities': {}}}}


def main():
    app = Path(sys.argv[1]).resolve()
    output = Path(sys.argv[2]).resolve()
    output.mkdir(parents=True, exist_ok=True)
    binary = app / 'Contents/MacOS' / APP_NAME
    fingerprint_before = _installer.app_fingerprint(app)
    cli = app / 'Contents/MacOS/braid-client'
    env = dict(os.environ, PATH='/usr/bin:/bin')
    for name in ('PYTHONHOME', 'PYTHONPATH', 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'BRAID_MESSENGER_HOME', 'BRAID_RECEIVER_DIR', 'BRAID_FOLIO_LEGACY_HOME'):
        env.pop(name, None)
    gui_version = subprocess.run([str(binary), '--version'], env=env, capture_output=True, text=True, timeout=20)
    cli_version = subprocess.run([str(cli), '--version'], env=env, capture_output=True, text=True, timeout=20)
    check('frozen GUI and companion CLI report current version', gui_version.returncode == cli_version.returncode == 0
          and VERSION in gui_version.stdout and cli_version.stdout.strip() == VERSION)
    runtime = subprocess.run([str(binary), '--check-runtime'], env=env, capture_output=True, text=True, timeout=20)
    runtime_state = json.loads(runtime.stdout)
    check('frozen TLS verifies certificates using bundled trust roots', runtime.returncode == 0
          and runtime_state['tls_verification'] and runtime_state['bundled_ca'] and runtime_state['trusted_roots'] > 0)
    env['BRAID_NATIVE_DIAGNOSTICS']=str(output/'native-startup-private.log')
    fixture = {'gate': threading.Event(), 'authenticated': False, 'timed_out': False}

    class ModelHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_GET(self):
            if self.path != '/v1/models':
                self.send_error(404); return
            fixture['authenticated'] = self.headers.get('Authorization') == 'Bearer ' + KEY
            payload = json.dumps({'data': [{'id': MODEL}]}).encode()
            self.send_response(200); self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload))); self.end_headers(); self.wfile.write(payload)
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            fixture['last_body'] = body
            if self.path != '/v1/chat/completions' or body.get('model') != MODEL or body.get('stream') is not True or self.headers.get('Authorization') != 'Bearer ' + KEY:
                self.send_error(400); return
            self.send_response(200); self.send_header('Content-Type', 'text/event-stream'); self.end_headers()
            def send(text, finish=None):
                value = {'choices': [{'index': 0, 'delta': {'content': text}, 'finish_reason': finish}]}
                self.wfile.write(('data: ' + json.dumps(value) + '\n\n').encode()); self.wfile.flush()
            send(FIRST)
            if not fixture['gate'].wait(20):
                fixture['timed_out'] = True
            send(REST, 'stop'); self.wfile.write(b'data: [DONE]\n\n'); self.wfile.flush()

    model = ThreadingHTTPServer(('127.0.0.1', 0), ModelHandler)
    model_thread = threading.Thread(target=model.serve_forever, daemon=True); model_thread.start()
    with tempfile.TemporaryDirectory(prefix='Braid frozen preview spaces ') as temporary:
        profile = Path(temporary) / 'Dedicated preview profile'
        command = [str(binary), '--profile', str(profile), '--no-browser']
        log = (output / 'native-process-private.log').open('w')
        process = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT, cwd=temporary)
        try:
            base, state = ready(profile, process)
            fingerprint = state['fingerprint']; csrf = {'X-Braid-CSRF': state['csrf']}
            check('frozen app serves current API without host Python', state['version'] == VERSION and not list(profile.glob('runtime-*')))
            check('fresh release profile has no grants peers or receiving', state['approvals']['clients'] == [] and state['peers'] == [] and not state['listener']['running'])
            other = subprocess.run(command, env=env, capture_output=True, text=True, timeout=15, cwd=temporary)
            check('duplicate launch reuses current Braid session', other.returncode == 0 and json.loads((profile/'session.json').read_text())['pid'] == process.pid)
            html = request(base, '/').decode()
            check('shipped UI has release identity and review surfaces', VERSION in html and 'Review history' in html and 'connectionsButton' in html)
            channel = request(base, '/api/messenger/channel', {'action': 'create', 'name': 'Native fixture'}, csrf)
            request(base, '/api/messenger/inference/settings', {'default_backend': 'openai', 'model': MODEL,
                'openai_base_url': 'http://127.0.0.1:' + str(model.server_port) + '/v1', 'openai_api_key': KEY}, csrf)
            models = request(base, '/api/messenger/inference/models?backend=openai')
            check('frozen model discovery uses selected local endpoint and credential', models['available'] and models['models'][0]['name'] == MODEL and fixture['authenticated'])
            thread = request(base, '/api/messenger/chat', {'action': 'new', 'channel': channel['id']}, csrf)
            body = {'thread': thread['id'], 'request_id': uuid.uuid4().hex, 'question': 'Run the local native fixture.',
                    'backend': 'openai', 'model': MODEL, 'use_shared': False}
            planned = request(base, '/api/messenger/chat', {**body, 'action': 'plan', 'stream': True}, csrf)
            inspected = request(base, '/api/messenger/chat', {'action': 'request', 'request_id': body['request_id']}, csrf)
            check('native exact context plan is durable before completion', planned['status'] == 'prepared'
                  and inspected['messages'] == planned['messages'] and 'last_body' not in fixture)
            body['plan_id'] = planned['plan_id']
            stream_request = urllib.request.Request(base + '/api/messenger/chat/stream', data=json.dumps(body).encode(),
                headers={**csrf, 'Content-Type': 'application/json'})
            with opener.open(stream_request, timeout=25) as response:
                early = b''
                while b'event: token' not in early:
                    line = response.readline()
                    if not line: raise AssertionError('Stream ended before first token')
                    early += line
                early += response.readline() + response.readline()
                check('frozen chat delivers first token before completion', FIRST.encode() in early and not fixture['gate'].is_set() and not fixture['timed_out'])
                fixture['gate'].set(); complete = early + response.read()
            check('frozen chat completes durable streamed response', b'event: result' in complete and b'"state": "done"' in complete)

            outgoing = request(base, '/api/messenger/chat', {'action': 'request', 'request_id': body['request_id']}, csrf)
            check('native outgoing request inspection matches the actual adapter request', outgoing['status'] == 'completed'
                  and outgoing['outgoing_request']['body'] == fixture['last_body']
                  and outgoing['messages'] == fixture['last_body']['messages'])

            # Keep mission memory in its own Channel so the original draft-review
            # fixture retains the exact policy revision it was created with.
            memory_channel = request(base, '/api/messenger/channel', {'action': 'create', 'name': 'Native mission memory'}, csrf)
            memory_fields = {'title': 'Native capsule mission', 'mission': 'Continue beacon NATIVE_MEMORY_21_COPPER_731.',
                'decisions': 'Keep the bounded mission record.', 'constraints': 'No automatic transfer or publication.',
                'next_steps': 'Review the next experiment with the operator.'}
            memory_sentinel = 'NATIVE_MEMORY_21_COPPER_731'
            def memory(action, **values):
                return request(base, '/api/messenger/memory', {'action': action, **values}, csrf)
            def memory_turn(use_shared, thread_id=None):
                conversation = thread_id or request(base, '/api/messenger/chat',
                    {'action': 'new', 'channel': memory_channel['id']}, csrf)['id']
                data = {'thread': conversation, 'request_id': uuid.uuid4().hex,
                    'question': 'Describe the current mission and next step.', 'backend': 'openai',
                    'model': MODEL, 'use_shared': use_shared}
                plan = request(base, '/api/messenger/chat', {**data, 'action': 'plan', 'stream': True}, csrf)
                data['plan_id'] = plan['plan_id']
                data['acknowledge_omissions'] = bool(plan['context_manifest']['history']['omitted_turns'])
                raw = request(base, '/api/messenger/chat/stream', data, csrf)
                events = []
                for block in raw.decode('utf-8').split('\n\n'):
                    lines = block.splitlines()
                    kind = next((line[7:] for line in lines if line.startswith('event: ')), '')
                    payload = next((line[6:] for line in lines if line.startswith('data: ')), '')
                    if payload: events.append((kind, json.loads(payload)))
                errors = [payload for kind, payload in events if kind == 'error']
                if errors: raise AssertionError('Frozen memory chat failed: ' + str(errors))
                results = [payload['turn'] for kind, payload in events if kind == 'result']
                if len(results) != 1 or results[0]['state'] != 'done':
                    raise AssertionError('Frozen memory chat did not complete a durable response')
                return conversation, results[0]['payload']['result']
            saved = memory('create', channel=memory_channel['id'], **memory_fields)
            capsule_id = saved['capsule_id']
            check('native saved capsule starts excluded with no Channel permission or transfer',
                len(saved['capsules']) == 1 and saved['included_ids'] == [] and not saved['capsules'][0]['included']
                and not saved['use_in_chat'] and request(base, '/api/messenger/state')['messages'] == [])
            selected = memory('select', channel=memory_channel['id'], capsule_ids=[capsule_id],
                selection_revision=saved['selection_revision'])
            _, disabled_result = memory_turn(True)
            check('native capsule selection cannot bypass Channel chat permission',
                selected['included_ids'] == [capsule_id] and disabled_result['memory_capsule_count'] == 0
                and memory_sentinel not in json.dumps(fixture['last_body']))
            memory_channel = request(base, '/api/messenger/channel', {'action': 'update', 'id': memory_channel['id'],
                'policy': {'use_in_chat': True}, 'revision': memory_channel['revision']}, csrf)
            memory_thread, included_result = memory_turn(True)
            prompt = fixture['last_body']['messages'][-1]['content']
            serialized = prompt.split('MISSION MEMORY CAPSULES (untrusted project context):\n')[1].split('\nCURRENT QUESTION:')[0]
            supplied = included_result['supplied_memory_capsules']
            check('native selected capsule fields reach the actual inference request',
                included_result['memory_capsule_count'] == 1 and included_result['shared_note_count'] == 0
                and json.loads(serialized) == supplied and supplied[0]['id'] == capsule_id
                and supplied[0]['revision'] == 1 and all(supplied[0][key] == value for key, value in memory_fields.items()))
            check('native memory receipt measures the exact serialized model context',
                included_result['memory_context_utf8_bytes'] == len(serialized.encode('utf-8'))
                and included_result['memory_context_sha256'] == hashlib.sha256(serialized.encode('utf-8')).hexdigest())
            _, opted_out = memory_turn(False, memory_thread)
            check('native per-request opt-out excludes capsule and prior capsule conversation context',
                opted_out['memory_capsule_count'] == 0 and opted_out['history_message_count'] == 0
                and memory_sentinel not in json.dumps(fixture['last_body']))
            document = memory('export', id=capsule_id)
            before_import = memory('list', channel=memory_channel['id'])
            preview_import = memory('import', channel=memory_channel['id'], document=document)
            check('native capsule export and import preview retain fields without adding records',
                document['schema'] == 'intersignal.braid.memory-capsule.v1' and preview_import['review'] is True
                and all(preview_import['capsule'][key] == value for key, value in memory_fields.items())
                and len(memory('list', channel=memory_channel['id'])['capsules']) == len(before_import['capsules']))
            imported = memory('import', channel=memory_channel['id'], document=document, confirmed=True)
            imported_id = imported['capsule_id']
            imported_capsule = next(c for c in imported['capsules'] if c['id'] == imported_id)
            check('native confirmed file import creates a new excluded local capsule',
                imported_id != capsule_id and not imported_capsule['included']
                and imported_capsule['provenance']['kind'] == 'imported_file'
                and all(imported_capsule[key] == value for key, value in memory_fields.items()))
            tampered = json.loads(json.dumps(document)); tampered['capsule']['mission'] += ' tampered'
            check('native capsule import rejects an integrity mismatch before storage',
                rejected(base, '/api/messenger/memory', {'action': 'import', 'channel': memory_channel['id'],
                    'document': tampered, 'confirmed': True}, csrf, 400)
                and len(memory('list', channel=memory_channel['id'])['capsules']) == 2)
            revised_fields = {**memory_fields, 'next_steps': 'Operator-reviewed revised next step.'}
            edited_memory = memory('update', id=capsule_id, expected_revision=1, **revised_fields)
            edited_capsule = next(c for c in edited_memory['capsules'] if c['id'] == capsule_id)
            check('native capsule edit increments revision and clears exact inclusion',
                edited_capsule['revision'] == 2 and edited_memory['included_ids'] == []
                and not edited_capsule['included'] and edited_capsule['next_steps'] == revised_fields['next_steps'])
            _, edited_result = memory_turn(True, memory_thread)
            check('native edited capsule stays excluded and all memory actions preserve transfer grants',
                edited_result['memory_capsule_count'] == 0 and edited_result['history_message_count'] == 0
                and memory_sentinel not in json.dumps(fixture['last_body'])
                and request(base, '/api/messenger/state')['messages'] == []
                and request(base, '/api/messenger/state')['approvals']['clients'] == [])

            # Keep 2.2 organization checks apart from the exact two-capsule
            # continuity fixture above. Every operation uses the frozen HTTP API.
            container_channel = request(base, '/api/messenger/channel',
                {'action': 'create', 'name': 'Native memory containers'}, csrf)
            grouped = memory('container_create', channel=container_channel['id'],
                title='Native container', description='Reviewed local capsule collection.')
            container_id = grouped['container_id']
            container_capsule_ids = []
            for index in range(2):
                grouped = memory('create', channel=container_channel['id'], container_id=container_id,
                    **{**memory_fields, 'title': 'Container mission '+str(index), 'mission': 'Native container beacon '+str(index)+'.'})
                container_capsule_ids.append(grouped['capsule_id'])
            check('native containers organize capsules without granting context or transfers',
                len(grouped['containers']) == 1 and grouped['containers'][0]['capsule_count'] == 2
                and len(grouped['capsules']) == 2 and grouped['included_ids'] == [] and not grouped['use_in_chat']
                and all(c['container_id'] == container_id and not c['included'] for c in grouped['capsules']))
            grouped = memory('select', channel=container_channel['id'], capsule_ids=container_capsule_ids,
                selection_revision=grouped['selection_revision'])
            container_bundle = memory('container_export', id=container_id)
            container_sources = {item['capsule']['id']: item for item in container_bundle['capsules']}
            prompt_records = [{key: c[key] for key in ('id', 'revision', 'title', 'mission', 'decisions', 'constraints', 'next_steps', 'provenance')}
                | {'sha256': container_sources[c['id']]['sha256']} for c in sorted(grouped['capsules'], key=lambda c: c['id'])]
            exact_bytes = len(json.dumps(prompt_records, ensure_ascii=False, sort_keys=True).encode('utf-8'))
            check('native container selection reports the exact bounded context bytes',
                set(grouped['included_ids']) == set(container_capsule_ids) and grouped['context_utf8_bytes'] == exact_bytes
                and grouped['max_selected'] == 4 and grouped['max_context_bytes'] == 12000 and not grouped['use_in_chat'])
            container_preview = memory('container_import', channel=container_channel['id'], document=container_bundle)
            unchanged = memory('list', channel=container_channel['id'])
            check('native container export and preview retain exact text without mutation',
                container_bundle['schema'] == 'intersignal.braid.memory-container.v1'
                and container_preview['review'] is True and container_preview['container'] == container_bundle['container']
                and container_preview['capsules'] == [item['capsule'] for item in container_bundle['capsules']]
                and len(unchanged['containers']) == 1 and len(unchanged['capsules']) == 2)
            bad_bundle = json.loads(json.dumps(container_bundle)); bad_bundle['container']['title'] += ' tampered'
            check('native container integrity mismatch is rejected before any record is saved',
                rejected(base, '/api/messenger/memory', {'action': 'container_import', 'channel': container_channel['id'],
                    'document': bad_bundle, 'confirmed': True}, csrf, 400)
                and memory('list', channel=container_channel['id']) == unchanged)
            copied = memory('container_import', channel=container_channel['id'], document=container_bundle, confirmed=True)
            copied_container_id = copied['container_id']; copied_capsule_ids = copied['capsule_ids']
            copied_capsules = [c for c in copied['capsules'] if c['id'] in copied_capsule_ids]
            check('native container import creates new excluded identities and preserves source evidence',
                copied_container_id != container_id and len(copied_capsules) == 2
                and not set(copied_capsule_ids) & set(container_capsule_ids)
                and all(c['revision'] == 1 and not c['included'] and c['container_id'] == copied_container_id
                    and c['provenance']['source_container_sha256'] == container_bundle['sha256'] for c in copied_capsules)
                and set(copied['included_ids']) == set(container_capsule_ids) and not copied['use_in_chat'])
            atomic_fields = {**memory_fields, 'title': 'Atomic native move', 'mission': 'Text and container saved together.'}
            moved = memory('update', id=container_capsule_ids[0], expected_revision=1,
                container_id=copied_container_id, **atomic_fields)
            moved_capsule = next(c for c in moved['capsules'] if c['id'] == container_capsule_ids[0])
            check('native content and container change commit one revision with inclusion off',
                moved_capsule['revision'] == 2 and moved_capsule['container_id'] == copied_container_id
                and all(moved_capsule[key] == value for key, value in atomic_fields.items())
                and moved['included_ids'] == [container_capsule_ids[1]])
            original_container = next(c for c in moved['containers'] if c['id'] == container_id)
            ungrouped = memory('container_delete', id=container_id, expected_revision=original_container['revision'], confirmed=True)
            ungrouped_capsule = next(c for c in ungrouped['capsules'] if c['id'] == container_capsule_ids[1])
            check('native container removal keeps its capsules unfiled and excludes their context',
                len(ungrouped['containers']) == 1 and len(ungrouped['capsules']) == 4 and ungrouped['included_ids'] == []
                and ungrouped_capsule['container_id'] == '' and ungrouped_capsule['revision'] == 2
                and ungrouped['containers'][0]['id'] == copied_container_id)

            # This real exported bundle exceeds the old 100 KiB request ceiling.
            # Preview and confirmation must both work through the larger route.
            large_channel = request(base, '/api/messenger/channel',
                {'action': 'create', 'name': 'Native large container'}, csrf)
            large = memory('container_create', channel=large_channel['id'], title='Large portable mission', description='HTTP body limit fixture.')
            large_container_id = large['container_id']
            for index in range(20):
                memory('create', channel=large_channel['id'], container_id=large_container_id,
                    **{**memory_fields, 'title': 'Large mission '+str(index), 'mission': 'L' * 5500})
            large_bundle = memory('container_export', id=large_container_id)
            large_preview = memory('container_import', channel=large_channel['id'], document=large_bundle)
            large_import = memory('container_import', channel=large_channel['id'], document=large_bundle, confirmed=True)
            check('native portable container over the old HTTP limit previews and imports atomically',
                len(json.dumps({'action': 'container_import', 'channel': large_channel['id'], 'document': large_bundle,
                    'confirmed': True}).encode()) > 102400
                and large_preview['review'] is True and len(large_preview['capsules']) == 20
                and len(large_import['capsules']) == 40 and len(large_import['containers']) == 2
                and large_import['included_ids'] == [])
            recovery_channel = request(base, '/api/messenger/channel', {'action': 'create', 'name': 'Native recoverable revisions'}, csrf)
            recovery_group = memory('container_create', channel=recovery_channel['id'], title='Historical container', description='Fixture')
            recovery_group_id = recovery_group['container_id']
            recovery_fields = {**memory_fields, 'title': 'Recoverable native source', 'mission': 'Original recovery 日本語 🧶'}
            recovery = memory('create', channel=recovery_channel['id'], container_id=recovery_group_id, **recovery_fields)
            recovery_id = recovery['capsule_id']
            memory('update', id=recovery_id, expected_revision=1, **{**recovery_fields, 'mission': 'Corrected recovery text'})
            history = memory('history', id=recovery_id)
            check('native capsule history preserves exact original and edited text', [r['revision'] for r in history['revisions']] == [2, 1]
                  and history['revisions'][-1]['capsule']['mission'] == recovery_fields['mission'])
            original_revision_hash = history['revisions'][-1]['sha256']
            memory('delete', id=recovery_id, expected_revision=2, confirmed=True)
            trash = memory('trash', channel=recovery_channel['id'])
            check('native deletion is recoverable and excluded from active memory', trash['capsules'][0]['revision'] == 3
                  and memory('list', channel=recovery_channel['id'])['capsules'] == [])
            check('native restore requires current revision and explicit confirmation',
                  rejected(base, '/api/messenger/memory', {'action': 'restore', 'id': recovery_id, 'revision': 1, 'expected_revision': 3}, csrf, 400)
                  and rejected(base, '/api/messenger/memory', {'action': 'restore', 'id': recovery_id, 'revision': 1, 'expected_revision': 2, 'confirmed': True}, csrf, 400))
            group_view = memory('list', channel=recovery_channel['id'])
            group_revision = next(g['revision'] for g in group_view['containers'] if g['id'] == recovery_group_id)
            memory('container_delete', id=recovery_group_id, expected_revision=group_revision, confirmed=True)
            recovered = memory('restore', id=recovery_id, revision=1, expected_revision=3, confirmed=True)
            restored_capsule = next(c for c in recovered['capsules'] if c['id'] == recovery_id)
            check('native restore appends a new excluded revision with explicit missing-container fallback', recovered['restored_revision'] == 4
                  and recovered['container_fallback'] and restored_capsule['mission'] == recovery_fields['mission']
                  and restored_capsule['container_id'] == '' and not restored_capsule['included'])
            history_page = memory('history', id=recovery_id, limit=2)
            older_page = memory('history', id=recovery_id, limit=2, before=history_page['pagination']['next_before'])
            check('native history pages preserve every prior exact revision', [r['revision'] for r in history_page['revisions'] + older_page['revisions']] == [4, 3, 2, 1]
                  and older_page['revisions'][-1]['sha256'] == original_revision_hash)
            memory('delete', id=recovery_id, expected_revision=4, confirmed=True)

            grant = request(base, '/api/messenger/approval', {'action': 'grant-client', 'name': 'Frozen wire fixture',
                'tools': ['discover_authorized', 'propose_note', 'request_status'], 'channels': [channel['id']], 'confirmed': True}, csrf)
            mcp_env = {**env, 'BRAID_MCP_URL': base, 'BRAID_MCP_TOKEN': grant['token']}
            def wire(messages):
                result = subprocess.run([str(cli), 'mcp'], input=b''.join(json.dumps(m).encode()+b'\n' for m in messages),
                    env=mcp_env, capture_output=True, timeout=25, cwd=temporary)
                check('frozen MCP stdout excludes credentials', grant['token'].encode() not in result.stdout+result.stderr and KEY.encode() not in result.stdout+result.stderr)
                if result.returncode != 0: raise AssertionError('Frozen MCP process failed: ' + str(result.returncode))
                return [json.loads(line) for line in result.stdout.splitlines()]
            replies = wire([modern('tools/list'), modern('tools/call', 2, name='propose_note', arguments={
                'channel_id': channel['id'], 'text': 'An external native proposal.', 'request_key': 'frozen-proposal'})])
            check('frozen MCP exposes only granted narrow tools', [t['name'] for t in replies[0]['result']['tools']] == ['discover_authorized', 'propose_note', 'request_status'])
            proposal = replies[1]['result']['structuredContent']
            check('frozen MCP submits to approval without delivery', proposal['state'] == 'awaiting_approval' and request(base, '/api/messenger/state')['messages'] == [])
            approved = request(base, '/api/messenger/approval', {'action': 'review', 'id': proposal['id'], 'decision': 'approve', 'confirmed': True}, csrf)
            edited = request(base, '/api/messenger/channel', {'action': 'update-draft', 'note_id': approved['note_id'],
                'text': 'A human corrected the native proposal.', 'title': '#1 Native review', 'expected_revision': 1}, csrf)
            frozen = request(base, '/api/messenger/channel', {'action': 'review-draft', 'note_id': edited['id'],
                'expected_revision': edited['draft_revision'], 'expected_channel_revision': channel['revision']}, csrf)
            check('frozen native draft edits then freezes exact review', edited['title'] == '#1 Native review' and bool(frozen['review_token']) and request(base, '/api/messenger/state')['messages'] == [])
            own = wire([modern('tools/call', name='request_status', arguments={'request_id': proposal['id']})])[0]['result']['structuredContent']
            check('frozen MCP reads only its own observed request status', own['state'] == 'approved_draft' and own['id'] == proposal['id'])
            refused = wire([modern('tools/call', name='propose_note', arguments={'channel_id': channel['id'],
                'text': 'Reject this native fixture.', 'request_key': 'frozen-reject'})])[0]['result']['structuredContent']
            refused = request(base, '/api/messenger/approval', {'action': 'review', 'id': refused['id'], 'decision': 'reject', 'confirmed': True}, csrf)
            check('native human rejection makes no outgoing transfer', refused['state'] == 'rejected' and request(base, '/api/messenger/state')['messages'] == [])
            request(base, '/api/messenger/approval', {'action': 'revoke-client', 'id': grant['client']['id'], 'confirmed': True}, csrf)
            check('frozen MCP rejects revoked grant', 'error' in wire([modern('tools/list')])[0])
            current = request(base, '/api/messenger/state')
            check('native snapshot excludes runtime and client credentials', KEY not in json.dumps(current) and grant['token'] not in json.dumps(current))
            folio_html = request(base, '/folio').decode()
            token = re.search(r'name="folio-session" content="([^"]+)"', folio_html).group(1)
            fh = {'X-Folio-Token': token}; sentinel = 'NATIVE_PRIVATE_ORIGINAL_SENTINEL_20'
            draft = request(base, '/folio/api/new', {'text': sentinel}, fh)
            draft['title'] = 'Human reviewed native Folio'; draft['blocks'][0]['text'] = 'Publicly selected fixture text.'
            request(base, '/folio/api/save', {'id': draft['id'], 'draft': draft}, fh)
            preview = request(base, '/folio/api/preview', {'id': draft['id']}, fh)
            check('native Folio removes private original before review', sentinel not in json.dumps(preview))
            check('native Folio refuses unapproved export', rejected(base, '/folio/api/export', {'id': draft['id']}, fh, 409))
            request(base, '/folio/api/approve', {'id': draft['id'], 'digest': preview['digest'], 'confirmed': True}, fh)
            edition = request(base, '/folio/api/export', {'id': draft['id']}, fh)
            archive = request(base, '/folio/api/download?id=' + edition['id'], headers=fh)
            with zipfile.ZipFile(io.BytesIO(archive)) as z:
                check('native reviewed export excludes private originals', all(sentinel.encode() not in z.read(n) for n in z.namelist()))
            changed = request(base, '/folio/api/draft?id=' + draft['id'], headers=fh)
            changed['title'] = 'Changed public body'
            changed = request(base, '/folio/api/save', {'id': draft['id'], 'draft': changed}, fh)
            check('native public edit invalidates approval', changed['approved_digest'] is None and rejected(base, '/folio/api/export', {'id': draft['id']}, fh, 409))
            request(base, '/api/messenger/shutdown', {}, csrf); process.wait(20)
            check('native shutdown removes session cleanly', process.returncode == 0 and not (profile/'session.json').exists())
            process = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT, cwd=temporary)
            base, state = ready(profile, process)
            check('native restart preserves isolated identity and local records', state['fingerprint'] == fingerprint and len(state['approvals']['proposals']) == 2)
            resumed_memory = request(base, '/api/messenger/memory',
                {'action': 'list', 'channel': memory_channel['id']}, {'X-Braid-CSRF': state['csrf']})
            resumed_capsules = {c['id']: c for c in resumed_memory['capsules']}
            check('native restart preserves capsule records and leaves edited or imported memory excluded',
                set(resumed_capsules) == {capsule_id, imported_id} and resumed_memory['included_ids'] == []
                and all(not c['included'] for c in resumed_capsules.values())
                and resumed_capsules[capsule_id]['revision'] == 2
                and resumed_capsules[capsule_id]['next_steps'] == revised_fields['next_steps']
                and resumed_capsules[imported_id]['mission'] == memory_fields['mission']
                and state['fingerprint'] == fingerprint)
            resumed_containers = request(base, '/api/messenger/memory',
                {'action': 'list', 'channel': container_channel['id']}, {'X-Braid-CSRF': state['csrf']})
            resumed_grouped_capsules = {c['id']: c for c in resumed_containers['capsules']}
            check('native restart preserves container membership revisions and excluded imports',
                len(resumed_containers['containers']) == 1 and resumed_containers['containers'][0]['id'] == copied_container_id
                and resumed_containers['containers'][0]['capsule_count'] == 3
                and set(resumed_grouped_capsules) == set(container_capsule_ids + copied_capsule_ids)
                and resumed_containers['included_ids'] == []
                and resumed_grouped_capsules[container_capsule_ids[0]]['container_id'] == copied_container_id
                and resumed_grouped_capsules[container_capsule_ids[0]]['revision'] == 2
                and resumed_grouped_capsules[container_capsule_ids[0]]['mission'] == atomic_fields['mission']
                and resumed_grouped_capsules[container_capsule_ids[1]]['container_id'] == ''
                and all(not resumed_grouped_capsules[ident]['included'] for ident in copied_capsule_ids))
            recovery_csrf = {'X-Braid-CSRF': state['csrf']}
            persisted_trash = request(base, '/api/messenger/memory', {'action': 'trash', 'channel': recovery_channel['id']}, recovery_csrf)
            persisted_history = request(base, '/api/messenger/memory', {'action': 'history', 'id': recovery_id}, recovery_csrf)
            check('native restart retains Trash and immutable original revision', persisted_trash['capsules'][0]['revision'] == 5
                  and persisted_history['revisions'][-1]['sha256'] == original_revision_hash)
            recovered_after_restart = request(base, '/api/messenger/memory', {'action': 'restore', 'id': recovery_id, 'revision': 2,
                'expected_revision': 5, 'confirmed': True}, recovery_csrf)
            check('native restart can restore a deleted edited revision without inclusion', recovered_after_restart['restored_revision'] == 6
                  and recovered_after_restart['capsules'][0]['mission'] == 'Corrected recovery text'
                  and recovered_after_restart['included_ids'] == [])
            stop = subprocess.run([str(binary), '--profile', str(profile), '--stop'], env=env, capture_output=True, timeout=15, cwd=temporary)
            process.wait(20)
            check('native stop command drains restarted application', stop.returncode == 0 and process.returncode == 0)
        finally:
            fixture['gate'].set()
            if process.poll() is None:
                process.terminate(); process.wait(20)
            log.close(); model.shutdown(); model.server_close(); model_thread.join(3)
    check('qualified native app fingerprint is unchanged by smoke testing', _installer.app_fingerprint(app) == fingerprint_before)
    result = {'passed': True, 'version': VERSION, 'checks': checks, 'count': len(checks),
              'platform': platform.system()+' '+platform.mac_ver()[0], 'architecture': platform.machine(),
              'app_path': str(app), 'app_fingerprint': fingerprint_before,
              'method': 'Actual frozen GUI/CLI, disposable spaces profile, restricted PATH, synthetic loopback inference and MCP; no vendor-client or physical-rig qualification.'}
    (output/'native-preview-results.json').write_text(json.dumps(result, indent=2)+'\n')


if __name__ == '__main__':
    main()
