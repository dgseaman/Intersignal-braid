"""Additive context records survive restart without replay or invented history."""
from contextlib import contextmanager
import json
import sqlite3
import uuid
from unittest.mock import Mock

import pytest

import braid_client.channel_chat as cc
import braid_client.context_requests as cr
from braid_client.messenger import MessengerService
from tests.test_inference195 import service


@contextmanager
def reopened(service):
    service.close()
    restored = MessengerService(service.key, service.inbox, service.home)
    try:
        yield restored
    finally:
        restored.close()


def message(service):
    channel = service.create_channel('Context persistence')
    return {'thread': service.new_thread(channel['id'])['id'],
            'request_id': uuid.uuid4().hex, 'question': 'Continue 日本語 🧶.',
            'backend': 'openai', 'model': 'fixture-23', 'use_shared': False,
            'stream': False}


def raw_turn(service, ident):
    with service._db() as db:
        row = db.execute('SELECT * FROM c6_turns WHERE id=?', (ident,)).fetchone()
    return dict(row) if row else None


def forbid_inference(monkeypatch):
    calls = {}
    for name in ('OllamaClient', 'search_semantic_field', 'reconcile_semantic_field'):
        calls[name] = Mock(side_effect=AssertionError('No inference or retrieval is permitted.'))
        monkeypatch.setattr(cc, name, calls[name])
    return calls


def test_prepared_request_and_exact_body_survive_restart_without_inference(service, monkeypatch):
    calls = forbid_inference(monkeypatch)
    credential = 'fixture-private-inference-key-23'
    service.save_inference_settings({'openai_api_key': credential})
    data = message(service)
    prepared = service.chat_action('plan', data)
    assert prepared['status'] == 'prepared'
    assert prepared['outgoing_request']['body']['messages'] == prepared['messages']
    with service._db() as db:
        assert db.execute('SELECT COUNT(*) FROM c6_turns').fetchone()[0] == 0
        original_document = db.execute('SELECT document,sha256 FROM c23_chat_plans').fetchone()
        original_document = tuple(original_document)
        assert credential not in original_document[0]
        assert credential not in json.dumps(prepared)
    fingerprint = service.fingerprint
    with reopened(service) as restored:
        assert restored.fingerprint == fingerprint
        inspected = restored.chat_action('request', {'request_id': data['request_id']})
        assert inspected == prepared
        assert restored.chat_action('plan', data) == prepared
        with restored._db() as db:
            assert db.execute('SELECT COUNT(*) FROM c6_turns').fetchone()[0] == 0
            assert tuple(db.execute('SELECT document,sha256 FROM c23_chat_plans').fetchone()) == original_document
        assert restored.listener is None
    for call in calls.values():
        call.assert_not_called()


def test_dispatching_request_is_interrupted_on_restart_with_exact_record_preserved(service, monkeypatch):
    calls = forbid_inference(monkeypatch)
    data = message(service)
    prepared = service.chat_action('plan', data)
    with service._db() as db:
        document = json.loads(db.execute('SELECT document FROM c23_chat_plans').fetchone()[0])
        payload = json.dumps({'request_hash': cr.digest(document['request']),
                              'scope_hash': document['scope_hash'], 'plan_id': prepared['plan_id']})
        db.execute("UPDATE c23_chat_plans SET status='dispatching'")
        db.execute('INSERT INTO c6_turns VALUES (?,?,?,?,?,?)',
                   (data['request_id'], data['thread'], data['question'], 'running', 1.25, payload))
    original = raw_turn(service, data['request_id'])
    with reopened(service) as restored:
        inspected = restored.chat_action('request', {'request_id': data['request_id']})
        assert inspected['status'] == 'interrupted'
        assert inspected['messages'] == prepared['messages']
        assert inspected['outgoing_request'] == prepared['outgoing_request']
        assert raw_turn(restored, data['request_id']) == original | {'state': 'interrupted'}
        with restored._db() as db:
            assert db.execute('SELECT COUNT(*) FROM c6_turns').fetchone()[0] == 1
            assert db.execute('SELECT COUNT(*) FROM c23_chat_plans').fetchone()[0] == 1
    for call in calls.values():
        call.assert_not_called()


