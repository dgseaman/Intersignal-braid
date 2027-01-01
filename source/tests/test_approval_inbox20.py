"""2.0 review boundary: real storage, explicit grants, and loopback mTLS.

Fixture embeddings are synthetic; no named external MCP host or physical rig
compatibility is asserted by these backend tests.
"""
import json
import sqlite3
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519

from braid_client.approval_inbox import APPROVAL_TOOLS
from braid_client.messenger import MessengerService
from tests.test_v1_7_0a4_messenger import services, route, approve


@pytest.fixture
def service(tmp_path):
    s = MessengerService(ed25519.Ed25519PrivateKey.generate(), tmp_path/'inbox', tmp_path/'desk')
    yield s
    s.close()


def grant(s, *, tools=None, channels=None, rigs=None):
    return s.approval_grant_client('Test agent', tools=list(APPROVAL_TOOLS) if tools is None else tools,
                                   channels=channels or [], rigs=rigs or [], confirmed=True)


def proposed(s, token, channel, key='request-1', text='A model proposed this exact note.'):
    return s.approval_tool(token, 'propose_note', {'channel_id': channel, 'text': text, 'request_key': key})


def stored_contact_fixture(s):
    """Synthetic approved-contact metadata, used only when transport is mocked."""
    ident = 'e'*64
    with s._db() as db:
        db.execute('INSERT INTO contacts VALUES (?,?)', (ident, json.dumps({'id': ident, 'name': 'Metadata fixture'})))
    return ident


def test_default_deny_unknown_revoked_and_tool_scope(service):
    s = service
    with pytest.raises(PermissionError):
        s.approval_tool('unknown-token-which-is-long-enough', 'discover_authorized', {})
    g = grant(s, tools=[])
    assert s.approval_allowed_tools(g['token']) == []
    with pytest.raises(PermissionError):
        s.approval_tool(g['token'], 'discover_authorized', {})
    s.approval_revoke_client(g['client']['id'], confirmed=True)
    with pytest.raises(PermissionError):
        s.approval_allowed_tools(g['token'])


def test_local_grants_require_confirmation_and_no_wildcards(service):
    with pytest.raises(ValueError):
        service.approval_grant_client('Agent', tools=['discover_authorized'])
    for kwargs in ({'tools': ['*']}, {'channels': ['*']}, {'rigs': ['*']}, {'tools': 'discover_authorized'}, {'tools': ['request_status']*2}):
        with pytest.raises(ValueError):
            service.approval_grant_client('Agent', confirmed=True, **kwargs)
    assert service.approval_clients() == []


def test_tokens_are_one_time_and_audit_is_content_free_append_only(service):
    g = grant(service)
    safe = json.dumps(service.approval_clients())
    assert g['token'] not in safe and 'token_hash' not in safe
    with service._db() as db:
        assert g['token'] not in db.execute('SELECT token_hash FROM ap20_clients').fetchone()[0]
        assert g['token'] not in json.dumps([tuple(r) for r in db.execute('SELECT * FROM ap20_audit')])
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE ap20_audit SET event='forged'")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute('DELETE FROM ap20_audit')


def test_discovery_is_explicit_metadata_only_and_one_rig_works(service):
    a, b = service.create_channel('Visible'), service.create_channel('Private name')
    g = grant(service, channels=[a['id']])
    result = service.approval_tool(g['token'], 'discover_authorized', {})
    assert result['local_rig']['id'] == service.fingerprint
    assert result['rigs'] == [] and result['contexts'] == []
    assert result['channels'] == [{'id': a['id'], 'name': 'Visible'}]
    assert b['id'] not in json.dumps(result)
    assert 'route_path' not in json.dumps(result) and 'public_key' not in json.dumps(result)


