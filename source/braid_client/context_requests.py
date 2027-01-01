"""Private, durable plans for ordinary chat; no model output grants authority.

Prepared content is saved before a completion is attempted. Inspection describes
Braid's submitted request, never the inference server's internal context window.
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid

from .channel_protocol import canonical, HEX32

PLAN_LIFETIME = 600


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def init_context_requests(service):
    with service._db() as db:
        db.executescript('''
            CREATE TABLE IF NOT EXISTS c23_chat_plans(
                id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
                thread TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
                status TEXT NOT NULL, document TEXT NOT NULL, sha256 TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS c23_chat_plans_thread ON c23_chat_plans(thread,created);
            CREATE INDEX IF NOT EXISTS c23_turn_order ON c6_turns(thread,created,id);
        ''')
        db.execute("UPDATE c23_chat_plans SET status='interrupted' WHERE status='dispatching'")


def _inputs(service, data, *, stream):
    from .inference import BACKENDS
    from .ollama_adapter import _model_name
    request_id = data.get('request_id', '')
    thread_id = data.get('thread', '')
    if not isinstance(request_id, str) or not HEX32.fullmatch(request_id):
        raise ValueError('A durable conversation request identity is required.')
    if not isinstance(thread_id, str) or not HEX32.fullmatch(thread_id):
        raise ValueError('Choose a saved conversation.')
    question = data.get('question')
    if not isinstance(question, str) or not question.strip() or len(question.encode('utf-8')) > 6000:
        raise ValueError('Write a message of 1 to 6,000 UTF-8 bytes.')
    with service._db() as db:
        thread = db.execute('SELECT * FROM c6_threads WHERE id=?', (thread_id,)).fetchone()
    if thread is None:
        raise ValueError('Conversation not found.')
    use_shared = data.get('use_shared', True)
    objects, scope = service.channel_scope(thread['channel'], use_shared)
    if scope['archived']:
        raise ValueError('Restore the channel before continuing a conversation.')
    config = service._inference_config()
    backend = str(data.get('backend') or config['default_backend'])
    model = str(data.get('model') or config.get(backend + '_model') or '').strip()
    if '::' in model:
        prefix, model = model.split('::', 1)
        if data.get('backend') and prefix != backend:
            raise ValueError('Model and inference backend do not match.')
        backend = prefix
    if backend not in BACKENDS:
        raise ValueError('Choose Ollama or an OpenAI-compatible inference backend.')
    if not model:
        raise ValueError('Choose an available completion model in Chat. No model was downloaded.')
    model = _model_name(model, field='chat')
    if type(stream) is not bool:
        raise ValueError('stream must be boolean.')
    request = dict(request_id=request_id, thread=thread_id, question=question.strip(),
                   model=model, backend=backend, endpoint=config[backend + '_base_url'],
                   use_shared=use_shared, allow_suggestions=data.get('allow_suggestions') is True,
                   allow_automatic=data.get('allow_automatic') is True, stream=stream)
    # Hash the credential for freshness without copying it into any request record.
    config_hash = digest({'endpoint': request['endpoint'], 'backend': backend,
                          'credential': config['openai_api_key'] if backend == 'openai' else '',
                          'embed_model': service.settings['embed_model'],
                          'embedding_endpoint': config['ollama_base_url']})
    return request, dict(thread), objects, scope, config, config_hash


def _history_scope_compatible(stored, current, scope_hash, floor):
    """Only retain history across audited additive memory changes."""
    old = stored.get('scope')
    if not isinstance(old, dict) or current is None or floor is None:
        return False
    if digest(old) != stored.get('scope_hash') or digest(current) != scope_hash:
        return False
    excluded = {'memory_capsules', 'memory_selection_revision'}
    if {k: v for k, v in old.items() if k not in excluded} != {k: v for k, v in current.items() if k not in excluded}:
        return False
    rev, now = old.get('memory_selection_revision'), current.get('memory_selection_revision')
    before, after = old.get('memory_capsules'), current.get('memory_capsules')
    return (type(rev) is int and type(now) is int and floor <= rev < now
            and isinstance(before, list) and isinstance(after, list)
            and all(capsule in after for capsule in before))


def _history(service, thread_id, scope_hash, scope=None):
    from .channel_chat import HISTORY_TURNS
    with service._db() as db:
        # Stream stored payloads through stdlib JSON; supported SQLite builds
        # need no JSON1 extension. Retain lightweight metadata for freshness.
        rows = db.execute('''SELECT id,created,state,payload FROM c6_turns
                             WHERE thread=? ORDER BY created DESC,id DESC''', (thread_id,))
        head = []
        floor = None
        if scope is not None:
            checkpoint = db.execute('SELECT revision,floor FROM m261_history_floor WHERE channel=?',
                                    (scope['channel'],)).fetchone()
            if checkpoint and checkpoint[0] == scope['memory_selection_revision']:
                floor = checkpoint[1]
        selected, omitted, boundary = [], [], False
        reasons = {
            'scope_changed': 'Earlier permissions or selected memory differ from this request.',
            'incomplete_turn': 'This earlier request did not complete successfully.',
            'history_boundary': 'This turn precedes an incompatible or incomplete conversation boundary.',
            'turn_limit': f'The current history window allows at most {HISTORY_TURNS} prior completed turns.',
        }
        for row in rows:
            stored = json.loads(row['payload'])
            stored_scope_hash = stored.get('scope_hash')
            head.append({'id': row['id'], 'created': row['created'], 'state': row['state'],
                         'scope_hash': stored_scope_hash,
                         'payload_sha256': hashlib.sha256(row['payload'].encode('utf-8')).hexdigest()})
            reason = None
            if boundary:
                reason = 'history_boundary'
            elif row['state'] != 'done':
                reason, boundary = 'incomplete_turn', True
            elif stored_scope_hash != scope_hash and not _history_scope_compatible(stored, scope, scope_hash, floor):
                reason, boundary = 'scope_changed', True
            elif len(selected) >= HISTORY_TURNS + 1:
                reason = 'turn_limit'
            if reason:
                omitted.append({'id': row['id'], 'reason': reason, 'explanation': reasons[reason]})
            else:
                full = db.execute('SELECT * FROM c6_turns WHERE id=?', (row['id'],)).fetchone()
                selected.append(dict(full, payload=json.loads(full['payload'])))
    return list(reversed(selected)), list(reversed(omitted)), digest(head), len(head)


def outgoing_request(request, messages):
    """Match the existing adapters' JSON body and serializer, excluding headers."""
    if request['backend'] == 'ollama':
        path = '/api/chat'
        body = {'model': request['model'], 'messages': messages, 'stream': request['stream'],
                'options': {'temperature': 0.0}, 'keep_alive': '10m'}
        options = {} if request['stream'] else {'separators': (',', ':')}
    else:
        path = '/chat/completions'
        # The compatible adapter always uses SSE, even for its chat() wrapper.
        body = {'model': request['model'], 'messages': messages, 'stream': True, 'temperature': 0.0}
        options = {}
    raw = json.dumps(body, ensure_ascii=False, **options)
    return {'method': 'POST', 'url': request['endpoint'] + path, 'path': path,
            'body': body, 'body_json': raw, 'body_utf8_bytes': len(raw.encode('utf-8')),
            'body_sha256': hashlib.sha256(raw.encode('utf-8')).hexdigest(),
            'meaning': 'Exact completion JSON body prepared by Braid. Credentials and HTTP headers are excluded. '
                       'This does not attest to server retention, truncation, attention, or receipt.'}


