"""Local fixture acceptance for additive inference; no physical machine claims."""
import io
import json
import threading
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import Mock
import pytest
from cryptography.hazmat.primitives.asymmetric import ed25519
import braid_client.channel_chat as cc
import braid_client.inference as inf
from braid_client.messenger import MessengerService
from braid_client.messenger_http import MessengerHTTPServer, MessengerHandler
from tests.test_v1_7_0a6_chat import field
from tests.test_v1_7_0_semantic_field import MODEL_A

MODEL='deepseek-v4-flash-0731'

@pytest.fixture
def endpoint():
    state={'requests':[], 'key':'', 'gate':None, 'redirect':False, 'truncate':False}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def allowed(self):
            state['requests'].append((self.path,self.headers.get('Authorization')))
            if state['key'] and self.headers.get('Authorization')!='Bearer '+state['key']:
                self.send_response(401);self.end_headers();self.wfile.write(b'Never expose secret-reflected-server-error');return False
            if state['redirect']:
                self.send_response(302);self.send_header('Location','http://public.example/v1/models');self.end_headers();return False
            return True
        def do_GET(self):
            if not self.allowed():return
            self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers()
            self.wfile.write(json.dumps({'object':'list','data':[{'id':MODEL}]}).encode())
        def do_POST(self):
            if not self.allowed():return
            body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            state['last_body']=body
            assert self.path=='/v1/chat/completions' and body['stream'] is True
            self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
            def chunk(data):
                self.wfile.write(('data: '+json.dumps(data)+'\n\n').encode());self.wfile.flush()
            chunk({'choices':[{'index':0,'delta':{'role':'assistant','content':'Hello '},'finish_reason':None}]})
            if state['gate']:state['gate'].wait(5)
            chunk({'choices':[{'index':0,'delta':{'content':'Mariana.\n```python\nprint(1)\n```'},'finish_reason':None}]})
            if not state['truncate']:
                chunk({'choices':[{'index':0,'delta':{},'finish_reason':'stop'}]})
                self.wfile.write(b'data: [DONE]\n\n');self.wfile.flush()
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    yield f'http://127.0.0.1:{server.server_port}',state
    if state['gate']:state['gate'].set()
    server.shutdown();server.server_close();thread.join(3)

@pytest.fixture
def service(tmp_path):
    s=MessengerService(ed25519.Ed25519PrivateKey.generate(),tmp_path/'inbox',tmp_path/'home')
    yield s
    s.close()


def request(s,channel=None,**kw):
    channel=channel or s.create_channel('Local AI')
    return {'thread':s.new_thread(channel['id'])['id'],'request_id':uuid.uuid4().hex,'question':'Hello','backend':'openai','model':MODEL,'use_shared':False,**kw}


def configure(s,endpoint):
    base,state=endpoint
    s.save_inference_settings({'default_backend':'openai','openai_base_url':base,'model':MODEL})
    return state


def test_models_discovered_without_ollama_digest_or_api_key(endpoint):
    base,state=endpoint;client=inf.OpenAICompatibleClient(base)
    assert client.base_url==base+'/v1'
    assert client.models()==[MODEL]
    assert state['requests']==[('/v1/models',None)]


def test_stream_arrives_before_completion_and_other_clients_coexist(endpoint):
    base,state=endpoint;state['gate']=threading.Event()
    client=inf.OpenAICompatibleClient(base)
    messages=[{'role':'user','content':'Hello'}]
    stream=client.stream_chat(MODEL,messages)
    assert next(stream)=='Hello '
    # The first request is still generating while an independent client lists models.
    with ThreadPoolExecutor() as pool:
        assert pool.submit(inf.OpenAICompatibleClient(base).models).result(2)==[MODEL]
    state['gate'].set()
    assert ''.join(stream)=='Mariana.\n```python\nprint(1)\n```'
    assert state['last_body']['model']==MODEL