def test_only_explicitly_pinned_context_can_be_read_and_revoke_is_live(service):
    ch = service.create_channel('Workspace')
    service.new_note(ch['id'], 'Existing private note must not be read.')
    a, b = grant(service, channels=[ch['id']]), grant(service, channels=[ch['id']])
    ctx = service.approval_grant_context(a['client']['id'], ch['id'], 'Selected excerpt', 'Only these words.', confirmed=True)
    result = service.approval_tool(a['token'], 'read_permitted_context', {'context_id': ctx['id']})
    assert result['text'] == 'Only these words.'
    assert 'Existing private' not in json.dumps(result)
    with pytest.raises(PermissionError):
        service.approval_tool(b['token'], 'read_permitted_context', {'context_id': ctx['id']})
    service.approval_revoke_context(ctx['id'], confirmed=True)
    with pytest.raises(PermissionError):
        service.approval_tool(a['token'], 'read_permitted_context', {'context_id': ctx['id']})
    assert service.approval_tool(a['token'], 'discover_authorized', {})['contexts'] == []


def test_proposals_and_rejection_have_no_publish_send_or_note_side_effect(service, monkeypatch):
    ch = service.create_channel('Review')
    g = grant(service, channels=[ch['id']])
    send, publish, new_note = Mock(), Mock(), Mock()
    monkeypatch.setattr(service, 'send', send)
    monkeypatch.setattr(service, 'publish_note', publish)
    monkeypatch.setattr(service, 'new_note', new_note)
    p = proposed(service, g['token'], ch['id'])
    assert p['state'] == 'awaiting_approval'
    assert [e['event'] for e in p['events']] == ['proposed', 'awaiting_approval']
    assert p['provenance']['source'] == 'mcp_client'
    assert p['provenance']['content_trust'] == 'untrusted_external_output'
    assert 'text' not in p
    r = service.approval_review(p['id'], 'reject', confirmed=True)
    assert r['state'] == 'rejected'
    assert service.approval_review(p['id'], 'reject', confirmed=True)['state'] == 'rejected'
    assert all(not step['observed'] for step in r['handoff_steps'][2:])
    send.assert_not_called(); publish.assert_not_called(); new_note.assert_not_called()


def test_human_approval_creates_exact_local_draft_without_publishing(service, monkeypatch):
    ch = service.create_channel('Review')
    g = grant(service, channels=[ch['id']])
    publish = Mock(side_effect=AssertionError('No publication during approval'))
    monkeypatch.setattr(service, 'publish_note', publish)
    p = proposed(service, g['token'], ch['id'])
    with pytest.raises(ValueError):
        service.approval_review(p['id'], 'approve')
    r = service.approval_review(p['id'], 'approve', confirmed=True)
    note = service.get_note(r['note_id'])
    assert r['state'] == 'approved_draft' and note['state'] == 'draft'
    assert note['text'] == 'A model proposed this exact note.'
    assert service.approval_review(p['id'], 'approve', confirmed=True)['note_id'] == note['id']
    publish.assert_not_called()


def test_request_keys_are_idempotent_bound_to_content_and_own_status_only(service):
    ch = service.create_channel('Review')
    a, b = grant(service, channels=[ch['id']]), grant(service, channels=[ch['id']])
    first = proposed(service, a['token'], ch['id'])
    assert proposed(service, a['token'], ch['id'])['id'] == first['id']
    with pytest.raises(ValueError):
        proposed(service, a['token'], ch['id'], text='Changed material')
    with pytest.raises(PermissionError):
        service.approval_tool(b['token'], 'request_status', {'request_id': first['id']})
    assert service.approval_tool(a['token'], 'request_status', {'request_id': first['id']})['state'] == 'awaiting_approval'
    assert len(service.approval_proposals()) == 1


def test_concurrent_submission_and_approval_create_one_request_and_note(service):
    ch = service.create_channel('Review')
    g = grant(service, channels=[ch['id']])
    with ThreadPoolExecutor(max_workers=6) as pool:
        proposals = list(pool.map(lambda _: proposed(service, g['token'], ch['id']), range(12)))
    assert len({p['id'] for p in proposals}) == 1
    with ThreadPoolExecutor(max_workers=6) as pool:
        approvals = list(pool.map(lambda _: service.approval_review(proposals[0]['id'], 'approve', confirmed=True), range(12)))
    assert len({p['note_id'] for p in approvals}) == 1
    assert len(service.channel_view(ch['id'])['notes']) == 1