def _load(service, *, plan_id=None, request_id=None):
    with service._db() as db:
        key, value = ('id', plan_id) if plan_id is not None else ('request_id', request_id)
        row = db.execute('SELECT * FROM c23_chat_plans WHERE ' + key + '=?', (value,)).fetchone()
    if row is None:
        raise ValueError('Context plan not found. Review context again before sending.')
    document = json.loads(row['document'])
    if digest(document) != row['sha256']:
        raise ValueError('The saved context plan failed its integrity check. Nothing was sent.')
    return dict(row), document


def _public(row, document):
    return {'available': True, 'plan_id': row['id'], 'request_id': row['request_id'],
            'thread': row['thread'], 'question': document['request']['question'],
            'model': document['request']['model'], 'backend': document['request']['backend'],
            'status': row['status'], 'created_at': row['created'], 'expires_at': row['expires'],
            'messages': document['prepared']['messages'],
            'context_manifest': document['prepared']['context_manifest'],
            'outgoing_request': document['outgoing_request'],
            'meaning': 'What Braid prepared for the selected inference endpoint. A dispatch attempt is not proof '
                       'of server receipt or retained model context.'}


def inspect_request(service, request_id):
    if not isinstance(request_id, str) or not HEX32.fullmatch(request_id):
        raise ValueError('Choose a saved request.')
    with service._db() as db:
        exists = db.execute('SELECT 1 FROM c23_chat_plans WHERE request_id=?', (request_id,)).fetchone()
        turn = db.execute('SELECT id FROM c6_turns WHERE id=?', (request_id,)).fetchone()
    if not exists:
        if not turn:
            raise ValueError('Conversation request not found.')
        return {'available': False, 'request_id': request_id,
                'explanation': 'This older request has no complete saved outgoing request. Existing receipts remain available; '
                               'Braid cannot reconstruct an exact request from its digest.'}
    row, document = _load(service, request_id=request_id)
    return _public(row, document)


