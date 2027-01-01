import base64
import hashlib
import io
import json
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from braid_client.drop import drop_action, MAX_BYTES
from braid_client.messenger import MessengerService
from braid_client.messenger_http import MessengerHandler


@pytest.fixture
def desk(tmp_path):
    service = MessengerService(Ed25519PrivateKey.generate(),tmp_path/'inbox',tmp_path/'home')
    service.create_channel('Orchard')
    yield service
    service.close()


def routes(desk):
    return drop_action(desk,dict(action='list'))['routes']


def approve(desk):
    route = routes(desk)[-1]
    return {**route, **drop_action(desk,dict(**route,action='approve',confirmed=True))}


def payload(route, content=b'Hello', name='plan.md'):
    return dict(**route,action='put',name=name,content=base64.b64encode(content).decode())


def test_receipts_and_versions(desk):
    route = approve(desk)
    data = bytes(range(256))
    saved = drop_action(desk,payload(route,data,'plan.bin'))
    assert saved['digest'] == hashlib.sha256(data).hexdigest()
    assert drop_action(desk,payload(route,data,'plan.bin'))['duplicate']
    assert saved['id'] != drop_action(desk,payload(route,b'new','plan.bin'))['id']
    item = drop_action(desk,dict(action='get',id=saved['id']))
    assert base64.b64decode(item['content']) == data
    with pytest.raises(ValueError):
        drop_action(desk,dict(action='delete',id=saved['id']))
    drop_action(desk,dict(action='delete',id=saved['id'],confirmed=True))
    assert len(drop_action(desk,dict(action='list'))['files']) == 1


def test_permissions(desk):
    with pytest.raises(ValueError):
        drop_action(desk,payload(routes(desk)[0]))
    r = approve(desk)
    drop_action(desk,dict(**r,action='revoke'))
    approve(desk)
    with pytest.raises(ValueError):
        drop_action(desk,payload(r))
    r = approve(desk)
    desk.update_channel(r['channel'],dict(paused=True),r['revision'])
    with pytest.raises(ValueError):
        drop_action(desk,payload(r))
    assert not routes(desk)
    desk.update_channel(r['channel'],dict(paused=False),r['revision']+1)
    assert not routes(desk)[0]['token']


def test_mission_and_draft(desk,monkeypatch):
    monkeypatch.setattr(desk,'send',lambda *a,**k: pytest.fail('unexpected network send'))
    channel = routes(desk)[0]['channel']
    folder = desk.memory_container_create(channel,'Launch')
    r = approve(desk)
    assert r['container'] == folder['container_id']
    ident = drop_action(desk,payload(r))['id']
    assert not desk.memory_list(channel)['capsules']
    drop_action(desk,dict(action='capsule',id=ident))
    cap = desk.memory_list(channel)['capsules'][0]
    assert cap['container_id'] == r['container'] and not cap['included']
    note = desk.get_note(drop_action(desk,dict(action='draft',id=ident))['note'])
    assert note['state'] == 'draft' and note['text'] == 'Hello'
    assert not desk.channel_view(channel)['objects']
    drop_action(desk,dict(action='reset',confirmed=True))
    assert not any(x['token'] for x in routes(desk))


@pytest.mark.parametrize('name', ['../file', 'a\\b', 'file\n', '..', '', 'a:b', 'a\u202eb'])
def test_bad_names(desk,name):
    with pytest.raises(ValueError):
        drop_action(desk,payload(approve(desk),name=name))


def test_size(desk):
    r = approve(desk)
    for data in (b'', b'x'*(MAX_BYTES+1)):
        with pytest.raises(ValueError):
            drop_action(desk,payload(r,data))
    assert drop_action(desk,payload(r,b'x'*MAX_BYTES))['id']


def test_http(desk):
    def request(path, data=None, token=desk.csrf, origin='http://127.0.0.1:8732'):
        handler = MessengerHandler.__new__(MessengerHandler)
        handler.server = SimpleNamespace(messenger=desk)
        handler.path = path
        handler.client_address = ('127.0.0.1', 1234)
        handler.request_version = 'HTTP/1.1'
        handler.requestline = path
        handler.wfile = io.BytesIO()
        from email.message import Message
        handler.headers = Message()
        handler.headers['Host'] = '127.0.0.1:8732'
        handler.headers['Origin'] = origin
        handler.headers['X-Braid-CSRF'] = token
        handler.headers['Content-Type'] = 'application/json'
        body = json.dumps(data).encode()
        handler.headers['Content-Length'] = str(len(body))
        handler.rfile = io.BytesIO(body)
        (handler.do_POST if data else handler.do_GET)()
        return handler.wfile.getvalue()
    for path in ('/', '/drop','/static/drop.js','/static/drop.css'):
        assert b'200 OK' in request(path)
    path = '/api/messenger/drop'
    data = payload(approve(desk),b'x'*123456)
    assert b'403' in request(path,data,token='wrong')
    assert b'403' in request(path,data,origin='https://example.org')
    assert b'200 OK' in request(path,data)
    assert b'plan.md' in request(path,dict(action='list'))