def test_channel_pause_and_client_revoke_prevent_approval(service):
    ch = service.create_channel('Review')
    g = grant(service, channels=[ch['id']])
    p = proposed(service, g['token'], ch['id'])
    service.update_channel(ch['id'], {'paused': True}, ch['revision'])
    with pytest.raises(PermissionError):
        proposed(service, g['token'], ch['id'], key='another')
    with pytest.raises(ValueError):
        service.approval_review(p['id'], 'approve', confirmed=True)
    service.approval_revoke_client(g['client']['id'], confirmed=True)
    with pytest.raises(ValueError):
        service.approval_review(p['id'], 'approve', confirmed=True)
    assert service.approval_review(p['id'], 'reject', confirmed=True)['state'] == 'rejected'


@pytest.mark.parametrize('tool,args', [
    ('discover_authorized', {'path': '/etc/passwd'}),
    ('read_permitted_context', {'context_id': '../../etc/passwd'}),
    ('propose_handoff', {'rig_id': 'f'*64, 'text': 'x', 'request_key': 'x'}),
    ('request_status', {'request_id': 'f'*32, 'client_id': 'attacker'}),
])
def test_bad_scope_and_extra_parameters_cannot_escape_boundary(service, tool, args):
    g = grant(service)
    with pytest.raises((ValueError, PermissionError)):
        service.approval_tool(g['token'], tool, args)


def test_real_loopback_handoff_requires_second_human_action_and_records_receipt(services):
    a, b = services
    approve(a, b)
    approve(b, a)
    b.start_listener()
    g = grant(a, rigs=[b.fingerprint])
    p = a.approval_tool(g['token'], 'propose_handoff', {'rig_id': b.fingerprint, 'text': 'Reviewed cross-rig handoff.', 'request_key': 'send-1'})
    assert a.messages() == [] and b.messages() == []
    approved = a.approval_review(p['id'], 'approve', confirmed=True)
    assert approved['state'] == 'approved'
    assert a.messages() == [] and b.messages() == []
    result = a.approval_send(p['id'], confirmed=True)
    assert result['state'] == 'accepted'
    assert result['delivery']['receiver_committed']
    assert result['delivery']['receiver_indexed']
    assert [s['observed'] for s in result['handoff_steps']] == [True, True, True, True, True, False]
    assert result['delivery']['chat_availability'] == 'unobserved_receiver_permission'
    assert len(b.messages()) == 1
    with pytest.raises(ValueError):
        a.approval_send(p['id'], confirmed=True)
    assert len(b.messages()) == 1


def test_revoked_handoff_cannot_send_and_rejected_handoff_has_no_network(service, monkeypatch):
    a, rig = service, stored_contact_fixture(service)
    send = Mock(side_effect=AssertionError('Transport must not be called'))
    monkeypatch.setattr(a, 'send', send)
    g = grant(a, rigs=[rig])
    p = a.approval_tool(g['token'], 'propose_handoff', {'rig_id': rig, 'text': 'Review first.', 'request_key': 'send-1'})
    a.approval_review(p['id'], 'approve', confirmed=True)
    a.approval_revoke_client(g['client']['id'], confirmed=True)
    with pytest.raises(ValueError):
        a.approval_send(p['id'], confirmed=True)
    active = grant(a, rigs=[rig])
    rejected = a.approval_tool(active['token'], 'propose_handoff', {'rig_id': rig, 'text': 'Human declines this.', 'request_key': 'send-2'})
    a.approval_review(rejected['id'], 'reject', confirmed=True)
    with pytest.raises(ValueError):
        a.approval_send(rejected['id'], confirmed=True)
    send.assert_not_called()


