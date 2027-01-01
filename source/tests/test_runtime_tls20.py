"""The frozen runtime carries trust roots without weakening operator TLS policy."""
import os
from pathlib import Path
import runpy
import sys
import pytest

HOOK=Path(__file__).parents[1]/'packaging/runtime_tls.py'


def frozen(monkeypatch,tmp_path):
    monkeypatch.setattr(sys,'frozen',True,raising=False)
    monkeypatch.setattr(sys,'_MEIPASS',str(tmp_path),raising=False)
    monkeypatch.delenv('SSL_CERT_FILE',raising=False)


def test_bundled_tls_roots_are_used_in_frozen_process(monkeypatch,tmp_path):
    frozen(monkeypatch,tmp_path)
    certificate=tmp_path/'certifi/cacert.pem';certificate.parent.mkdir();certificate.write_text('fixture')
    runpy.run_path(str(HOOK))
    assert os.environ['SSL_CERT_FILE']==str(certificate)


def test_operator_tls_store_override_is_preserved(monkeypatch,tmp_path):
    frozen(monkeypatch,tmp_path)
    monkeypatch.setenv('SSL_CERT_FILE','operator-root.pem')
    runpy.run_path(str(HOOK))
    assert os.environ['SSL_CERT_FILE']=='operator-root.pem'


def test_missing_bundled_store_fails_without_disabling_verification(monkeypatch,tmp_path):
    frozen(monkeypatch,tmp_path)
    with pytest.raises(RuntimeError,match='certificate store is missing'):
        runpy.run_path(str(HOOK))
    assert 'SSL_CERT_FILE' not in os.environ


def test_source_runtime_keeps_system_trust(monkeypatch):
    monkeypatch.setattr(sys,'frozen',False,raising=False)
    monkeypatch.delenv('SSL_CERT_FILE',raising=False)
    runpy.run_path(str(HOOK))
    assert 'SSL_CERT_FILE' not in os.environ
