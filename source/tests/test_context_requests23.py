"""Context review is bound to durable exact requests, never inferred afterward."""
import copy
import hashlib
import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from braid_client import channel_chat as cc
from braid_client.channel_protocol import canonical
from braid_client import context_requests as cr
from tests.test_inference195 import service, request
from tests.test_memory_capsules21 import make, include, enable, fields


def plan(s, q):
    return s.chat_action('plan', {**q, 'stream': False})


def seed(s, q, count=1, *, text='Earlier', state='done', scope_hash=None):
    scope = s.channel_scope(s.thread(q['thread'])['channel'], q.get('use_shared', True))[1]
    ids = []
    with s._db() as db:
        for i in range(count):
            ident = uuid.uuid4().hex
            ids.append(ident)
            payload = {'scope_hash': scope_hash or cr.digest(scope), 'result': {
                'response': 'Saved answer', 'supplied_notes': [], 'supplied_memory_capsules': []}}
            db.execute('INSERT INTO c6_turns VALUES (?,?,?,?,?,?)',
                       (ident, q['thread'], f'{text} {i}', state, time.time() + i, canonical(payload).decode()))
    return ids


class Recorder:
    def __init__(self, service, fail=False, change=None):
        self.service, self.fail, self.change = service, fail, change
        self.calls = []

    def model_digest(self, model):
        return 'a' * 64

    def chat(self, model, messages, **kw):
        record = self.service.chat_action('request', {'request_id': self.request_id})
        assert record['status'] == 'dispatching'
        assert canonical(record['messages']) == canonical(messages)
        self.calls.append(copy.deepcopy(messages))
        if self.change:
            self.change()
        if self.fail:
            raise RuntimeError('Synthetic completion failed')
        return {'message': {'content': 'A synthetic answer.'}}


def install(monkeypatch, s, q, **kw):
    client = Recorder(s, **kw)
    client.request_id = q['request_id']
    monkeypatch.setattr('braid_client.inference.OpenAICompatibleClient', lambda *a, **kw: client)
    return client


def test_preflight_is_private_durable_and_never_completes(service, monkeypatch):
    s = service
    s.save_inference_settings({'default_backend': 'openai', 'openai_api_key': 'secret-not-in-receipt'})
    q = request(s, question='日本語 and 🧶')
    monkeypatch.setattr(cc, 'OllamaClient', lambda *a, **kw: pytest.fail('Planning must not inspect a completion model'))
    p = plan(s, q)
    assert p['status'] == 'prepared' and p['messages'][-1]['content'].endswith(q['question'])
    assert not s.thread(q['thread'])['turns']
    assert p['context_manifest']['history']['total_turn_count'] == 0
    assert 'secret-not-in-receipt' not in json.dumps(p)
    assert s.chat_action('request', {'request_id': q['request_id']}) == p
    assert plan(s, q)['plan_id'] == p['plan_id']
    raw = p['outgoing_request']['body_json'].encode('utf-8')
    assert p['outgoing_request']['body_sha256'] == hashlib.sha256(raw).hexdigest()
    assert p['outgoing_request']['body_utf8_bytes'] == len(raw)


def test_all_omissions_must_be_reviewed_against_exact_plan(service, monkeypatch):
    s = service; q = request(s); ids = seed(s, q, 108)
    p = plan(s, q); history = p['context_manifest']['history']
    assert history['included_turn_ids'] == ids[-24:]
    assert {x['id'] for x in history['omitted_turns']} == set(ids[:-24])
    assert history['total_turn_count'] == 108
    client = install(monkeypatch, s, q)
    for data in [q, {**q, 'plan_id': p['plan_id']}, {**q, 'acknowledge_omissions': True}]:
        with pytest.raises(ValueError, match='Review context'):
            s.chat_turn(data)
    assert client.calls == []
    turn = s.chat_turn({**q, 'plan_id': p['plan_id'], 'acknowledge_omissions': True})
    assert turn['state'] == 'done' and len(client.calls) == 1
    assert len(s.thread(q['thread'])['turns']) == 100
    assert s.chat_action('request', {'request_id': q['request_id']})['status'] == 'completed'
    again = s.chat_turn({**q, 'plan_id': p['plan_id'], 'acknowledge_omissions': True})
    assert again['already_recorded'] and len(client.calls) == 1
    streamed_retry = s.chat_turn(q, on_token=lambda _: pytest.fail('A durable retry must not regenerate'))
    assert streamed_retry['already_recorded'] and len(client.calls) == 1