def test_optional_auth_http_errors_and_redirects_do_not_expose_secrets(endpoint):
    base,state=endpoint;state['key']='private-key'
    with pytest.raises(RuntimeError,match='valid API key') as error:inf.OpenAICompatibleClient(base).models()
    assert 'secret-reflected' not in str(error.value)
    assert inf.OpenAICompatibleClient(base,'private-key').models()==[MODEL]
    state.update(key='',redirect=True)
    with pytest.raises(RuntimeError,match='redirected'):inf.OpenAICompatibleClient(base).models()


@pytest.mark.parametrize('value',['http://8.8.8.8:8888','https://api.openai.com?secret=x','file:///tmp/model','http://name:0','http://user:password@localhost:8888','http://localhost:8888/v1/chat/completions','http://localhost:8888/#frag','http://0.0.0.0:8888'])
def test_unsafe_or_ambiguous_addresses_rejected(value):
    with pytest.raises(ValueError):inf.validate_openai_url(value)


def test_private_lan_urls_and_nondefault_ports_are_supported():
    assert inf.validate_openai_url('http://mariana.local:8888')=='http://mariana.local:8888/v1'
    assert inf.validate_openai_url('http://192.168.1.15:8888/v1/')=='http://192.168.1.15:8888/v1'
    assert inf.validate_openai_url('http://[::1]:8888/v1')=='http://[::1]:8888/v1'


def test_dns_is_validated_before_connecting(monkeypatch):
    monkeypatch.setattr(inf.socket,'getaddrinfo',lambda *a,**kw:[(2,1,6,'',('8.8.8.8',8888))])
    connect=Mock(side_effect=AssertionError('must not connect'));monkeypatch.setattr(inf.socket,'socket',connect)
    with pytest.raises(OSError,match='private LAN'):inf._private_connection(('looks-local.example',8888),1)
    connect.assert_not_called()


def test_truncated_stream_is_an_error(endpoint):
    base,state=endpoint;state['truncate']=True
    with pytest.raises(RuntimeError,match='ended before completion'):
        list(inf.OpenAICompatibleClient(base).stream_chat(MODEL,[{'role':'user','content':'Hello'}]))


def test_preference_persistence_and_redacted_status(service,endpoint):
    configure(service,endpoint)
    service.save_inference_settings({'openai_api_key':'private-key'})
    status=service.inference_status()
    assert status['default_backend']=='openai' and status['model']==MODEL and status['openai']['api_key_set']
    assert 'private-key' not in json.dumps(status) and 'private-key' not in json.dumps(service.snapshot())
    service.save_inference_settings({'model':MODEL})
    assert service._inference_config()['openai_api_key']=='private-key'
    service.save_inference_settings({'openai_api_key':''})
    assert not service.inference_status()['openai']['api_key_set']
    second=MessengerService(service.key,service.inbox,service.home)
    try:assert second.inference_status()['openai']['model']==MODEL
    finally:second.close()


def test_backend_identity_no_ollama_lookup_and_streamed_turn_is_durable(service,endpoint,monkeypatch):
    configure(service,endpoint)
    monkeypatch.setattr(cc,'OllamaClient',Mock(side_effect=AssertionError('OpenAI model must not use Ollama digest')))
    tokens=[];q=request(service)
    turn=service.chat_turn(q,on_token=tokens.append)
    assert tokens[0]=='Hello ' and turn['state']=='done'
    result=turn['payload']['result']
    assert result['response']==''.join(tokens) and result['completion_model_digest'] is None
    assert result['completion_backend']=='openai'
    assert service.chat_turn(q)['already_recorded']
    with pytest.raises(ValueError,match='identity'):service.chat_turn({**q,'backend':'ollama'})


