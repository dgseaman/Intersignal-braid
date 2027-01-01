"""Compare saved request bytes with unmodified production adapter serializers.

Only HTTP transport is replaced: urllib Request construction, JSON serialization,
stream parsing, and the service's prepare/send lifecycle execute normally.
"""
import copy
import hashlib
import io
import json
from email.message import Message
from unittest.mock import Mock

import pytest

from braid_client import channel_chat as cc
from braid_client import inference
from braid_client.ollama_adapter import OllamaClient
from tests.test_inference195 import service, request


class Response(io.BytesIO):
    def __init__(self, raw, content_type):
        super().__init__(raw)
        self.headers = Message()
        self.headers['Content-Type'] = content_type


class CapturingOpener:
    def __init__(self, service, request_id, raw, content_type):
        self.service = service
        self.request_id = request_id
        self.raw = raw
        self.content_type = content_type
        self.requests = []

    def open(self, request, *, timeout):
        # Inspect the durable record at the actual HTTP request boundary.
        record = self.service.chat_action('request', {'request_id': self.request_id})
        assert record['status'] == 'dispatching'
        assert record['outgoing_request']['body_json'].encode('utf-8') == request.data
        self.requests.append(request)
        return Response(self.raw, self.content_type)


@pytest.mark.parametrize('backend,stream', [
    ('ollama', False), ('ollama', True), ('openai', False), ('openai', True),
])
def test_saved_body_matches_actual_adapter_request_bytes(service, monkeypatch, backend, stream):
    s = service
    secret = 'fixture-key-excluded-from-inspection'
    s.save_inference_settings({'openai_api_key': secret})
    q = request(s, backend=backend, model='fixture-local:latest',
                question='Continue 日本語 🧶.\nKeep "quotes", tabs\tand backslashes \\ exact.')
    plan = s.chat_action('plan', {**q, 'stream': stream})
    snapshot = copy.deepcopy(plan)
    answer = 'A fixture answer with 日本語 🧶.'
    if backend == 'ollama':
        client = OllamaClient(s._inference_config()['ollama_base_url'])
        # Locality/model identity is a separate contract; serializer is untouched.
        monkeypatch.setattr(client, 'inspect_local_model', Mock(return_value={}))
        monkeypatch.setattr(client, 'model_digest', Mock(return_value='a' * 64))
        monkeypatch.setattr(cc, 'OllamaClient', lambda *args, **kwargs: client)
        if stream:
            raw = (json.dumps({'message': {'content': answer}, 'done': True}, ensure_ascii=False) + '\n').encode('utf-8')
            content_type = 'application/x-ndjson'
        else:
            raw = json.dumps({'message': {'content': answer}}, ensure_ascii=False).encode('utf-8')
            content_type = 'application/json'
    else:
        client = inference.OpenAICompatibleClient(s._inference_config()['openai_base_url'], secret)
        monkeypatch.setattr(inference, 'OpenAICompatibleClient', lambda *args, **kwargs: client)
        event = {'choices': [{'index': 0, 'delta': {'content': answer}, 'finish_reason': 'stop'}]}
        raw = ('data: ' + json.dumps(event, ensure_ascii=False) + '\n\ndata: [DONE]\n\n').encode('utf-8')
        content_type = 'text/event-stream'
    capture = CapturingOpener(s, q['request_id'], raw, content_type)
    client._opener = capture
    chunks = []
    turn = s.chat_turn({**q, 'plan_id': plan['plan_id']}, on_token=chunks.append if stream else None)
    assert turn['state'] == 'done' and turn['payload']['result']['response'] == answer
    assert len(capture.requests) == 1
    actual = capture.requests[0]
    expected = snapshot['outgoing_request']
    assert actual.get_method() == expected['method'] == 'POST'
    assert actual.full_url == expected['url']
    assert actual.data == expected['body_json'].encode('utf-8')
    assert hashlib.sha256(actual.data).hexdigest() == expected['body_sha256']
    assert len(actual.data) == expected['body_utf8_bytes']
    # Verify this exercised literal Unicode rather than an ASCII-only fixture.
    assert '日本語 🧶'.encode('utf-8') in actual.data
    assert json.loads(actual.data) == expected['body']
    final = s.chat_action('request', {'request_id': q['request_id']})
    assert final['status'] == 'completed'
    assert final['outgoing_request'] == expected
    assert 'fixture-key-excluded-from-inspection' not in json.dumps(final)
    if backend == 'openai':
        assert actual.get_header('Authorization') == 'Bearer ' + secret
        assert json.loads(actual.data)['stream'] is True
    if stream:
        assert ''.join(chunks) == answer