@pytest.mark.parametrize('change', ['question', 'model', 'backend', 'stream', 'suggestions'])
def test_review_cannot_be_reused_for_different_input(service, monkeypatch, change):
    s = service; q = request(s); p = plan(s, q)
    client = install(monkeypatch, s, q)
    overrides = {'question': {'question': 'Changed'}, 'model': {'model': 'different'},
                 'backend': {'backend': 'ollama'}, 'suggestions': {'allow_suggestions': True}}
    if change == 'stream':
        with pytest.raises(ValueError, match='does not match'):
            s.chat_turn({**q, 'plan_id': p['plan_id']}, on_token=lambda _: None)
    else:
        with pytest.raises(ValueError, match='does not match'):
            s.chat_turn({**q, **overrides[change], 'plan_id': p['plan_id']})
    assert client.calls == [] and s.thread(q['thread'])['turns'] == []


@pytest.mark.parametrize('change', ['scope', 'memory', 'selection_cycle', 'key', 'endpoint', 'history', 'expiry', 'corruption'])
def test_stale_or_corrupt_plan_never_invokes_completion(service, monkeypatch, change):
    s = service; c = s.create_channel('Bounded context'); q = request(s, c, use_shared=True)
    cap = make(s, c); enable(s, c); include(s, c, [cap['id']])
    p = plan(s, q); client = install(monkeypatch, s, q)
    if change == 'scope':
        s.update_channel(c['id'], {'use_in_chat': False}, s.channel(c['id'])['revision'])
    elif change == 'memory':
        s.memory_update(cap['id'], fields(mission='Changed mission'), cap['revision'])
    elif change == 'selection_cycle':
        include(s, c, []); include(s, c, [cap['id']])
    elif change == 'key':
        s.save_inference_settings({'openai_api_key': 'different'})
    elif change == 'endpoint':
        s.save_inference_settings({'openai_base_url': 'http://127.0.0.1:43210/v1'})
    elif change == 'history':
        seed(s, q)
    elif change == 'expiry':
        with s._db() as db: db.execute('UPDATE c23_chat_plans SET expires=0 WHERE id=?', (p['plan_id'],))
    else:
        with s._db() as db: db.execute("UPDATE c23_chat_plans SET document='{}' WHERE id=?", (p['plan_id'],))
    with pytest.raises(ValueError):
        s.chat_turn({**q, 'plan_id': p['plan_id'], 'acknowledge_omissions': True})
    assert not client.calls
    assert all(t['id'] != q['request_id'] for t in s.thread(q['thread'])['turns'])


def test_failed_completion_keeps_exact_request_and_is_never_replayed(service, monkeypatch):
    s = service; q = request(s); p = plan(s, q)
    client = install(monkeypatch, s, q, fail=True)
    with pytest.raises(RuntimeError, match='Synthetic'):
        s.chat_turn({**q, 'plan_id': p['plan_id']})
    record = s.chat_action('request', {'request_id': q['request_id']})
    assert record['status'] == 'failed' and record['outgoing_request'] == p['outgoing_request']
    turn = s.chat_turn({**q, 'plan_id': p['plan_id']})
    assert turn['state'] == 'error' and turn['already_recorded'] and len(client.calls) == 1


def test_permission_change_during_generation_withholds_result_but_retains_plan(service, monkeypatch):
    s = service; q = request(s); channel = s.thread(q['thread'])['channel']; p = plan(s, q)
    client = install(monkeypatch, s, q, change=lambda: s.update_channel(channel, {'use_in_chat': True}, s.channel(channel)['revision']))
    with pytest.raises(ValueError, match='permissions changed'):
        s.chat_turn({**q, 'plan_id': p['plan_id']})
    turn = s.thread(q['thread'])['turns'][-1]
    assert turn['state'] == 'error' and 'result' not in turn['payload'] and len(client.calls) == 1
    assert s.chat_action('request', {'request_id': q['request_id']})['messages'] == p['messages']


