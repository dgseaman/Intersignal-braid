"""Additive local/LAN OpenAI-compatible completion transport.

Embedding spaces, signed transport, and Ollama locality checks remain separate.
An endpoint/model identity is a label, never a claim about model weights or truth.
"""
from __future__ import annotations
import http.client
import ipaddress
import json
import math
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from .ollama_adapter import OllamaClient, _validate_loopback_url, _model_name, _NoRedirectHandler, MAX_GENERATED_TEXT_CHARS

DEFAULT_OPENAI_URL = 'http://127.0.0.1:8000/v1'
MAX_BODY = 4 * 1024 * 1024
MAX_STREAM_BYTES = 16 * 1024 * 1024
BACKENDS = ('ollama', 'openai')


def _local_address(value):
    address = ipaddress.ip_address(value.split('%', 1)[0])
    if address.version == 4:
        return address.is_loopback or address.is_link_local or any(address in ipaddress.ip_network(n) for n in ('10.0.0.0/8', '172.16.0.0/12', '192.168.0.0/16'))
    if address.ipv4_mapped:
        return _local_address(str(address.ipv4_mapped))
    return address.is_loopback or address.is_link_local or address in ipaddress.ip_network('fc00::/7')


def validate_openai_url(value):
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) < 33 or ord(c) == 127 for c in value):
        raise ValueError('Enter an HTTP or HTTPS address for your local or LAN inference server.')
    parsed = urllib.parse.urlsplit(value)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError('Inference server port must be from 1 through 65535.') from exc
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or port == 0:
        raise ValueError('Enter an HTTP or HTTPS address for your local or LAN inference server.')
    if parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment or '%' in parsed.netloc:
        raise ValueError('Use a server address without credentials, query parameters, or fragments. Enter a key in the API key field.')
    try:
        address = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        if not all(c.isalnum() or c in '.-' for c in parsed.hostname):
            raise ValueError('Invalid inference server hostname.')
    else:
        if not _local_address(str(address)):
            raise ValueError('Choose a local or private LAN inference server address.')
    path = parsed.path.rstrip('/')
    if path.endswith('/chat/completions') or path.endswith('/models'):
        raise ValueError('Enter the server base URL, such as http://mariana.local:8888/v1, without /chat/completions or /models.')
    if not path:
        path = '/v1'
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, '', ''))


def _private_connection(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None, **kwargs):
    """Resolve once and connect to the validated address; ignore environment proxies."""
    host, port = address
    records = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not records or any(not _local_address(r[4][0]) for r in records):
        raise OSError('Inference hostname must resolve only to local or private LAN addresses.')
    last = None
    for family, kind, proto, _, target in records:
        conn = socket.socket(family, kind, proto)
        try:
            if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                conn.settimeout(timeout)
            if source_address:
                conn.bind(source_address)
            conn.connect(target)
            return conn
        except OSError as exc:
            last = exc
            conn.close()
    raise last or OSError('No inference server address is reachable.')


def _connection_factory(cls):
    def create(host, **kwargs):
        from .observe_cancel import checked_connection
        conn = checked_connection(cls)(host, **kwargs)
        conn._create_connection = _private_connection
        return conn
    return create


class _LocalHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, request):
        return self.do_open(_connection_factory(http.client.HTTPConnection), request)


class _LocalHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, request):
        return self.do_open(_connection_factory(http.client.HTTPSConnection), request, context=self._context)


class _RejectedOptions(RuntimeError):
    pass


def _collect_probs(choice, target):
    if target is None:
        return
    info = choice.get('logprobs')
    rows = info.get('content') if isinstance(info, dict) else None
    if isinstance(rows, list):
        for row in rows:
            if len(target) >= 2048:
                break
            if not isinstance(row, dict):
                continue
            token, lp = row.get('token'), row.get('logprob')
            if (isinstance(token, str) and len(token.encode()) <= 128 and
                    type(lp) in (int, float) and -9999 < lp <= 0):
                target.append(dict(token=token, logprob=lp, probability=math.exp(lp)))