def test_endpoint_change_during_stream_withholds_final_result(service,endpoint):
    configure(service,endpoint);q=request(service);tokens=[]
    def token(text):
        tokens.append(text)
        service.save_inference_settings({'openai_base_url':'http://127.0.0.1:9999/v1'})
    with pytest.raises(ValueError,match='settings changed'):service.chat_turn(q,on_token=token)
    turn=service.thread(q['thread'])['turns'][0]
    assert turn['state']=='error' and 'result' not in turn['payload']
    assert tokens==['Hello ']


def test_concurrent_channels_have_independent_requests(service,endpoint):
    state=configure(service,endpoint);state['gate']=threading.Event()
    first=request(service);second=request(service);entered=threading.Event()
    with ThreadPoolExecutor() as pool:
        one=pool.submit(service.chat_turn,first,on_token=lambda text:entered.set())
        assert entered.wait(2)
        with pytest.raises(ValueError,match='Wait'):
            service.chat_turn({**first,'request_id':uuid.uuid4().hex})
        two=pool.submit(service.chat_turn,second)
        state['gate'].set()
        assert one.result(3)['state']=='done' and two.result(3)['state']=='done'


def test_shared_context_stream_keeps_unguarded_draft_private(field,monkeypatch):
    storage,client,add=field
    a=add('one','The Finch thermal threshold is 73.');b=add('two','The Finch thermal threshold is 75.')
    def stream(*args,**kwargs):
        yield 'The threshold is 73.'
    client.stream_chat=stream
    tokens=[];status=[]
    result=cc.query_channel_chat(storage_dir=storage,question='Finch thermal threshold',embedding_model=MODEL_A,completion_model=MODEL,objects={a,b},labels={},history=[],completion_backend='openai',completion_client=client,on_token=tokens.append,on_status=status.append)
    assert tokens==[] and 'Checking shared context' in status[0]['message']
    assert result['completion_guard']['status']!='passed'
    assert '73' in result['response'] and '75' in result['response']


def test_scope_revocation_during_shared_context_yields_no_text(field):
    storage,client,add=field;a=add('one','The Finch thermal threshold is 73.')
    client.stream_chat=lambda *a,**kw:iter(['secret source draft'])
    tokens=[]
    with pytest.raises(ValueError,match='revoked'):
        cc.query_channel_chat(storage_dir=storage,question='Finch thermal threshold',embedding_model=MODEL_A,completion_model=MODEL,objects={a},labels={},history=[],completion_backend='openai',completion_client=client,on_token=tokens.append,check_scope=lambda:(_ for _ in ()).throw(ValueError('revoked')))
    assert tokens==[]


def test_http_stream_contract_and_csrf(service,endpoint):
    configure(service,endpoint)
    server=MessengerHTTPServer(('127.0.0.1',0),MessengerHandler);server.messenger=service
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    base=f'http://127.0.0.1:{server.server_port}'
    q=request(service)
    def call(path,data=None,csrf=True):
        headers={'Content-Type':'application/json'}
        if csrf:headers['X-Braid-CSRF']=service.csrf
        return urllib.request.urlopen(urllib.request.Request(base+path,data=None if data is None else json.dumps(data).encode(),headers=headers),timeout=5)
    try:
        with pytest.raises(urllib.error.HTTPError) as failure:call('/api/messenger/chat/stream',q,False)
        assert failure.value.code==403
        with call('/api/messenger/inference/status') as res:assert json.load(res)['default_backend']=='openai'
        with call('/api/messenger/inference/models?backend=openai') as res:assert json.load(res)['models'][0]['id']=='openai::'+MODEL
        with call('/api/messenger/chat/stream',q) as res:
            assert res.headers.get_content_type()=='text/event-stream'
            events=res.read().decode()
        assert 'event: token\ndata: {"text": "Hello "}' in events
        assert 'event: result' in events and '"state": "done"' in events
        assert events.index('event: token')<events.index('event: result')
    finally:
        server.shutdown();server.server_close();thread.join(3)