def test_planning_cannot_fabricate_a_snapshot_for_an_old_turn(service):
    s = service; q = request(s); old = seed(s, q)[0]
    assert s.chat_action('request', {'request_id': old})['available'] is False
    with pytest.raises(ValueError, match='older request'):
        plan(s, {**q, 'request_id': old})
    assert s.chat_action('request', {'request_id': old})['available'] is False


def test_concurrent_same_request_plans_share_one_immutable_record(service, monkeypatch):
    s = service; q = request(s); real = cc.prepare_channel_chat; gate = threading.Barrier(2)
    def prepare(**kw):
        result = real(**kw); gate.wait(5); return result
    monkeypatch.setattr(cc, 'prepare_channel_chat', prepare)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(plan, s, q) for _ in range(2)]
        results = [f.result(8) for f in futures]
    assert results[0]['plan_id'] == results[1]['plan_id']
    with s._db() as db:
        assert db.execute('SELECT COUNT(*) FROM c23_chat_plans').fetchone()[0] == 1


@pytest.mark.parametrize('backend,stream', [('ollama', False), ('ollama', True), ('openai', False), ('openai', True)])
def test_transport_body_is_exactly_the_existing_adapter_serializer(backend, stream):
    messages = [{'role': 'user', 'content': '日本語 🧶'}]
    record = cr.outgoing_request({'backend': backend, 'stream': stream, 'model': 'fixture', 'endpoint': 'http://127.0.0.1/v1'}, messages)
    if backend == 'ollama':
        expected = {'model': 'fixture', 'messages': messages, 'stream': stream, 'options': {'temperature': 0.0}, 'keep_alive': '10m'}
        options = {} if stream else {'separators': (',', ':')}
    else:
        expected = {'model': 'fixture', 'messages': messages, 'stream': True, 'temperature': 0.0}
        options = {}
    assert record['body_json'] == json.dumps(expected, ensure_ascii=False, **options)

def test_additive_capsule_history_retained_then_revocation_breaks(service, monkeypatch):
    s = service
    c = s.create_channel('Additive history')
    enable(s, c)
    q = request(s, c, use_shared=True)
    client = install(monkeypatch, s, q)
    s.chat_turn(q)
    a = make(s, c)
    include(s, c, [a['id']])
    q2 = {**q, 'request_id': uuid.uuid4().hex, 'question': 'Second'}
    p2 = plan(s, q2)
    assert p2['context_manifest']['history']['included_turn_ids'] == [q['request_id']]
    client.request_id = q2['request_id']
    s.chat_turn({**q2, 'plan_id': p2['plan_id']})
    b = make(s, c)
    include(s, c, [a['id'], b['id']])
    q3 = {**q, 'request_id': uuid.uuid4().hex, 'question': 'Third'}
    assert plan(s, q3)['context_manifest']['history']['included_turn_ids'] == [q['request_id'], q2['request_id']]
    include(s, c, [b['id']])
    include(s, c, [a['id'], b['id']])
    q4 = {**q, 'request_id': uuid.uuid4().hex, 'question': 'Fourth'}
    assert plan(s, q4)['context_manifest']['history']['included_turn_ids'] == []


def test_untracked_selection_revision_does_not_resurrect_history(service, monkeypatch):
    s = service
    c = s.create_channel('Untracked change')
    enable(s, c)
    q = request(s, c, use_shared=True)
    install(monkeypatch, s, q)
    s.chat_turn(q)
    a = make(s, c)
    with s._db() as db:
        db.execute('UPDATE m21_selection SET revision=revision+1 WHERE channel=?', (c['id'],))
    include(s, c, [a['id']])
    q2 = {**q, 'request_id': uuid.uuid4().hex}
    assert plan(s, q2)['context_manifest']['history']['included_turn_ids'] == []
