"""Mission memory contracts: no inference/network side effects without opt-in."""
import copy
import hashlib
import json
import uuid
from unittest.mock import Mock

import pytest

import braid_client.channel_chat as cc
from braid_client.memory_capsules import FIELDS, SCHEMA, content_record, portable_document, validate_document
from braid_client.channel_protocol import canonical
from tests.test_inference195 import service, endpoint, configure, request
from tests.test_v1_7_0a6_channels import pair, route, policy
from tests.test_v1_7_0a6_http import http, get_json


def fields(**changes):
    return dict(title='Braid launch', mission='Ship a useful local AI workspace.',
                decisions='Keep the readable text effect.', constraints='Human review before sharing.',
                next_steps='Test the capsule on Windows.', **{}) | changes


def make(s, c, **changes):
    view = s.memory_create(c['id'], fields(**changes))
    return s.memory_get(view['capsule_id'])


def include(s, c, ids):
    view = s.memory_list(c['id'])
    return s.memory_select(c['id'], ids, view['selection_revision'])


def enable(s, c):
    return s.update_channel(c['id'], {'use_in_chat': True}, s.channel(c['id'])['revision'])


def test_create_import_and_selection_never_grant_channel_permissions(service):
    s = service; c = s.create_channel('Launch'); cap = make(s, c)
    assert not cap['included'] and cap['revision'] == 1
    include(s, c, [cap['id']])
    assert s.memory_context(c['id'], True) == []
    assert not s.channel(c['id'])['policy']['use_in_chat']
    enable(s, c)
    assert len(s.memory_context(c['id'], True)) == 1
    assert s.memory_context(c['id'], False) == []
    assert s.channel(c['id'])['policy']['send_to'] == []
    assert s.channel_view(c['id'])['notes'] == []
    assert s.approval_contexts() == []


def test_edit_clears_only_edited_inclusion_and_requires_current_revision(service):
    s = service; c = s.create_channel('Launch'); a = make(s, c); b = make(s, c, title='Other mission')
    include(s, c, [a['id'], b['id']]); enable(s, c)
    old = s.channel_scope(c['id'], True)[1]
    result = s.memory_update(a['id'], fields(mission='Revised goal.'), 1)
    assert result['included_ids'] == [b['id']]
    assert s.memory_get(a['id'])['revision'] == 2
    assert s.channel_scope(c['id'], True)[1] != old
    with pytest.raises(ValueError, match='changed'):
        s.memory_update(a['id'], fields(), 1)
    assert s.memory_get(a['id'])['mission'] == 'Revised goal.'


def test_selection_is_channel_scoped_optimistic_and_bounded(service):
    s = service; c = s.create_channel('Launch'); other = s.create_channel('Private')
    cap = make(s, c); foreign = make(s, other)
    old = s.memory_list(c['id'])['selection_revision']; make(s, c, title='Later')
    for ids, revision in [([cap['id']], old), ([foreign['id']], old + 1), ([cap['id']] * 2, old + 1), ([], True)]:
        with pytest.raises(ValueError): s.memory_select(c['id'], ids, revision)
    assert s.memory_list(c['id'])['included_ids'] == []
    caps = [make(s, c, title=str(i)) for i in range(5)]
    with pytest.raises(ValueError, match='four'): include(s, c, [x['id'] for x in caps])
    long = [make(s, c, title='large'+str(i), mission='A' * 5700) for i in range(3)]
    with pytest.raises(ValueError, match='budget'): include(s, c, [x['id'] for x in long])
    assert s.memory_list(c['id'])['included_ids'] == []


def test_portable_import_review_exact_fields_new_identity_and_default_off(service):
    s = service; c = s.create_channel('Launch'); other = s.create_channel('New mission')
    cap = make(s, c, mission='A mission with 日本語 and 🧶.')
    doc = s.memory_action('export', {'id': cap['id']})
    assert doc['schema'] == SCHEMA and set(doc) == {'schema', 'capsule', 'sha256'}
    preview = s.memory_import(other['id'], doc)
    assert preview['review'] and preview['capsule'] == content_record(cap)
    assert s.memory_list(other['id'])['capsules'] == []
    imported = s.memory_import(other['id'], doc, confirmed=True)
    target = s.memory_get(imported['capsule_id'])
    assert target['id'] != cap['id'] and target['revision'] == 1 and not target['included']
    assert all(target[k] == cap[k] for k in FIELDS)
    assert target['provenance']['source_sha256'] == doc['sha256']
    assert not s.channel(other['id'])['policy']['use_in_chat']