class OpenAICompatibleClient:
    def __init__(self, base_url=DEFAULT_OPENAI_URL, api_key='', timeout_seconds=180):
        self.base_url = validate_openai_url(base_url)
        if not isinstance(api_key, str) or len(api_key) > 4096 or any(ord(c) < 32 or ord(c) > 126 for c in api_key):
            raise ValueError('Invalid inference API key.')
        self.api_key = api_key
        self.timeout_seconds = float(timeout_seconds)
        if not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ValueError('Invalid inference timeout.')
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler(), _LocalHTTPHandler(), _LocalHTTPSHandler())

    def _open(self, path, payload=None):
        headers = {'Accept':'text/event-stream' if payload and payload.get('stream') else 'application/json'}
        if self.api_key:
            headers['Authorization'] = 'Bearer ' + self.api_key
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8')
        if data is not None:
            headers['Content-Type'] = 'application/json'
        request = urllib.request.Request(self.base_url + path, data=data, headers=headers)
        try:
            return self._opener.open(request, timeout=self.timeout_seconds)
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            reasons = {401:'The inference server requires a valid API key.', 403:'The inference server denied access. Check its API key and access settings.', 404:'Endpoint or model not found. Check the server base URL and exact model ID.', 429:'The inference server is busy or has reached its request limit. Try again shortly.'}
            if status in (400, 422):
                raise _RejectedOptions(f'Inference server returned HTTP {status}. Check model and request settings.') from None
            if 300 <= status < 400:
                raise RuntimeError('Inference server redirected the request. Use its direct local or LAN API address.') from None
            raise RuntimeError(reasons.get(status, f'Inference server returned HTTP {status}. Check its server log and model configuration.')) from None
        except (OSError, urllib.error.URLError) as exc:
            reason = str(exc)
            if self.api_key:
                reason = reason.replace(self.api_key, '[redacted]')
            raise RuntimeError('Cannot connect to the inference server. Check its address, port, LAN access, and that the server is running. ' + reason[:220]) from None

    def models(self):
        with self._open('/models') as response:
            body = response.read(MAX_BODY + 1)
        if len(body) > MAX_BODY:
            raise RuntimeError('Inference model list is too large.')
        try:
            value = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            raise RuntimeError('Inference server did not return a JSON model list. Check the API base URL.') from None
        if not isinstance(value, dict) or not isinstance(value.get('data'), list):
            raise RuntimeError('Inference server returned an invalid /v1/models response.')
        names = []
        for row in value['data'][:1000]:
            if isinstance(row, dict) and isinstance(row.get('id'), str):
                name = _model_name(row['id'], field='discovery')
                if name not in names:
                    names.append(name)
        return names

    def stream_chat(self, model, messages, *, temperature=0.0, response_format=None,
                    probabilities=None, stream=True, allow_json=False):
        model = _model_name(model, field='chat')
        clean = []
        for message in messages:
            if message.get('role') not in ('system','user','assistant') or not isinstance(message.get('content'), str):
                raise ValueError('Invalid chat message.')
            clean.append({'role':message['role'], 'content':message['content']})
        if not clean:
            raise ValueError('At least one chat message is required.')
        payload = {'model':model, 'messages':clean, 'stream':True, 'temperature':float(temperature)}
        payload['stream'] = stream
        if response_format is not None:
            payload['response_format'] = response_format
        if probabilities is not None:
            payload['logprobs'] = True
        with self._open('/chat/completions', payload) as response:
            content_type = response.headers.get_content_type()
            if (allow_json or not stream) and content_type == 'application/json':
                raw = response.read(MAX_BODY+1)
                if len(raw) > MAX_BODY:
                    raise RuntimeError('Inference response too large.')
                try:
                    obj = json.loads(raw)
                    if 'error' in obj:
                        raise ValueError()
                    choice = obj['choices'][0]
                    text = choice['message']['content']
                    if (not isinstance(text, str) or len(text) > MAX_GENERATED_TEXT_CHARS
                            or choice.get('finish_reason') in ('tool_calls','function_call','content_filter')):
                        raise ValueError()
                except (KeyError, IndexError, ValueError, TypeError, AttributeError):
                    raise RuntimeError('Invalid chat completion JSON.') from None
                _collect_probs(choice, probabilities)
                yield text
                return
            if content_type != 'text/event-stream':
                raise RuntimeError('Inference server did not return streaming chat events. Check its OpenAI-compatible chat endpoint.')
            data = []; event_bytes = 0; consumed = 0; generated = 0; finished = False
            while True:
                line = response.readline(65537)
                if not line:
                    # Complete an otherwise valid last event without a trailing blank line.
                    if data:
                        line = b'\n'
                    else:
                        break
                consumed += len(line)
                if len(line) > 65536 or consumed > MAX_STREAM_BYTES:
                    raise RuntimeError('Inference stream exceeded the response limit.')
                try:
                    line = line.decode('utf-8').rstrip('\r\n')
                except UnicodeDecodeError:
                    raise RuntimeError('Inference stream contains invalid UTF-8.') from None
                if line.startswith('data:'):
                    data.append(line[5:].lstrip(' '))
                    event_bytes += len(line)
                    if event_bytes > MAX_BODY:
                        raise RuntimeError('Inference event is too large.')
                elif not line and data:
                    event = '\n'.join(data); data = []; event_bytes = 0
                    if event == '[DONE]':
                        finished = True
                        break
                    try:
                        value = json.loads(event)
                    except ValueError:
                        raise RuntimeError('Inference server returned a malformed streaming event.') from None
                    if not isinstance(value, dict) or 'error' in value:
                        raise RuntimeError('Inference server reported an error while generating. Check its model configuration and log.')
                    choices = value.get('choices')
                    if not isinstance(choices, list):
                        raise RuntimeError('Inference stream is missing chat choices.')
                    for choice in choices:
                        if not isinstance(choice, dict) or choice.get('index', 0) != 0:
                            continue
                        if choice.get('finish_reason') is not None:
                            if choice['finish_reason'] in ('tool_calls','function_call','content_filter'):
                                raise RuntimeError('The model did not finish a text response. Braid Chat does not execute model tool calls.')
                            finished = True
                        _collect_probs(choice, probabilities)
                        delta = choice.get('delta', {})
                        if not isinstance(delta, dict):
                            raise RuntimeError('Invalid inference text delta.')
                        text = delta.get('content')
                        if text is None:
                            continue
                        if not isinstance(text, str):
                            raise RuntimeError('Inference server returned a non-text chat response.')
                        generated += len(text)
                        if generated > MAX_GENERATED_TEXT_CHARS:
                            raise RuntimeError('Inference response exceeded the chat text limit.')
                        if text:
                            yield text
            if not finished:
                raise RuntimeError('Inference stream ended before completion. Retry after checking the server connection.')

    def chat(self, model, messages, *, temperature=0.0, response_format=None,
             logprobs=False, stream=True):
        # Retry only explicit request rejections, never a partially read completion.
        options = [(response_format, logprobs)]
        if response_format is not None:
            options.append((None, logprobs))
        if logprobs:
            options.append((response_format, False))
            if response_format is not None:
                options.append((None, False))
        for fmt, capture in options:
            rows = [] if capture else None
            try:
                text = ''.join(self.stream_chat(model, messages, temperature=temperature,
                    response_format=fmt, probabilities=rows, stream=stream, allow_json=True))
            except _RejectedOptions:
                if fmt is None and not capture:
                    raise
                continue
            result = {'message': {'content': text}}
            if response_format is not None or logprobs:
                result['options'] = dict(structured=fmt is not None, logprobs=capture)
            if capture:
                result['logprobs'] = rows
            return result


