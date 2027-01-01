"""A reviewed source snapshot cannot bypass current bundle integrity checks."""
import json
import shutil
import time
import uuid
from unittest.mock import Mock

import pytest

from braid_client import inference
from braid_client import semantic_field as sf
from tests.test_inference195 import service, request
from tests.test_v1_7_0_semantic_field import FakeFieldClient, MODEL_A, _publish_field


@pytest.fixture
def reviewed_source(service, monkeypatch):
    s = service
    client = FakeFieldClient()
    monkeypatch.setattr(sf, 'OllamaClient', lambda *args, **kwargs: client)
    s.settings['embed_model'] = MODEL_A
    label = 'context-plan-source'
    object_digest = _publish_field(s.inbox, label=label,
        material='The Finch thermal threshold is 73.', client=client)[0]
    channel = s.create_channel('Exact source continuity')
    s.update_channel(channel['id'], {'use_in_chat': True}, channel['revision'])
    with s._db() as db:
        db.execute('INSERT INTO c6_objects VALUES (?,?,?,?,?,?,?)',
                   (object_digest, channel['id'], uuid.uuid4().hex, s.fingerprint, 1, time.time(), '{}'))
    q = request(s, channel, use_shared=True, question='What is the Finch thermal threshold?')
    plan = s.chat_action('plan', {**q, 'stream': False})
    assert plan['context_manifest']['supplied_notes']
    assert '73' in plan['messages'][-1]['content']
    return s, q, plan, s.inbox / 'semantic' / object_digest, label, client


@pytest.mark.parametrize('change', ['tamper_atoms', 'missing_manifest', 'missing_bundle', 'valid_replacement'])
def test_changed_source_rejects_reviewed_request_before_any_completion(reviewed_source, monkeypatch, change):
    s, q, plan, bundle, label, embedding = reviewed_source
    complete = Mock(side_effect=AssertionError('Changed sources must fail before constructing the completion client.'))
    monkeypatch.setattr(inference, 'OpenAICompatibleClient', complete)
    if change == 'tamper_atoms':
        atoms = bundle / sf.FIELD_ATOMS_FILE
        original = atoms.read_text()
        assert '73' in original
        atoms.write_text(original.replace('73', '75'))
    elif change == 'missing_manifest':
        (bundle / sf.FIELD_MANIFEST_FILE).unlink()
    elif change == 'missing_bundle':
        shutil.rmtree(bundle)
    else:
        # A correctly rebuilt field at the same fixture object path still has
        # different source text; integrity-valid does not mean review-valid.
        shutil.rmtree(bundle)
        _publish_field(s.inbox, label=label,
            material='The Finch thermal threshold is 75.', client=embedding)
        current = sf.load_semantic_field_bundle(storage_dir=s.inbox, object_digest=bundle.name)
        assert any('75' in atom['text'] for atom in current.atoms)
    with pytest.raises(ValueError, match='context source'):
        s.chat_turn({**q, 'plan_id': plan['plan_id']})
    complete.assert_not_called()
    assert not s.thread(q['thread'])['turns']
    saved = s.chat_action('request', {'request_id': q['request_id']})
    assert saved['status'] == 'prepared'
    assert saved['messages'] == plan['messages']
    assert saved['outgoing_request'] == plan['outgoing_request']


def test_source_tampering_during_completion_withholds_answer_and_retains_exact_plan(reviewed_source, monkeypatch):
    s, q, plan, bundle, _, _ = reviewed_source

    def changed_during_completion(model, messages, **options):
        atoms = bundle / sf.FIELD_ATOMS_FILE
        atoms.write_text(atoms.read_text().replace('73', '75'))
        return {'message': {'content': 'A synthetic draft, never publishable.'}}

    completion = Mock()
    completion.chat.side_effect = changed_during_completion
    monkeypatch.setattr(inference, 'OpenAICompatibleClient', lambda *args, **kwargs: completion)
    with pytest.raises(ValueError, match='context source'):
        s.chat_turn({**q, 'plan_id': plan['plan_id']})
    completion.chat.assert_called_once()
    turn = s.thread(q['thread'])['turns'][-1]
    assert turn['state'] == 'error' and 'result' not in turn['payload']
    saved = s.chat_action('request', {'request_id': q['request_id']})
    assert saved['status'] == 'failed'
    assert saved['messages'] == plan['messages']
    assert saved['outgoing_request'] == plan['outgoing_request']
    assert 'synthetic draft' not in json.dumps(turn)