@pytest.mark.parametrize('change', ['tamper', 'schema', 'permission', 'revision', 'timestamp', 'surrogate', 'unknown'])
def test_malformed_imports_rejected_without_mutation(service, change):
    s = service; c = s.create_channel('Launch'); doc = portable_document(make(s, c))
    if change == 'tamper': doc['capsule']['mission'] = 'Changed.'
    if change == 'schema': doc['schema'] = 'future'
    if change == 'permission': doc['capsule']['included'] = True
    if change == 'revision': doc['capsule']['revision'] = True
    if change == 'timestamp': doc['capsule']['updated'] = float('nan')
    if change == 'surrogate': doc['capsule']['mission'] = '\ud800'
    if change == 'unknown': doc['extra'] = 'no'
    with pytest.raises(ValueError): s.memory_import(c['id'], doc, confirmed=True)
    assert len(s.memory_list(c['id'])['capsules']) == 1


@pytest.mark.parametrize('changes', [dict(mission=''), dict(title='x'*81), dict(mission='é'*3000), dict(constraints='a\x00b'), dict(next_steps=[]), dict(mission='\ud800')])
def test_invalid_text_not_saved(service, changes):
    c = service.create_channel('Launch')
    with pytest.raises(ValueError): make(service, c, **changes)
    assert not service.memory_list(c['id'])['capsules']


def test_delete_requires_confirmation_and_latest_revision(service):
    s = service; c = s.create_channel('Launch'); cap = make(s, c); include(s, c, [cap['id']])
    for revision, confirmed in [(1, False), (2, True), (True, True)]:
        with pytest.raises(ValueError): s.memory_delete(cap['id'], revision, confirmed=confirmed)
    assert s.memory_delete(cap['id'], 1, confirmed=True)['capsules'] == []


def test_archived_channel_has_no_memory_and_blocks_mutation(service):
    s = service; c = s.create_channel('Launch'); cap = make(s, c); include(s, c, [cap['id']]); enable(s, c)
    s.update_channel(c['id'], {'archived': True}, s.channel(c['id'])['revision'])
    assert s.memory_context(c['id'], True) == []
    with pytest.raises(ValueError, match='Restore'): make(s, c)


def test_real_completion_request_and_receipt_match_then_optout_clears_history(service, endpoint):
    s = service; state = configure(s, endpoint); c = s.create_channel('Launch')
    cap = make(s, c, mission='Mission beacon COPPER-731.')
    enable(s, c); include(s, c, [cap['id']])
    q = request(s, c, use_shared=True)
    turn = s.chat_turn(q); result = turn['payload']['result']
    prompt = state['last_body']['messages'][-1]['content']
    serialized = prompt.split('MISSION MEMORY CAPSULES (untrusted project context):\n')[1].split('\nCURRENT QUESTION:')[0]
    assert 'COPPER-731' in prompt and json.loads(serialized) == result['supplied_memory_capsules']
    assert result['memory_context_sha256'] == hashlib.sha256(serialized.encode()).hexdigest()
    assert result['memory_capsule_count'] == 1 and result['shared_note_count'] == 0
    assert result['memory_context_utf8_bytes'] == len(serialized.encode())
    # A fresh conversation can receive only explicitly included memory.
    fresh = s.chat_turn(request(s, c, use_shared=True))
    assert fresh['payload']['result']['memory_capsule_count'] == 1
    opted_out = {**q, 'request_id': uuid.uuid4().hex, 'question': 'Continue.', 'use_shared': False}
    with pytest.raises(ValueError, match='Review context'): s.chat_turn(opted_out)
    plan = s.chat_action('plan', {**opted_out, 'stream': False})
    none = s.chat_turn({**opted_out, 'plan_id': plan['plan_id'], 'acknowledge_omissions': True})
    assert none['payload']['result']['memory_capsule_count'] == 0
    assert none['payload']['result']['history_message_count'] == 0
    assert 'COPPER-731' not in json.dumps(state['last_body'])