class InferenceMixin:
    def _inference_config(self):
        saved = self.get_value('inference') or {}
        return {'default_backend':saved.get('default_backend','ollama'),
                'ollama_base_url':saved.get('ollama_base_url','http://127.0.0.1:11434'),
                'ollama_model':saved.get('ollama_model') or self.settings.get('completion_model',''),
                'openai_base_url':saved.get('openai_base_url', DEFAULT_OPENAI_URL),
                'openai_model':saved.get('openai_model',''), 'openai_api_key':saved.get('openai_api_key','')}

    def inference_status(self):
        config = self._inference_config(); backend = config['default_backend']
        return {'default_backend':backend, 'model':config[backend+'_model'],
                'ollama':{'base_url':config['ollama_base_url'], 'model':config['ollama_model']},
                'openai':{'base_url':config['openai_base_url'], 'model':config['openai_model'], 'api_key_set':bool(config['openai_api_key'])},
                'backends':[{'id':'ollama','label':'Ollama · local'}, {'id':'openai','label':'OpenAI-compatible · local / LAN'}]}

    def save_inference_settings(self, data):
        config = self._inference_config()
        backend = data.get('default_backend', config['default_backend'])
        if backend not in BACKENDS:
            raise ValueError('Choose Ollama or an OpenAI-compatible inference backend.')
        config['default_backend'] = backend
        if 'ollama_base_url' in data:
            config['ollama_base_url'] = _validate_loopback_url(data['ollama_base_url'])
        if 'openai_base_url' in data:
            config['openai_base_url'] = validate_openai_url(data['openai_base_url'])
        for key in ('model','ollama_model','openai_model'):
            if key in data:
                value = data[key]
                if not isinstance(value, str):
                    raise ValueError('Invalid inference model ID.')
                value = value.strip()
                if value:
                    value = _model_name(value, field='selection')
                if '::' in value and key == 'model':
                    prefix, value = value.split('::',1)
                    if prefix != backend:
                        raise ValueError('Model and inference backend do not match.')
                config[backend+'_model' if key == 'model' else key] = value
        if 'openai_api_key' in data:
            OpenAICompatibleClient(config['openai_base_url'], data['openai_api_key'])
            config['openai_api_key'] = data['openai_api_key']
        with self.lock:
            self.set_value('inference', config)
        return {'saved':True, **self.inference_status()}

    def inference_models(self, backend=None):
        config = self._inference_config(); backend = backend or config['default_backend']
        if backend not in BACKENDS:
            raise ValueError('Unknown inference backend.')
        try:
            if backend == 'openai':
                names = OpenAICompatibleClient(config['openai_base_url'], config['openai_api_key'], 6).models()
            else:
                client = OllamaClient(config['ollama_base_url'], 0.9)
                names = []
                # Bound discovery even if the library has many slow models.
                deadline=time.monotonic()+2.5
                # Apply the same cloud/name/digest/capability guard as actual inference.
                for row in client.tags()[:32]:
                    if time.monotonic()>=deadline: break
                    name = row.get('name') or row.get('model')
                    try:
                        client.inspect_local_model(name, capability='completion')
                    except Exception:
                        continue
                    names.append(name)
            return {'backend':backend, 'available':True, 'models':[{'id':backend+'::'+name,'name':name,'backend':backend,'label':name+' · '+('Ollama' if backend=='ollama' else 'OpenAI-compatible')} for name in names]}
        except Exception as exc:
            return {'backend':backend,'available':False,'models':[],'error':str(exc)[:600]}