def test_ordinary_chat_preserves_general_knowledge_units_and_stream_final(field):
    storage,client,_=field
    text='Boil the eggs for 7 minutes. Use 500 ml of water at 100 C.'
    client.stream_chat=lambda *a,**kw:iter([text[:20],text[20:]])
    tokens=[]
    result=cc.query_channel_chat(storage_dir=storage,question='How do I boil eggs?',embedding_model=MODEL_A,completion_model=MODEL,objects=set(),labels={},history=[],completion_backend='openai',completion_client=client,on_token=tokens.append)
    assert result['response']==text==''.join(tokens)
    assert result['completion_guard']['status']=='passed'
    assert result['completion_guard']['applicability']=='no_shared_evidence'
    client.chat=lambda *a,**kw:{'message':{'content':text}}
    nonstreamed=cc.query_channel_chat(storage_dir=storage,question='How do I boil eggs?',embedding_model=MODEL_A,completion_model=MODEL,objects=set(),labels={},history=[],completion_backend='openai',completion_client=client)
    assert nonstreamed['response']==text


def test_ollama_native_stream_preserves_local_guards_and_text():
    from braid_client.ollama_adapter import OllamaClient
    client=OllamaClient();client.inspect_local_model=Mock()
    chunks=[{'message':{'content':'Hello '}}, {'message':{'content':'Orpheus.'},'done':True}]
    client._opener.open=Mock(return_value=io.BytesIO(b''.join(json.dumps(c).encode()+b'\n' for c in chunks)))
    assert ''.join(client.stream_chat('nemotron-bolt',[{'role':'user','content':'Hello'}]))=='Hello Orpheus.'
    client.inspect_local_model.assert_called_once_with('nemotron-bolt',capability='completion')
    request=client._opener.open.call_args.args[0]
    assert json.loads(request.data)['stream'] is True
    client._opener.open=Mock(return_value=io.BytesIO(b'{"remote_host":"https://remote.example","message":{"content":"must not appear"},"done":true}\n'))
    with pytest.raises(RuntimeError,match='REMOTE_MODEL_REJECTED'):
        list(client.stream_chat('nemotron-bolt',[{'role':'user','content':'Hello'}]))


def test_disconnected_stream_callback_stores_error_without_final_or_auto_note(service,monkeypatch):
    class Stream:
        def model_digest(self,model):return 'a'*64
        def stream_chat(self,*args,**kw):yield 'First token'
    monkeypatch.setattr(cc,'OllamaClient',lambda *a,**kw:Stream())
    q=request(service,backend='ollama',model='nemotron-bolt',allow_suggestions=True,allow_automatic=True)
    q['question']='/note Local user note'
    def disconnected(text):raise BrokenPipeError('browser disconnected')
    with pytest.raises(BrokenPipeError):service.chat_turn(q,on_token=disconnected)
    turn=service.thread(q['thread'])['turns'][0]
    assert turn['state']=='error' and 'result' not in turn['payload']
    channel=service.thread(q['thread'])['channel']
    assert service.channel_view(channel)['notes']==[]


def test_legacy_ollama_request_identity_replays_without_inference(service,monkeypatch):
    import hashlib
    from braid_client.channel_protocol import canonical
    q=request(service,backend='ollama',model='nemotron-bolt')
    legacy_hash=hashlib.sha256(canonical(dict(thread=q['thread'],question=q['question'],model=q['model'],use_shared=False,allow_suggestions=False,allow_automatic=False))).hexdigest()
    payload={'scope':{},'scope_hash':'legacy','model':q['model'],'request_hash':legacy_hash,'result':{'response':'previously completed'}}
    with service._db() as db:
        db.execute('INSERT INTO c6_turns VALUES (?,?,?,?,?,?)',(q['request_id'],q['thread'],q['question'],'done',1,canonical(payload).decode()))
    monkeypatch.setattr(cc,'query_channel_chat',Mock(side_effect=AssertionError('must not re-infer')))
    assert service.chat_turn(q)['already_recorded']
    with pytest.raises(ValueError,match='identity'):service.chat_turn({**q,'backend':'openai'})
