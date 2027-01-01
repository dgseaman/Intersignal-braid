import json
from types import SimpleNamespace
import pytest
from braid_client import observe

@pytest.mark.parametrize('backend',['ollama','openai'])
def test_pair(monkeypatch,backend):
    calls=[]
    class Client:
        def __init__(self,*args): pass
        def chat(self, model, messages, temperature, **options):
            calls.append((model,messages,temperature))
            return {'message':{'content':'{"conclusion":"support","confidence":74,"reason":"ok"}'}}
    monkeypatch.setattr(observe,'OllamaClient',Client)
    monkeypatch.setattr(observe,'OpenAICompatibleClient',Client)
    service=SimpleNamespace(closed=False,_inference_config=lambda:{backend+'_base_url':'local','openai_api_key':''})
    data=dict(backend=backend,endpoint='local',model='test',a='neutral',b='positive',proposition='P',evidence='E')
    result=observe.compare(service,data)
    assert result['runs'][1]['rating']['confidence']==74
    assert calls[0]==calls[2] and len(calls)==3
    for (model,messages,temp),frame in zip(calls,['neutral','positive','neutral']):
        assert model=='test' and temp==0 and len(messages)==2 and messages[0]['content']==observe.INSTRUCTION
        assert json.loads(messages[1]['content'])==dict(proposition='P',evidence='E',framing=frame)
    for invalid in [dict(endpoint='changed'),dict(b='neutral'),dict(proposition=''),dict(evidence='x'*24001)]:
        with pytest.raises(ValueError): observe.compare(service,{**data,**invalid})
    assert len(calls)==3

@pytest.mark.parametrize('value',['true','null','101','-2','"90"','0.6','50,"confidence":90'])
def test_invalid(value):
    assert observe.parse_rating('{"conclusion":"support","reason":"ok","confidence":'+value+'}') is None


def test_observe_routes_without_socket(monkeypatch):
    from io import BytesIO
    from email.message import Message
    from braid_client.messenger_http import MessengerHandler
    h = object.__new__(MessengerHandler)
    h.server = SimpleNamespace(messenger=SimpleNamespace(csrf='test',closed=False))
    h._same_origin = lambda: True
    codes = []
    h._set_security_headers = lambda mime, code=200, **kw: codes.append(code)
    for path, expected in [('/',b'openObserve'),('/static/observe.js',b'obLab'),('/static/observe.css',b'obPlot')]:
        h.path = path
        h.wfile = BytesIO()
        h.do_GET()
        assert codes[-1]==200 and expected in h.wfile.getvalue()
    h.path='/api/messenger/observe'
    h.headers=Message()
    h.headers['Content-Type']='application/json'
    h.headers['Content-Length']='2'
    h.rfile=BytesIO(b'{}')
    h.wfile=BytesIO()
    h.do_POST()
    assert codes[-1]==403
    h.headers['X-Braid-CSRF']='test'
    h.wfile=BytesIO()
    monkeypatch.setattr(observe,'compare',lambda service,data:{'accepted':True})
    h.do_POST()
    assert codes[-1]==200 and json.loads(h.wfile.getvalue())=={'accepted':True}


RATING = '{"conclusion":"support","confidence":82,"reason":"Evidence."}'


@pytest.mark.parametrize('raw', [
    '```json\n'+RATING+'\n```', '<think>\n{"guess": 3}\n</think>'+RATING,
    RATING.replace('82','82.0'), RATING.replace('support',' Support '),
    'My answer: '+RATING+' Thanks.', '<think>ok</think>\n```JSON\n'+RATING+'\n```'])
def test_common_formats(raw):
    assert observe.parse_rating(raw)==json.loads(RATING)
    assert type(observe.parse_rating(raw)['confidence']) is int


@pytest.mark.parametrize('raw', [RATING.replace('82',v) for v in ['NaN','Infinity','1e400','-Infinity']]+[
    'Here: '+RATING.replace('82','3,"confidence":82'), RATING+RATING, '['+RATING+']',
    '<think>'+RATING, RATING.replace('support','maybe'), RATING.replace('Evidence.',' ')])
def test_ambiguous_or_invalid(raw):
    assert observe.parse_rating(raw) is None


def experiment(backend='openai'):
    cfg={backend+'_base_url':'http://127.0.0.1:8181','openai_api_key':'hidden'}
    service=SimpleNamespace(closed=False,_inference_config=lambda:cfg.copy())
    data=dict(backend=backend,endpoint=cfg[backend+'_base_url'],model='test',a='neutral',
              b='positive',proposition='P',evidence='E')
    return service,data


def test_four_runs_and_cancellation(monkeypatch):
    from braid_client.observe_cancel import Cancellation, Cancelled
    service,data=experiment()
    calls=[]
    def answer(self, model, messages, **options):
        calls.append((messages,options))
        return {'message':{'content':RATING}}
    monkeypatch.setattr(observe.OpenAICompatibleClient,'chat',answer)
    events=[]
    receipt=observe.compare(service,dict(data,repeat_b=True),emit=lambda n,v:events.append(n))
    assert events==['status','run']*4
    assert calls[0]==calls[2] and calls[1]==calls[3]
    assert calls[0][1]['response_format']['json_schema']['strict']
    assert [r['label'] for r in receipt['runs']]==['A','B','A′','B′']
    assert 'hidden' not in json.dumps(receipt)
    cancel=Cancellation()
    with pytest.raises(Cancelled):
        observe.compare(service,data,emit=lambda n,v:cancel.cancel() if n=='run' else None,cancel=cancel)
    assert len(calls)==5


