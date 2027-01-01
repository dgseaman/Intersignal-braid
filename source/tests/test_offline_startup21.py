"""Local interface detection cannot wait for hostname DNS or mDNS."""
from types import SimpleNamespace
from unittest.mock import Mock

import braid_client.environment as env
import braid_client.local_network as net


def no_dns(*args, **kwargs):
    raise AssertionError('Local startup must not resolve this machine hostname.')


def test_interface_discovery_never_uses_hostname_resolution(monkeypatch):
    monkeypatch.setattr(net.socket, 'getaddrinfo', no_dns)
    monkeypatch.setattr(net.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(net.subprocess, 'run', lambda command, **kw: SimpleNamespace(
        stdout='inet 192.168.50.7 netmask 0xffffff00\ninet6 fd12::8 prefixlen 64' if command == ['/sbin/ifconfig'] else '192.168.50.7'))
    values = net.local_addresses(refresh=True)
    assert '192.168.50.7' in values and 'fd12::8' in values and '127.0.0.1' in values
    net._cache = (0, [])


def test_offline_interface_failure_retains_loopback_without_dns(monkeypatch):
    monkeypatch.setattr(net.socket, 'getaddrinfo', no_dns)
    monkeypatch.setattr(net.platform, 'system', lambda: 'Darwin')
    def unavailable(*args, **kwargs): raise OSError('No interfaces')
    monkeypatch.setattr(net.subprocess, 'run', unavailable)
    sock = Mock(); sock.connect.side_effect = OSError('No route')
    monkeypatch.setattr(env.socket, 'socket', lambda *args: sock)
    assert net.local_addresses(refresh=True) == ['127.0.0.1', '::1']
    assert env._private_ipv4_candidates() == []
    net._cache = (0, [])


def test_local_http_bind_never_reverse_resolves_loopback(monkeypatch):
    from braid_client.messenger_http import MessengerHTTPServer, MessengerHandler
    monkeypatch.setattr(net.socket, 'getfqdn', no_dns)
    server = MessengerHTTPServer(('127.0.0.1', 0), MessengerHandler)
    try:
        assert server.server_name == '127.0.0.1' and server.server_port > 0
    finally:
        server.server_close()
