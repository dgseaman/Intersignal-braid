"""Recovery HTTP authority and exact context-plan invalidation contracts."""
import json
import sqlite3
from unittest.mock import Mock

import pytest

from braid_client import channel_chat as cc
from braid_client import context_requests as cr
from tests.test_inference195 import service, request as chat_request
from tests.test_memory_capsules21 import fields, make, include, enable
from tests.test_workspace20 import desktop


MEMORY = '/api/messenger/memory'


def deleted_fixture(s):
    channel = s.create_channel('HTTP capsule recovery')
    capsule = make(s, channel, mission='Original source 日本語 🧶 <script>literal</script>')
    s.memory_update(capsule['id'], fields(mission='Corrected source'), 1)
    s.memory_delete(capsule['id'], 2, confirmed=True)
    return channel, capsule


@pytest.mark.parametrize('action', ['history', 'revision', 'trash', 'restore'])
def test_memory_recovery_actions_keep_desktop_authority_checks(desktop, action):
    s, _, base, call = desktop; channel, capsule = deleted_fixture(s)
    payload = {'action': action, 'id': capsule['id'], 'channel': channel['id'],
               'revision': 1, 'expected_revision': 3, 'confirmed': True}
    headers = [None, {'X-Braid-CSRF': 'invalid'},
               {'X-Braid-CSRF': s.csrf, 'Origin': 'https://untrusted.invalid'},
               {'X-Braid-CSRF': s.csrf, 'Sec-Fetch-Site': 'cross-site'},
               {'Authorization': 'Bearer not-a-human-ui-capability'}]
    before = s.memory_history(capsule['id'])
    for auth in headers:
        assert call(MEMORY, payload, auth)[0] == 403
        assert s.memory_history(capsule['id']) == before
    assert s.memory_list(channel['id'])['capsules'] == []


def test_http_exact_history_trash_restore_and_provenance_roundtrip(desktop, monkeypatch):
    s, _, base, call = desktop; channel, capsule = deleted_fixture(s)
    headers = {'X-Braid-CSRF': s.csrf, 'Origin': base}
    inference = Mock(side_effect=AssertionError('Memory recovery must not invoke completion'))
    monkeypatch.setattr(cc, 'query_channel_chat', inference)
    status, history = call(MEMORY, {'action': 'history', 'id': capsule['id']}, headers)
    assert status == 200 and history['deleted'] and history['current_revision'] == 3
    assert [r['revision'] for r in history['revisions']] == [3, 2, 1]
    status, original = call(MEMORY, {'action': 'revision', 'id': capsule['id'], 'revision': 1}, headers)
    assert status == 200 and original['capsule']['mission'] == capsule['mission']
    assert original['capsule']['provenance'] == capsule['provenance']
    status, trash = call(MEMORY, {'action': 'trash', 'channel': channel['id']}, headers)
    assert status == 200 and trash['capsules'][0]['current_revision'] == 3
    body = {'action': 'restore', 'id': capsule['id'], 'revision': 1, 'expected_revision': 3}
    for override in ({}, {'confirmed': 'true'}, {'confirmed': True, 'expected_revision': 2}, {'confirmed': True, 'revision': True}):
        assert call(MEMORY, {**body, **override}, headers)[0] == 400
        assert s.memory_history(capsule['id'])['current_revision'] == 3
    status, restored = call(MEMORY, {**body, 'confirmed': True}, headers)
    assert status == 200 and restored['restored_revision'] == 4
    active = restored['capsules'][0]
    assert active['id'] == capsule['id'] and active['mission'] == capsule['mission'] and not active['included']
    assert s.memory_trash(channel['id'])['capsules'] == []
    status, latest = call(MEMORY, {'action': 'revision', 'id': capsule['id'], 'revision': 4}, headers)
    assert status == 200 and latest['operation'] == 'restore' and latest['source_revision'] == 1
    inference.assert_not_called()


def test_archived_http_capsule_history_is_inspectable_without_restore_authority(desktop):
    s, _, base, call = desktop; channel, capsule = deleted_fixture(s)
    s.update_channel(channel['id'], {'archived': True}, s.channel(channel['id'])['revision'])
    headers = {'X-Braid-CSRF': s.csrf, 'Origin': base}
    assert call(MEMORY, {'action': 'history', 'id': capsule['id']}, headers)[0] == 200
    assert call(MEMORY, {'action': 'trash', 'channel': channel['id']}, headers)[0] == 200
    assert call(MEMORY, {'action': 'restore', 'id': capsule['id'], 'revision': 1,
                         'expected_revision': 3, 'confirmed': True}, headers)[0] == 400
    assert s.memory_history(capsule['id'])['current_revision'] == 3


def test_restoring_same_text_still_invalidates_reviewed_context_plan(service, monkeypatch):
    s = service; channel = s.create_channel('Context invalidation'); capsule = make(s, channel)
    include(s, channel, [capsule['id']]); enable(s, channel)
    q = chat_request(s, channel, use_shared=True)
    plan = s.chat_action('plan', {**q, 'stream': False})
    before = s.memory_context(channel['id'], True)
    restored = s.memory_restore(capsule['id'], 1, 1, confirmed=True)
    assert restored['restored_revision'] == 2
    assert s.memory_get(capsule['id'])['mission'] == capsule['mission']
    include(s, channel, [capsule['id']])
    after = s.memory_context(channel['id'], True)
    assert after[0]['mission'] == before[0]['mission'] and after[0]['revision'] == 2
    completion = Mock(side_effect=AssertionError('A reviewed plan cannot silently receive another revision'))
    monkeypatch.setattr('braid_client.inference.OpenAICompatibleClient', completion)
    with pytest.raises(ValueError, match='permissions changed'):
        s.chat_turn({**q, 'plan_id': plan['plan_id']})
    assert not s.thread(q['thread'])['turns']
    assert s.chat_action('request', {'request_id': q['request_id']})['messages'] == plan['messages']
    completion.assert_not_called()


def test_failed_restore_keeps_selection_and_prepared_plan_valid(service, monkeypatch):
    s = service; channel = s.create_channel('Atomic context'); capsule = make(s, channel)
    include(s, channel, [capsule['id']]); enable(s, channel)
    q = chat_request(s, channel, use_shared=True)
    plan = s.chat_action('plan', {**q, 'stream': False})
    selection = s.memory_context(channel['id'], True)
    with s._db() as db:
        db.execute('''CREATE TRIGGER fail_recovery_append BEFORE INSERT ON m23_capsule_revisions
                      WHEN NEW.revision>1 BEGIN SELECT RAISE(ABORT,'fixture atomic recovery failure'); END''')
    with pytest.raises(sqlite3.IntegrityError, match='atomic recovery failure'):
        s.memory_restore(capsule['id'], 1, 1, confirmed=True)
    assert s.memory_context(channel['id'], True) == selection
    row, saved = cr._load(s, plan_id=plan['plan_id'])
    cr._check_current(s, saved)
    completion = Mock()
    completion.chat.return_value = {'message': {'content': 'Fixture recovery context survived.'}}
    monkeypatch.setattr('braid_client.inference.OpenAICompatibleClient', lambda *args, **kwargs: completion)
    turn = s.chat_turn({**q, 'plan_id': plan['plan_id']})
    assert turn['state'] == 'done'
    assert turn['payload']['result']['supplied_memory_capsules'] == selection
    completion.chat.assert_called_once()
