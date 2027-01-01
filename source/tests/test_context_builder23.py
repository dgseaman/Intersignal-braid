"""Actual prompt planning: exact captured messages, explicit omissions, no LLM."""
import copy
import hashlib
from unittest.mock import Mock

import pytest

import braid_client.channel_chat as cc
from braid_client.channel_protocol import canonical


class Recorder:
    def __init__(self, events=None):
        self.events = events if events is not None else []
        self.messages = None

    def model_digest(self, model):
        self.events.append('digest')
        return 'a' * 64

    def chat(self, model, messages, **options):
        self.events.append('completion')
        self.messages = copy.deepcopy(messages)
        return {'message': {'content': 'Acknowledged.'}}

    def stream_chat(self, model, messages, **options):
        self.events.append('completion')
        self.messages = copy.deepcopy(messages)
        yield 'Ack'
        yield 'nowledged.'


def turn(number, *, question=None, response=None, notes=None, memory=None):
    return {'id': f'{number:032x}', 'question': question or f'Question {number}',
            'payload': {'result': {'response': response or f'Answer {number}',
                                   'supplied_notes': notes or [],
                                   'supplied_memory_capsules': memory or []}}}


def prepare(tmp_path, *, history=None, **changes):
    return cc.prepare_channel_chat(storage_dir=tmp_path, question='Continue 日本語 🧶.',
                                   embedding_model='fixture-embedding', objects=set(), labels={},
                                   history=history or [], **changes)


def query(tmp_path, recorder, *, prepared_context=None, **changes):
    return cc.query_channel_chat(storage_dir=tmp_path, question='Continue 日本語 🧶.',
                                embedding_model='fixture-embedding', completion_model='fixture-model',
                                objects=set(), labels={}, history=[], completion_client=recorder,
                                prepared_context=prepared_context, **changes)


def test_empty_scope_plan_is_deterministic_and_does_not_inspect_completion(tmp_path, monkeypatch):
    client = Mock(side_effect=AssertionError('Planning must not construct a completion client.'))
    monkeypatch.setattr(cc, 'OllamaClient', client)
    first = prepare(tmp_path)
    assert first == prepare(tmp_path)
    client.assert_not_called()
    manifest = first['context_manifest']
    assert manifest['messages_sha256'] == hashlib.sha256(canonical(first['messages'])).hexdigest()
    assert manifest['messages_utf8_bytes'] == len(canonical(first['messages']))
    assert manifest['messages_content_utf8_bytes'] == sum(len(m['content'].encode('utf-8')) for m in first['messages'])
    assert first['messages'][-1]['content'].endswith('CURRENT QUESTION:\nContinue 日本語 🧶.')
    assert manifest['history']['total_turn_count'] == 0


def test_twenty_fifth_saved_turn_has_an_explicit_omission_record(tmp_path):
    history = [turn(i) for i in range(1, 26)]
    original = copy.deepcopy(history)
    plan = prepare(tmp_path, history=history)
    record = plan['context_manifest']['history']
    assert record['included_turn_ids'] == [t['id'] for t in history[1:]]
    assert record['history_message_count'] == 48
    assert record['omitted_turns'] == [{'id': history[0]['id'], 'reason': 'turn_limit',
                                      'explanation': cc._OMISSION_EXPLANATIONS['turn_limit']}]
    assert record['total_turn_count'] == 25 and record['omitted_turn_count'] == 1
    assert history == original


def test_byte_boundary_explains_oversized_turn_and_older_contiguous_history(tmp_path):
    history = [turn(1), turn(2, response='é' * 6100), turn(3)]
    plan = prepare(tmp_path, history=history)
    record = plan['context_manifest']['history']
    assert record['included_turn_ids'] == [history[2]['id']]
    assert [item['reason'] for item in record['omitted_turns']] == ['older_history_after_boundary', 'history_byte_budget']
    assert record['omitted_turns'][0]['boundary_turn_id'] == history[1]['id']
    assert record['omitted_turns'][0]['boundary_reason'] == 'history_byte_budget'
    assert plan['context_manifest']['budgets']['history_utf8_bytes'] == len('Question 3Answer 3'.encode())


def test_preexcluded_history_is_accounted_even_when_no_eligible_turns(tmp_path):
    omissions = [{'id': '1' * 32, 'reason': 'scope_changed', 'explanation': 'Permissions differ.'}]
    plan = prepare(tmp_path, history_omissions=omissions)
    record = plan['context_manifest']['history']
    assert record['total_turn_count'] == record['omitted_turn_count'] == 1
    assert record['history_message_count'] == 0
    assert record['omitted_turns'] == omissions
    record['omitted_turns'][0]['explanation'] = 'Changed copy'
    assert omissions[0]['explanation'] == 'Permissions differ.'