def _check_current(service, document, *, check_head=True):
    request = document['request']
    _, _, objects, scope, _, config_hash = _inputs(service, request, stream=request['stream'])
    if service.closed or digest(scope) != document['scope_hash']:
        raise ValueError('Channel permissions changed. Review the current context before sending.')
    if sorted(objects) != document['objects']:
        raise ValueError('Shared context sources changed. Review context again before sending.')
    if config_hash != document['config_hash']:
        raise ValueError('Inference server settings changed. Review context again before sending.')
    if check_head and _history(service, request['thread'], document['scope_hash'])[2] != document['head_hash']:
        raise ValueError('The conversation changed. Review its current context before sending.')
    return objects


def _check_sources(service, document, objects):
    from .semantic_field import load_semantic_field_bundle
    records = document['prepared']['supplied_notes']
    verified = {}
    for note in records:
        for source in note.get('sources', []):
            ident = source.get('object_digest')
            if ident not in objects:
                raise ValueError('A context source is no longer permitted. Review context again.')
            if ident not in verified:
                try:
                    bundle = load_semantic_field_bundle(storage_dir=service.inbox, object_digest=ident)
                    verified[ident] = {atom['atom_id']: atom['text'] for atom in bundle.atoms}
                except Exception as exc:
                    raise ValueError('A context source is unavailable or changed. Review context again.') from exc
            if verified[ident].get(note.get('atom_id')) != note.get('text'):
                raise ValueError('A context source changed. Review context again.')