def test_legacy_profile_schema_upgrade_preserves_exact_turns_and_unrelated_data(service):
    data = message(service)
    legacy_id, running_id = uuid.uuid4().hex, uuid.uuid4().hex
    exact_payload = '{ "legacy": true, "response": "saved 日本語", "messages_sha256": "digest-only" }'
    with service._db() as db:
        db.executemany('INSERT INTO c6_turns VALUES (?,?,?,?,?,?)', [
            (legacy_id, data['thread'], 'Original question', 'done', 1.25, exact_payload),
            (running_id, data['thread'], 'Interrupted legacy question', 'running', 2.5, exact_payload),
        ])
        db.execute('CREATE TABLE legacy_extension(name TEXT PRIMARY KEY, data BLOB NOT NULL)')
        db.execute('INSERT INTO legacy_extension VALUES (?,?)', ('preserve', b'\x00original\xff'))
    original = raw_turn(service, legacy_id)
    running = raw_turn(service, running_id)
    service.close()
    # Model a 2.2 profile by removing only the new, unused context schema.
    with sqlite3.connect(service.db_path) as db:
        db.execute('DROP TABLE c23_chat_plans')
        db.execute('DROP INDEX c23_turn_order')
        legacy_schema = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='c6_turns'").fetchone()[0]
    restored = MessengerService(service.key, service.inbox, service.home)
    try:
        assert raw_turn(restored, legacy_id) == original
        assert raw_turn(restored, running_id) == running | {'state': 'interrupted'}
        with restored._db() as db:
            assert db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='c6_turns'").fetchone()[0] == legacy_schema
            assert db.execute('SELECT data FROM legacy_extension WHERE name=?', ('preserve',)).fetchone()[0] == b'\x00original\xff'
            assert db.execute('SELECT COUNT(*) FROM c23_chat_plans').fetchone()[0] == 0
        cr.init_context_requests(restored)
        cr.init_context_requests(restored)
        assert raw_turn(restored, legacy_id) == original
    finally:
        restored.close()


def test_legacy_inspection_does_not_reconstruct_exact_messages_from_digest(service):
    data = message(service)
    payload = {'result': {'response': 'Original answer', 'messages_sha256': '1' * 64,
                          'supplied_notes': [], 'supplied_memory_capsules': []}}
    with service._db() as db:
        db.execute('INSERT INTO c6_turns VALUES (?,?,?,?,?,?)',
                   (data['request_id'], data['thread'], 'Original question', 'done', 1.25, json.dumps(payload)))
    before = raw_turn(service, data['request_id'])
    result = service.chat_action('request', {'request_id': data['request_id']})
    assert result['available'] is False and result['request_id'] == data['request_id']
    assert 'cannot reconstruct' in result['explanation']
    assert 'messages' not in result and 'outgoing_request' not in result
    assert raw_turn(service, data['request_id']) == before
    with pytest.raises(ValueError, match='not found'):
        service.chat_action('request', {'request_id': uuid.uuid4().hex})


def test_pagination_integration_preserves_default_latest_100_and_reaches_older_records(service):
    data = message(service)
    expected = [f'{i:032x}' for i in range(103)]
    with service._db() as db:
        db.executemany('INSERT INTO c6_turns VALUES (?,?,?,?,?,?)', [
            (ident, data['thread'], f'Question {i}', 'done', 1.25, json.dumps({'response': i}))
            for i, ident in enumerate(expected)
        ])
    latest = service.thread(data['thread'])
    assert latest == service.chat_action('view', {'thread': data['thread']})
    assert [turn['id'] for turn in latest['turns']] == expected[3:]
    assert latest['pagination']['limit'] == 100
    older = service.chat_action('view', {'thread': data['thread'],
                                        'before': latest['pagination']['next_before'], 'limit': 100})
    assert [turn['id'] for turn in older['turns']] == expected[:3]
    assert older['pagination']['total'] == 103 and older['pagination']['has_more'] is False


def test_fresh_profile_and_plan_inspection_do_not_enable_remote_capabilities(service, monkeypatch):
    calls = forbid_inference(monkeypatch)
    assert service.listener is None
    assert service.settings['resume_listener'] is False
    assert service.approval_clients() == []
    with service._db() as db:
        assert db.execute('SELECT COUNT(*) FROM c23_chat_plans').fetchone()[0] == 0
    data = message(service)
    plan = service.chat_action('plan', data)
    assert service.chat_action('request', {'request_id': data['request_id']}) == plan
    channel = service.channel(service.thread(data['thread'])['channel'])
    assert channel['policy']['send_to'] == []
    assert channel['policy']['receive_from'] == []
    assert channel['policy']['use_in_chat'] is False
    assert service.listener is None and service.contacts() == []
    for call in calls.values():
        call.assert_not_called()