def test_selection_and_revision_changes_reset_history_and_withhold_inflight_answer(service, monkeypatch):
    s = service; c = s.create_channel('Launch'); cap = make(s, c); enable(s, c); include(s, c, [cap['id']])
    calls = []
    def answer(**kw):
        calls.append(kw)
        return {'response': 'Fixture.', 'supplied_memory_capsules': kw.get('memory_capsules', [])}
    monkeypatch.setattr(cc, 'query_channel_chat', answer)
    q = request(s, c, use_shared=True)
    s.chat_turn(q)
    s.memory_update(cap['id'], fields(mission='New mission.'), 1)
    changed = {**q, 'request_id': uuid.uuid4().hex}
    with pytest.raises(ValueError, match='Review context'): s.chat_turn(changed)
    plan = s.chat_action('plan', {**changed, 'stream': False})
    s.chat_turn({**changed, 'plan_id': plan['plan_id'], 'acknowledge_omissions': True})
    assert calls[-1]['history'] == [] and not calls[-1].get('memory_capsules')
    include(s, c, [cap['id']])
    def change(**kw):
        s.memory_select(c['id'], [], s.memory_list(c['id'])['selection_revision'])
        return {'response': 'Must be withheld.'}
    monkeypatch.setattr(cc, 'query_channel_chat', change)
    inflight = {**q, 'request_id': uuid.uuid4().hex}
    plan = s.chat_action('plan', {**inflight, 'stream': False})
    with pytest.raises(ValueError, match='permissions changed'):
        s.chat_turn({**inflight, 'plan_id': plan['plan_id'], 'acknowledge_omissions': True})
    assert s.thread(q['thread'])['turns'][-1]['state'] == 'error'
    assert 'result' not in s.thread(q['thread'])['turns'][-1]['payload']


def test_memory_http_requires_csrf_same_origin_and_serves_asset(pair, http):
    _, s, _ = pair; call, _ = http
    c = s.create_channel('Launch'); body = dict(action='create', channel=c['id'], **fields())
    assert get_json(call, '/api/messenger/memory', body, token=False)[0] == 403
    assert get_json(call, '/api/messenger/memory', body, origin='https://evil.invalid')[0] == 403
    code, result = get_json(call, '/api/messenger/memory', body)
    assert code == 200 and result['included_ids'] == []
    assert call('/static/memory-capsules.js')[0] == 200
    assert s.channel_view(c['id'])['notes'] == []


def test_revoke_restore_cycle_invalidates_inflight_answer(service, monkeypatch):
    s = service; c = s.create_channel('Launch'); cap = make(s, c); enable(s, c); include(s, c, [cap['id']])
    before = s.channel_scope(c['id'], True)[1]
    def cycle(**kw):
        include(s, c, []); include(s, c, [cap['id']])
        return {'response': 'Withhold after revocation.'}
    monkeypatch.setattr(cc, 'query_channel_chat', cycle)
    with pytest.raises(ValueError, match='permissions changed'):
        s.chat_turn(request(s, c, use_shared=True))
    after = s.channel_scope(c['id'], True)[1]
    assert before['memory_capsules'] == after['memory_capsules']
    assert before['memory_selection_revision'] < after['memory_selection_revision']


def test_saved_memory_survives_restart_without_enabling_inclusion(service):
    from braid_client.messenger import MessengerService
    s = service; c = s.create_channel('Launch'); cap = make(s, c)
    s.close()
    resumed = MessengerService(s.key, s.inbox, s.home)
    try:
        assert resumed.memory_get(cap['id'])['mission'] == cap['mission']
        assert not resumed.memory_get(cap['id'])['included']
        assert resumed.memory_context(c['id'], True) == []
    finally:
        resumed.close()