def prepare_request(service, data, *, stream=None):
    from .channel_chat import prepare_channel_chat
    request, thread, objects, scope, config, config_hash = _inputs(
        service, data, stream=data.get('stream', True) if stream is None else stream)
    scope_hash = digest(scope)
    history, omissions, head_hash, total = _history(service, thread['id'], scope_hash, scope)
    with service._db() as db:
        if db.execute("SELECT 1 FROM c6_turns WHERE thread=? AND state='running'", (thread['id'],)).fetchone():
            raise ValueError('Wait for this conversation response before planning another message.')
        existing = db.execute('SELECT id FROM c23_chat_plans WHERE request_id=?', (request['request_id'],)).fetchone()
        legacy_turn = db.execute('SELECT id FROM c6_turns WHERE id=?', (request['request_id'],)).fetchone()
    if existing:
        row, document = _load(service, plan_id=existing['id'])
        if document['request'] != request:
            raise ValueError('Conversation request identity reused with different input.')
        if row['status'] != 'prepared' or row['expires'] < time.time():
            raise ValueError('This context plan is no longer available for sending. Prepare a new request.')
        _check_current(service, document)
        return _public(row, document)
    if legacy_turn:
        raise ValueError('This older request is already recorded without an exact plan. Use a new request identity; its original request cannot be reconstructed.')
    memory = service.memory_context(thread['channel'], request['use_shared'])
    if [{key: cap[key] for key in ('id', 'revision', 'sha256')} for cap in memory] != scope['memory_capsules']:
        raise ValueError('Channel memory changed. Review the current capsule selection and try again.')
    prepared = prepare_channel_chat(storage_dir=service.inbox, question=request['question'],
        embedding_model=service.settings['embed_model'], objects=objects,
        labels=service.source_labels(thread['channel'], objects), history=history,
        base_url=config['ollama_base_url'], memory_capsules=memory, history_omissions=omissions)
    prepared['context_manifest']['history']['total_turn_count'] = total
    prepared['context_manifest']['source_scope_sha256'] = scope_hash
    document = {'request': request, 'scope': scope, 'scope_hash': scope_hash,
                'config_hash': config_hash, 'head_hash': head_hash, 'objects': sorted(objects), 'prepared': prepared,
                'outgoing_request': outgoing_request(request, prepared['messages'])}
    stamp, ident = time.time(), uuid.uuid4().hex
    with service.lock, service._db() as db:
        db.execute('BEGIN IMMEDIATE')
        concurrent = db.execute('SELECT id FROM c23_chat_plans WHERE request_id=?', (request['request_id'],)).fetchone()
        if concurrent:
            row, saved = _load(service, plan_id=concurrent['id'])
            if saved['request'] != request:
                raise ValueError('Conversation request identity reused with different input.')
            if row['status'] != 'prepared' or row['expires'] < time.time():
                raise ValueError('This context plan is no longer available for sending. Prepare a new request.')
            _check_current(service, saved)
            return _public(row, saved)
        if db.execute('SELECT 1 FROM c6_turns WHERE id=?', (request['request_id'],)).fetchone():
            raise ValueError('This request is already recorded. Inspect its original record instead.')
        _check_current(service, document)
        db.execute('INSERT INTO c23_chat_plans VALUES (?,?,?,?,?,?,?,?)',
                   (ident, request['request_id'], thread['id'], stamp, stamp + PLAN_LIFETIME,
                    'prepared', canonical(document).decode(), digest(document)))
    row, document = _load(service, plan_id=ident)
    return _public(row, document)


def _existing_turn(service, request):
    with service._db() as db:
        old = db.execute('SELECT * FROM c6_turns WHERE id=?', (request['request_id'],)).fetchone()
    if old is None:
        return None
    payload = json.loads(old['payload'])
    # A durable retry returns the original result without invoking inference.
    # Its delivery mode may differ; an unused reviewed plan still requires an
    # exact mode match before the first dispatch.
    hashes = {digest(request), digest({**request, 'stream': not request['stream']})}
    old_fields = {key: request[key] for key in ('thread', 'question', 'model', 'backend', 'endpoint',
                                               'use_shared', 'allow_suggestions', 'allow_automatic')}
    hashes.add(digest(old_fields))
    if request['backend'] == 'ollama' and request['endpoint'] == 'http://127.0.0.1:11434':
        hashes.add(digest({key: value for key, value in old_fields.items() if key not in ('backend', 'endpoint')}))
    if old['thread'] != request['thread'] or old['question'] != request['question'] or payload.get('request_hash') not in hashes:
        raise ValueError('Conversation request identity reused with different input.')
    return dict(old, payload=payload, already_recorded=True)


