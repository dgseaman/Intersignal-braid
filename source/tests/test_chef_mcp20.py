"""Chef follow-up: bounded denial cleanup and useful transport diagnostics."""
import io
import json
import socket
import time
from email.message import Message
from unittest.mock import Mock, patch

import pytest

from braid_client.messenger_http import MessengerHandler
from braid_client.mcp_server import LocalBridge, BridgeError, StdioServer
from tests.test_mcp_server20 import FixtureBridge, modern
from tests.test_workspace20 import desktop


def test_null_arguments_are_tolerated_only_when_empty_schema_allows():
    bridge=FixtureBridge();server=StdioServer(bridge)
    result=server.handle(modern('tools/call',name='discover_authorized',arguments=None))
    assert not result['result']['isError']
    assert bridge.invocations==[('discover_authorized',{})]
    missing=server.handle(modern('tools/call',name='propose_note',arguments=None))
    assert missing['error']['code']==-32602
    assert len(bridge.invocations)==1


@pytest.mark.parametrize('status',[401,403])
def test_adapter_classifies_observed_denial_without_reading_reset_body(status):
    response=Mock(status=status)
    response.read.side_effect=ConnectionResetError('Reset after headers')
    connection=Mock();connection.getresponse.return_value=response
    with patch('braid_client.mcp_server.http.client.HTTPConnection',return_value=connection):
        with pytest.raises(BridgeError,match='denied or revoked'):
            LocalBridge('http://127.0.0.1:8000','x'*48).request('/api/mcp/tools',{})
    response.read.assert_not_called()
    connection.close.assert_called_once()


@pytest.mark.parametrize('reason',['origin','fetch','revoked'])
def test_rejected_mcp_post_stress_preserves_403_and_has_no_effect(desktop,reason,monkeypatch):
    service,server,base,request=desktop
    grant=service.approval_grant_client('Cleanup fixture',tools=['discover_authorized'],confirmed=True)
    if reason=='revoked':service.approval_revoke_client(grant['client']['id'],confirmed=True)
    invoke=Mock(side_effect=AssertionError('Rejected input must not invoke a tool'))
    monkeypatch.setattr(service,'approval_tool',invoke)
    extra={'Origin':base} if reason=='origin' else {'Sec-Fetch-Site':'same-origin'} if reason=='fetch' else {}
    body={'tool':'discover_authorized','arguments':{}}
    for _ in range(48):
        status,value=request('/api/mcp/invoke',body,{'Authorization':'Bearer '+grant['token'],**extra})
        assert status==403 and value['error']=='MCP access denied.'
    invoke.assert_not_called()
    assert service.messages()==[] and service.approval_proposals()==[]


def test_rejection_headers_arrive_without_waiting_for_declared_body(desktop):
    service,server,_,_=desktop
    with socket.create_connection(('127.0.0.1',server.server_port),timeout=2) as sock:
        # Deliberately withhold the small declared body. The rejection must be
        # written first, and cleanup must not hold a worker for its normal15s.
        sock.sendall(('POST /api/mcp/tools HTTP/1.1\r\nHost: 127.0.0.1:'+str(server.server_port)+
                      '\r\nOrigin: https://example.invalid\r\nContent-Type: application/json\r\nContent-Length: 300\r\n\r\n').encode())
        started=time.monotonic();raw=sock.recv(4096)
        assert b'403' in raw.split(b'\r\n',1)[0]
        assert time.monotonic()-started<1
        while True:
            part=sock.recv(4096)
            if not part:break
        assert time.monotonic()-started<1.5
    assert service.approval_proposals()==[]


@pytest.mark.parametrize('headers',[
    [('Content-Length','32769')],
    [('Content-Length','2'),('Content-Length','2')],
    [('Content-Length','2'),('Transfer-Encoding','chunked')],
    [('Content-Length','not-a-size')],
    [('Content-Length','9'*200)],
])
def test_cleanup_never_reads_oversized_or_ambiguous_body(headers):
    handler=MessengerHandler.__new__(MessengerHandler)
    handler.headers=Message()
    for key,value in headers:handler.headers[key]=value
    handler.rfile=Mock()
    handler.connection=Mock()
    handler._drain_rejected_mcp_body()
    handler.rfile.read.assert_not_called()


def test_cleanup_is_bounded_and_restores_socket_timeout():
    handler=MessengerHandler.__new__(MessengerHandler)
    handler.headers=Message();handler.headers['Content-Length']='32768'
    handler.rfile=Mock();handler.rfile.read.side_effect=TimeoutError()
    handler.connection=Mock();handler.connection.gettimeout.return_value=15
    handler._drain_rejected_mcp_body()
    handler.rfile.read.assert_called_once_with(32768)
    assert handler.connection.settimeout.call_args_list[0].args==(0.25,)
    assert handler.connection.settimeout.call_args_list[-1].args==(15,)
