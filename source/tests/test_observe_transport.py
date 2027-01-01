"""Real HTTP bytes over connected sockets, with no listening port required."""
from concurrent.futures import ThreadPoolExecutor
import json
import socket
from types import SimpleNamespace

import pytest
from braid_client import inference, observe
from braid_client.messenger_http import MessengerHandler
from tests.test_observe import RATING, experiment


@pytest.fixture(autouse=True)
def unix_pair_options(monkeypatch):
    # HTTPConnection sets a TCP-only hint even on the local Unix test pair.
    original = socket.socket.setsockopt
    def set_option(self, level, option, *args):
        if self.family == socket.AF_UNIX and level == socket.IPPROTO_TCP and option == socket.TCP_NODELAY:
            return
        return original(self, level, option, *args)
    monkeypatch.setattr(socket.socket, 'setsockopt', set_option)


def incoming(peer):
    peer.settimeout(3)
    body=b''
    while b'\r\n\r\n' not in body:
        data=peer.recv(4096)
        assert data
        body+=data
    headers,body=body.split(b'\r\n\r\n',1)
    length=int(headers.lower().split(b'content-length: ')[1].split(b'\r')[0])
    while len(body)<length:
        data=peer.recv(4096)
        assert data
        body+=data
    return json.loads(body)


def response(peer,body,status=200,mime='application/json'):
    peer.sendall(f'HTTP/1.1 {status} Reply\r\nContent-Type: {mime}\r\nContent-Length: {len(body)}\r\n\r\n'.encode()+body)


@pytest.mark.parametrize('status',[400,422])
@pytest.mark.parametrize('stream',[True,False])
def test_format_rejection_and_token_probabilities(monkeypatch,status,stream):
    pairs=[socket.socketpair() for _ in range(2)]
    sockets=iter([a for a,b in pairs])
    monkeypatch.setattr(inference,'_private_connection',lambda *a,**k:next(sockets))
    client=inference.OpenAICompatibleClient()
    with pairs[0][1] as first,pairs[1][1] as second,ThreadPoolExecutor() as pool:
        future=pool.submit(client.chat,'test',[dict(role='user',content='P')],
                           response_format=observe.RESPONSE_FORMAT,logprobs=True,stream=stream)
        before=incoming(first)
        response(first,b'{}',status)
        after=incoming(second)
        assert before.pop('response_format')==observe.RESPONSE_FORMAT and after==before
        choice={'logprobs':{'content':[{'token':'ok','logprob':-0.5}]},'finish_reason':'stop'}
        choice['delta' if stream else 'message']={'content':RATING}
        raw=json.dumps({'choices':[choice]}).encode()
        if stream:
            response(second,b'data: '+raw+b'\n\ndata: [DONE]\n\n',mime='text/event-stream')
        else:
            response(second,raw)
        result=future.result(timeout=3)
        assert result['message']['content']==RATING
        assert result['logprobs'][0]['probability']==pytest.approx(0.60653066)


def handler(connection,service):
    h=object.__new__(MessengerHandler)
    h.server=SimpleNamespace(messenger=service)
    h.connection=connection
    h.wfile=connection.makefile('wb',buffering=0)
    h._set_security_headers=lambda *args:None
    return h


@pytest.mark.parametrize('send_headers',[True,False])
def test_disconnect_shuts_upstream_during_inference(monkeypatch,send_headers):
    service,data=experiment()
    upstream,peer=socket.socketpair()
    downstream,browser=socket.socketpair()
    calls=[]
    def connect(*a,**k):
        calls.append(1)
        return upstream
    monkeypatch.setattr(inference,'_private_connection',connect)
    h=handler(downstream,service)
    with peer,browser,downstream,h.wfile,ThreadPoolExecutor() as pool:
        task=pool.submit(h._stream_observe,data)
        try:
            assert incoming(peer)['model']=='test'
            assert b'event: status' in browser.recv(2048)
            if send_headers:
                peer.sendall(b'HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n')
            browser.close()
            assert peer.recv(1)==b''
            task.result(timeout=3)
            assert len(calls)==1
        finally:
            peer.close()


def test_incremental_sse_and_digest(monkeypatch):
    service,data=experiment()
    monkeypatch.setattr(observe.OpenAICompatibleClient,'chat',lambda *a,**k:dict(message=dict(content=RATING)))
    downstream,browser=socket.socketpair()
    h=handler(downstream,service)
    with browser,downstream,h.wfile:
        h._stream_observe(data)
        downstream.shutdown(socket.SHUT_WR)
        raw=browser.makefile('rb').read().decode()
        assert [line[7:] for line in raw.splitlines() if line.startswith('event: ')]==['status','run']*3+['result']
        assert 'fixed_digest' in raw and 'hidden' not in raw


def test_ordinary_json_even_when_stream_requested(monkeypatch):
    upstream,peer=socket.socketpair()
    monkeypatch.setattr(inference,'_private_connection',lambda *a,**k:upstream)
    with peer,ThreadPoolExecutor() as pool:
        task=pool.submit(inference.OpenAICompatibleClient().chat,'test',[dict(role='user',content='P')])
        assert incoming(peer)['stream']
        response(peer,json.dumps({'choices':[{'message':{'content':RATING}}]}).encode())
        assert task.result(timeout=3)['message']['content']==RATING


def test_ollama_cancel_during_model_check(monkeypatch):
    import threading
    from braid_client.observe_cancel import Cancellation
    upstream,peer=socket.socketpair()
    monkeypatch.setattr(socket,'create_connection',lambda *a,**k:upstream)
    service,data=experiment('ollama')
    signal=Cancellation()
    with peer,ThreadPoolExecutor() as pool:
        task=pool.submit(observe.compare,service,data,cancel=signal)
        try:
            peer.settimeout(3)
            assert b'GET /api/tags' in peer.recv(2048)
            signal.cancel()
            assert peer.recv(1)==b''
            with pytest.raises((RuntimeError,OSError)):
                task.result(timeout=3)
        finally:
            peer.close()


def test_unavailable_logprobs_fallback_sticks_across_runs(monkeypatch):
    service,data=experiment()
    data['logprobs']=True
    pairs=[socket.socketpair() for _ in range(5)]
    sockets=iter([a for a,b in pairs])
    monkeypatch.setattr(inference,'_private_connection',lambda *a,**k:next(sockets))
    with ThreadPoolExecutor() as pool:
        task=pool.submit(observe.compare,service,data)
        try:
            for index,(_,peer) in enumerate(pairs):
                body=incoming(peer)
                if index<2:
                    assert body['logprobs']
                    response(peer,b'{}',400)
                else:
                    assert 'logprobs' not in body and body['response_format']==observe.RESPONSE_FORMAT
                    response(peer,json.dumps({'choices':[{'message':{'content':RATING}}]}).encode())
            result=task.result(timeout=4)
            assert all(r['logprobs']==[] and not r['options']['logprobs'] for r in result['runs'])
        finally:
            for _,peer in pairs:
                peer.close()