def run_chat_turn(service, data, *, on_token=None, on_status=None):
    from . import channel_chat as cc
    from .inference import OpenAICompatibleClient
    request, thread, objects, scope, config, config_hash = _inputs(service, data, stream=on_token is not None)
    old = _existing_turn(service, request)
    if old:
        return old
    ident = request['request_id']
    plan_id = data.get('plan_id')
    if not plan_id:
        plan_id = prepare_request(service, data, stream=request['stream'])['plan_id']
    if not isinstance(plan_id, str) or not HEX32.fullmatch(plan_id):
        raise ValueError('Choose a reviewed context plan.')
    row, document = _load(service, plan_id=plan_id)
    if document['request'] != request or row['request_id'] != ident:
        raise ValueError('The context plan does not match this request. Review context again.')
    omissions = document['prepared']['context_manifest']['history']['omitted_turns']
    if omissions and (data.get('acknowledge_omissions') is not True or data.get('plan_id') != plan_id):
        raise ValueError('Review context before sending: earlier turns are omitted. Prepare or inspect the plan and explicitly confirm it.')
    payload = {'scope': scope, 'scope_hash': digest(scope), 'model': request['model'],
               'backend': request['backend'], 'endpoint': request['endpoint'], 'request_hash': digest(request),
               'plan_id': plan_id, 'context_manifest': document['prepared']['context_manifest'],
               'history_reset': bool(omissions and not document['prepared']['context_manifest']['history']['included_turn_ids'])}
    with service.lock, service._db() as db:
        db.execute('BEGIN IMMEDIATE')
        # The replay check and running guard share the insertion transaction.
        old = _existing_turn(service, request)
        if old:
            return old
        current = db.execute('SELECT status,expires FROM c23_chat_plans WHERE id=?', (plan_id,)).fetchone()
        if current['status'] != 'prepared' or current['expires'] < time.time():
            raise ValueError('This context plan expired or was already used. Review context again.')
        if db.execute("SELECT 1 FROM c6_turns WHERE thread=? AND state='running'", (thread['id'],)).fetchone():
            raise ValueError('Wait for this conversation response before sending another message.')
        _check_current(service, document)
        _check_sources(service, document, objects)
        db.execute("UPDATE c23_chat_plans SET status='dispatching' WHERE id=?", (plan_id,))
        db.execute('INSERT INTO c6_turns VALUES (?,?,?,?,?,?)',
                   (ident, thread['id'], request['question'], 'running', time.time(), canonical(payload).decode()))
    try:
        def check_scope():
            _check_current(service, document, check_head=False)
        # The just-inserted running turn forms a boundary; use the immutable plan
        # for generation, and retain prior candidates only for legacy call hooks.
        with service._db() as db:
            history = [dict(turn, payload=json.loads(turn['payload'])) for turn in db.execute(
                'SELECT * FROM c6_turns WHERE id IN (' + ','.join('?' for _ in document['prepared']['context_manifest']['history']['included_turn_ids']) + ') ORDER BY created,id',
                document['prepared']['context_manifest']['history']['included_turn_ids']).fetchall()]
        options = {'prepared_context': document['prepared'], 'check_scope': check_scope}
        memory = service.memory_context(thread['channel'], request['use_shared'])
        if memory:
            options['memory_capsules'] = memory
        if request['backend'] == 'openai':
            options.update(completion_backend='openai', completion_client=OpenAICompatibleClient(request['endpoint'], config['openai_api_key']))
        if config['ollama_base_url'] != 'http://127.0.0.1:11434':
            options['base_url'] = config['ollama_base_url']
        if on_token is not None:
            options.update(on_token=on_token, on_status=on_status)
        result = cc.query_channel_chat(storage_dir=service.inbox, question=request['question'],
            embedding_model=service.settings['embed_model'], completion_model=request['model'], objects=objects,
            labels=service.source_labels(thread['channel'], objects), history=history, **options)
        check_scope()
        _check_sources(service, document, objects)
        payload['result'] = result
        payload['suggestion'] = service._chat_note_suggestion(thread['channel'], ident, request['question'],
            request['allow_suggestions'], request['allow_automatic'])
        with service.lock, service._db() as db:
            check_scope()
            db.execute("UPDATE c6_turns SET state='done',payload=? WHERE id=?", (canonical(payload).decode(), ident))
            db.execute("UPDATE c23_chat_plans SET status='completed' WHERE id=?", (plan_id,))
            if thread['title'] == 'New conversation':
                db.execute('UPDATE c6_threads SET title=? WHERE id=?', (request['question'][:80], thread['id']))
    except Exception as exc:
        payload.pop('result', None)
        payload['error'] = str(exc)[:600]
        with service._db() as db:
            db.execute("UPDATE c6_turns SET state='error',payload=? WHERE id=?", (canonical(payload).decode(), ident))
            db.execute("UPDATE c23_chat_plans SET status='failed' WHERE id=?", (plan_id,))
        raise
    with service._db() as db:
        result = db.execute('SELECT * FROM c6_turns WHERE id=?', (ident,)).fetchone()
    return dict(result, payload=json.loads(result['payload']))