def test_memory_change_and_unavailable_source_have_specific_reasons(tmp_path):
    changed = prepare(tmp_path, history=[turn(1, memory=[{'id': 'old'}])])
    assert changed['context_manifest']['history']['omitted_turns'][0]['reason'] == 'memory_changed'
    note = {'atom_id': 'atom', 'text': 'Secret old evidence', 'sources': [{'object_digest': 'revoked'}]}
    gone = prepare(tmp_path, history=[turn(2, notes=[note])])
    assert gone['context_manifest']['history']['omitted_turns'][0]['reason'] == 'source_unavailable'
    assert all('Secret old evidence' not in m['content'] for m in gone['messages'])


def test_evidence_budget_boundary_preserves_source_integrity(monkeypatch):
    monkeypatch.setattr(cc, 'CONTEXT_BYTES', 10)
    note = {'atom_id': 'old', 'text': '123456', 'sources': [{'object_digest': 'allowed'}]}
    by_id, messages, included, omitted, size = cc._plan_history(
        history=[turn(1, notes=[note])], notes_by_id={'new': {'atom_id': 'new', 'text': 'abcdef'}},
        verified_atoms={'allowed': {'old': '123456'}}, memory_capsules=[])
    assert messages == included == [] and size == 0
    assert omitted[0]['reason'] == 'evidence_byte_budget'
    assert set(by_id) == {'new'}


@pytest.mark.parametrize('backend', ['ollama', 'openai'])
def test_captured_request_matches_frozen_plan_before_any_completion(tmp_path, monkeypatch, backend):
    prepared = prepare(tmp_path, history=[turn(1)])
    frozen = copy.deepcopy(prepared)
    events = []
    recorder = Recorder(events)
    monkeypatch.setattr(cc, 'prepare_channel_chat', Mock(side_effect=AssertionError('A prepared request must not be replanned.')))

    def persisted(plan):
        events.append('persisted')
        assert plan == frozen
        # The persistence callback cannot change what is sent.
        plan['messages'][-1]['content'] = 'Mutated callback copy'

    result = query(tmp_path, recorder, prepared_context=prepared, completion_backend=backend, on_plan=persisted)
    assert events == (['persisted', 'digest', 'completion'] if backend == 'ollama' else ['persisted', 'completion'])
    assert recorder.messages == frozen['messages'] == result['exact_messages']
    assert result['messages_sha256'] == hashlib.sha256(canonical(recorder.messages)).hexdigest()
    assert prepared == frozen


def test_persistence_failure_prevents_model_identity_and_completion_calls(tmp_path):
    recorder = Recorder()

    def unavailable(_):
        raise OSError('Storage unavailable')

    with pytest.raises(OSError, match='Storage unavailable'):
        query(tmp_path, recorder, prepared_context=prepare(tmp_path), on_plan=unavailable)
    assert recorder.events == []


def test_changed_prepared_messages_fail_before_inference(tmp_path):
    plan = prepare(tmp_path)
    plan['messages'][-1]['content'] += 'Changed'
    recorder = Recorder()
    with pytest.raises(ValueError, match='context changed'):
        query(tmp_path, recorder, prepared_context=plan)
    assert recorder.events == []


def test_failed_completion_keeps_the_preinference_snapshot_available(tmp_path):
    recorder = Recorder()
    recorder.chat = Mock(side_effect=RuntimeError('Model stopped'))
    snapshots = []
    with pytest.raises(RuntimeError, match='Model stopped'):
        query(tmp_path, recorder, prepared_context=prepare(tmp_path), on_plan=snapshots.append)
    assert len(snapshots) == 1
    assert snapshots[0]['context_manifest']['messages_sha256'] == hashlib.sha256(canonical(snapshots[0]['messages'])).hexdigest()


def test_scope_is_rechecked_between_persistence_and_generation(tmp_path):
    recorder = Recorder()
    checks = []

    def scope():
        checks.append(True)
        if len(checks) == 2:
            raise ValueError('Permissions changed')

    with pytest.raises(ValueError, match='Permissions changed'):
        query(tmp_path, recorder, prepared_context=prepare(tmp_path), on_plan=lambda _: None, check_scope=scope)
    assert recorder.events == []


def test_stream_uses_exact_prepared_context_and_rechecks_each_delta(tmp_path):
    plan = prepare(tmp_path)
    recorder = Recorder()
    shown = []
    checks = []
    result = query(tmp_path, recorder, prepared_context=plan, completion_backend='openai',
                   on_token=shown.append, check_scope=lambda: checks.append(True))
    assert recorder.messages == plan['messages'] == result['exact_messages']
    assert ''.join(shown) == result['response'] == 'Acknowledged.'
    assert len(checks) == 5  # Before persistence, after persistence, before call, and both deltas.