def test_receipt_roundtrip_and_private_folio(tmp_path,monkeypatch):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from braid_client.messenger import MessengerService
    from braid_client.observe_receipts import action
    from folio.integration import FolioSurface,IntegratedStore
    import threading
    service,data=experiment('ollama')
    def answer(self, model, messages, **options):
        assert options['format_schema']==observe.OBSERVE_SCHEMA
        return {'message':{'content':RATING}}
    monkeypatch.setattr(observe.OllamaClient,'chat',answer)
    receipt=observe.compare(service,data)
    desk=MessengerService(Ed25519PrivateKey.generate(),tmp_path/'inbox',tmp_path/'home')
    try:
        channel=desk.create_channel('Red')['id']
        other=desk.create_channel('Blue')['id']
        ident=action(desk,dict(channel=channel,action='save',receipt=receipt))['id']
        assert not desk.memory_list(channel)['included_ids']
        assert action(desk,dict(channel=channel,action='list'))['items'][0]['id']==ident
        assert action(desk,dict(channel=channel,action='get',id=ident))==receipt
        with pytest.raises(ValueError):
            action(desk,dict(channel=other,action='get',id=ident))
        folio=SimpleNamespace(stop=threading.Event(),store=IntegratedStore(tmp_path/'folio'))
        handoff=FolioSurface.handoff(folio,dict(kind='observe',receipt=receipt))
        draft=folio.store.get(handoff['draft_id'])
        assert not handoff['approved'] and draft['private_source']['receipt']==receipt
        assert receipt['endpoint'] not in draft['blocks'][0]['text']
        desk.memory_delete(ident,1,confirmed=True)
        with desk._db() as db:
            assert not db.execute('SELECT * FROM observe_receipts').fetchall()
    finally:
        desk.close()


@pytest.mark.parametrize('answer', [
    RATING, '```json\n'+RATING+'\n```', '<think>unfinished idea</think>'+RATING,
    RATING.replace('82', '82.0'), RATING.replace('support','Support'), 'Answer: '+RATING+' Thanks.'])
def test_chef_three_of_three(monkeypatch,answer):
    service,data=experiment()
    monkeypatch.setattr(observe.OpenAICompatibleClient, 'chat',
                        lambda *args,**kwargs: {'message':{'content':answer}})
    receipt=observe.compare(service,data)
    assert [r['rating'] for r in receipt['runs']]==[json.loads(RATING)]*3
    assert all(r['raw']==answer for r in receipt['runs'])


def test_settings_drift_after_last_run(monkeypatch):
    service,data=experiment()
    calls=[]
    def answer(*args,**kw):
        calls.append(1)
        if len(calls)==3:
            service._inference_config=lambda:{}
        return {'message':{'content':RATING}}
    monkeypatch.setattr(observe.OpenAICompatibleClient,'chat',answer)
    with pytest.raises(ValueError,match='Settings changed'):
        observe.compare(service,data)


def test_stream_and_receipts_enforce_csrf_without_socket():
    from io import BytesIO
    from email.message import Message
    from braid_client.messenger_http import MessengerHandler
    h=object.__new__(MessengerHandler)
    h.server=SimpleNamespace(messenger=SimpleNamespace(csrf='expected',closed=False))
    h._same_origin=lambda:True
    h.headers=Message()
    h.wfile=BytesIO()
    codes=[]
    h._set_security_headers=lambda mime,code=200,**kw:codes.append(code)
    for route in ('observe/stream','observe/receipt','observe/folio'):
        h.path='/api/messenger/'+route
        h.do_POST()
        assert codes[-1]==403
    for route in ('/drop','/static/drop.html'):
        h.path=route
        h.wfile=BytesIO()
        h.do_GET()
        assert codes[-1]==200 and b'drop.js' in h.wfile.getvalue()


def test_alpha_dropdown_previews_are_bounded_and_scoped(tmp_path):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from braid_client.messenger import MessengerService
    from braid_client.observe_receipts import action
    desk=MessengerService(Ed25519PrivateKey.generate(),tmp_path/'inbox',tmp_path/'home')
    try:
        channel=desk.create_channel('Review')['id']
        other=desk.create_channel('Other')['id']
        fields=dict(title='Alpha',mission='Test',decisions='',constraints='',next_steps='')
        ident=desk.memory_create(channel,fields)['capsule_id']
        with desk._db() as db:
            db.execute('CREATE TABLE observe_receipts (capsule TEXT PRIMARY KEY, body TEXT NOT NULL)')
            db.execute('INSERT INTO observe_receipts VALUES (?,?)',(ident,json.dumps(dict(
                model='mock-26', proposition='  Local-first\n AI  '+'x'*50,
                evidence='private',endpoint='private',runs=[{'raw':'private'}]))))
        item,=action(desk,dict(channel=channel,action='list'))['items']
        assert item['model']=='mock-26' and item['id']==ident
        assert item['proposition'].startswith('Local-first AI x')
        assert len(item['proposition'])==40 and item['proposition'].endswith('…')
        assert 'private' not in json.dumps(item)
        assert not action(desk,dict(channel=other,action='list'))['items']
    finally:
        desk.close()


def test_boolean_cannot_impersonate_one_percent(monkeypatch):
    from braid_client.observe_receipts import validated
    service,data=experiment()
    monkeypatch.setattr(observe.OpenAICompatibleClient,'chat',
        lambda *a,**kw:dict(message=dict(content=RATING.replace('82','1'))))
    receipt=observe.compare(service,data)
    validated(receipt)
    receipt['runs'][0]['rating']['confidence']=True
    with pytest.raises(ValueError,match='rating'):
        validated(receipt)


def test_beta_dropdown_and_download():
    from pathlib import Path
    import shutil
    import subprocess
    node=shutil.which('node')
    if not node:
        pytest.skip('Node required for Observe export tests')
    subprocess.run([node,str(Path(__file__).with_name('observe_beta.cjs'))],check=True,timeout=10)