def test_unknown_transport_outcome_never_creates_success_or_retries(service, monkeypatch):
    a, rig = service, stored_contact_fixture(service)
    send = Mock(return_value={'stage': 'outcome_unknown', 'error': 'Sensitive internal detail'})
    monkeypatch.setattr(a, 'send', send)
    g = grant(a, rigs=[rig])
    p = a.approval_tool(g['token'], 'propose_handoff', {'rig_id': rig, 'text': 'Review first.', 'request_key': 'send-1'})
    a.approval_review(p['id'], 'approve', confirmed=True)
    result = a.approval_send(p['id'], confirmed=True)
    assert result['state'] == 'outcome_unknown'
    assert not any(s['observed'] for s in result['handoff_steps'][2:])
    assert 'Sensitive internal detail' not in json.dumps(result)
    with pytest.raises(ValueError):
        a.approval_send(p['id'], confirmed=True)
    assert send.call_count == 1


def test_restart_preserves_proposals_and_marks_interrupted_send_unknown(service):
    s, rig = service, stored_contact_fixture(service)
    g = grant(s, rigs=[rig])
    p = s.approval_tool(g['token'], 'propose_handoff', {'rig_id': rig, 'text': 'Review first.', 'request_key': 'send-1'})
    s.approval_review(p['id'], 'approve', confirmed=True)
    with s._db() as db:
        db.execute("UPDATE ap20_requests SET state='sending' WHERE id=?", (p['id'],))
    s._init_approval_inbox()
    result = s.approval_tool(g['token'], 'request_status', {'request_id': p['id']})
    assert result['state'] == 'outcome_unknown'
    assert not any(step['observed'] for step in result['handoff_steps'][2:])
    with pytest.raises(ValueError):
        s.approval_send(p['id'], confirmed=True)


def test_contradictory_rejection_receipt_cannot_become_acceptance(service, monkeypatch):
    s, rig = service, stored_contact_fixture(service)
    g = grant(s, rigs=[rig])
    p = s.approval_tool(g['token'], 'propose_handoff', {'rig_id': rig, 'text': 'Review first.', 'request_key': 'send-1'})
    s.approval_review(p['id'], 'approve', confirmed=True)
    monkeypatch.setattr(s, 'send', Mock(return_value={'stage': 'rejected', 'receipt': {'accepted': False, 'phase_b_committed': True, 'field_indexed': True}}))
    result = s.approval_send(p['id'], confirmed=True)
    assert result['state'] == 'delivery_rejected'
    assert result['delivery']['stage'] == 'rejected'
    assert not result['delivery']['receiver_committed']
    assert not result['handoff_steps'][4]['observed']


def test_durable_preflight_failure_stays_failed_after_send_exception(service, monkeypatch):
    s, rig = service, stored_contact_fixture(service)
    g = grant(s, rigs=[rig])
    p = s.approval_tool(g['token'], 'propose_handoff', {'rig_id': rig, 'text': 'Review first.', 'request_key': 'send-1'})
    s.approval_review(p['id'], 'approve', confirmed=True)
    original_send = s.send
    def failing_response(*args, **kwargs):
        # Real messenger preflight: synthetic contact has no TLS capability,
        # so the durable result proves failure before any transport starts.
        failed = original_send(*args, **kwargs)
        assert failed['stage'] == 'failed'
        raise RuntimeError('Response processing failed after durable preflight result')
    monkeypatch.setattr(s, 'send', failing_response)
    result = s.approval_send(p['id'], confirmed=True)
    assert result['state'] == 'failed' and result['delivery']['stage'] == 'failed'
    assert not any(step['observed'] for step in result['handoff_steps'][2:])


def test_old_pending_request_remains_visible_after_large_terminal_history(service):
    s = service
    ch = s.create_channel('Review')
    g = grant(s, channels=[ch['id']])
    pending = proposed(s, g['token'], ch['id'])
    with s._db() as db:
        # Synthetic retained history, without making hundreds of user actions.
        for i in range(550):
            ident = uuid.uuid4().hex
            db.execute('INSERT INTO ap20_requests(id,client,request_key,material_hash,kind,target,title,text,state,created,updated) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                       (ident, g['client']['id'], 'history-'+str(i), 'f'*64, 'note', ch['id'], 'Completed', 'Old rejected text.', 'rejected', time.time()+i, time.time()+i))
    visible = s.approval_proposals()
    assert len(visible) == 500 and visible[0]['id'] == pending['id']
    assert s.approval_review(pending['id'], 'reject', confirmed=True)['state'] == 'rejected'
