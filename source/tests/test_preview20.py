"""Isolation, ownership and lifecycle acceptance for the source preview."""
import http.client
import json
from pathlib import Path
import threading

import pytest

from braid_client import preview20, __version__


def contents(root):
    return {str(path.relative_to(root)): (path.stat().st_mode, path.read_bytes())
            for path in root.rglob('*') if path.is_file()}


def marked(root):
    root.mkdir()
    (root/preview20.MARKER_NAME).write_text(json.dumps(preview20.MARKER))
    return root


def test_nonempty_unmarked_profile_rejected_before_mutation(tmp_path):
    profile = tmp_path/'stable'
    profile.mkdir()
    (profile/'messenger.sqlite3').write_bytes(b'stable data stays intact')
    before = contents(profile)
    mode = profile.stat().st_mode
    with pytest.raises(ValueError, match='nonempty'):
        preview20.create_preview_server(profile)
    assert contents(profile) == before and profile.stat().st_mode == mode


@pytest.mark.parametrize('marker', ['not-json', '{}', '{"schema":"intersignal.braid.source-preview.v1"}'])
def test_marker_must_match_exactly_without_writes(tmp_path, marker):
    profile = tmp_path/'profile'
    profile.mkdir()
    (profile/preview20.MARKER_NAME).write_text(marker)
    before = contents(profile)
    with pytest.raises(ValueError, match='marker'):
        preview20.create_preview_server(profile)
    assert contents(profile) == before


def test_inherited_normal_profile_location_rejected_even_if_marked(tmp_path, monkeypatch):
    profile = marked(tmp_path/'stable')
    monkeypatch.setenv('BRAID_MESSENGER_HOME', str(profile))
    before = contents(profile)
    with pytest.raises(ValueError, match='older Braid or Folio'):
        preview20.create_preview_server(profile)
    assert contents(profile) == before


def test_linked_profile_or_linked_preview_storage_rejected(tmp_path):
    stable = tmp_path/'stable'
    stable.mkdir()
    (stable/'important').write_bytes(b'preserve')
    link = tmp_path/'linked-profile'
    link.symlink_to(stable, target_is_directory=True)
    before = contents(stable)
    with pytest.raises(ValueError, match='linked folder'):
        preview20.create_preview_server(link)
    profile = marked(tmp_path/'preview')
    (profile/'messenger').symlink_to(stable, target_is_directory=True)
    with pytest.raises(ValueError, match='linked files or folders'):
        preview20.create_preview_server(profile)
    assert contents(stable) == before


def test_saved_preview_does_not_replace_missing_identity(tmp_path):
    profile = marked(tmp_path/'preview')
    (profile/'messenger').mkdir()
    (profile/'messenger'/'messenger.sqlite3').write_bytes(b'saved identity-bound data')
    before = contents(profile)
    with pytest.raises(ValueError, match='identity key is missing'):
        preview20.create_preview_server(profile)
    assert contents(profile) == before


def test_port_validated_before_profile_is_created(tmp_path):
    profile = tmp_path/'preview'
    for port in (-1, 65536, True, '8750'):
        with pytest.raises(ValueError, match='port'):
            preview20.create_preview_server(profile, port)
    assert not profile.exists()


def test_preview_profile_lock_identity_and_idempotent_close(tmp_path):
    profile = tmp_path/'preview'
    first = preview20.create_preview_server(profile)
    try:
        assert first.server_address[0] == '127.0.0.1'
        assert first.messenger.listener is None
        assert not first.messenger.settings['resume_listener']
        assert first.messenger.approval_clients() == []
        assert first.messenger.contacts() == []
        assert first.messenger.channel_list() == []
        fingerprint = first.messenger.fingerprint
        raw_key = (profile/'identity.key').read_bytes()
        with pytest.raises(ValueError, match='already open'):
            preview20.create_preview_server(profile)
    finally:
        first.server_close()
        first.server_close()
    assert first._preview_ownership is None
    second = preview20.create_preview_server(profile)
    try:
        assert second.messenger.fingerprint == fingerprint
        assert (profile/'identity.key').read_bytes() == raw_key
    finally:
        second.server_close()


def test_inherited_legacy_and_messenger_homes_are_not_used_or_migrated(tmp_path, monkeypatch):
    legacy, stable = tmp_path/'legacy-folio', tmp_path/'stable-braid'
    legacy.mkdir()
    stable.mkdir()
    # An invalid database would fail if Folio attempted to copy or open it.
    (legacy/'folio.sqlite3').write_bytes(b'private legacy library; do not open')
    (stable/'messenger.sqlite3').write_bytes(b'private stable rig; do not open')
    monkeypatch.setenv('BRAID_FOLIO_LEGACY_HOME', str(legacy))
    monkeypatch.setenv('BRAID_MESSENGER_HOME', str(stable))
    before_legacy, before_stable = contents(legacy), contents(stable)
    profile = tmp_path/'preview'
    server = preview20.create_preview_server(profile)
    try:
        assert server.messenger.home == profile/'messenger'
        assert server.messenger.inbox == profile/'inbox'
        assert server.folio.home == profile/'messenger'/'folio'
        assert not (server.folio.home/'migration.json').exists()
        assert server.folio.store.list() == []
        assert contents(legacy) == before_legacy and contents(stable) == before_stable
        assert preview20.os.environ['BRAID_FOLIO_LEGACY_HOME'] == str(legacy)
    finally:
        server.server_close()


def test_failed_surface_start_releases_preview_ownership(tmp_path, monkeypatch):
    original = preview20.FolioSurface
    def fail(*args):
        raise ValueError('surface fixture failure')
    monkeypatch.setattr(preview20, 'FolioSurface', fail)
    profile = tmp_path/'preview'
    with pytest.raises(ValueError, match='surface fixture failure'):
        preview20.create_preview_server(profile)
    monkeypatch.setattr(preview20, 'FolioSurface', original)
    server = preview20.create_preview_server(profile)
    server.server_close()


def test_bound_preview_serves_real_workspace_and_folio(tmp_path):
    server = preview20.create_preview_server(tmp_path/'preview')
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        for route, fragment in [('/', b'Inbox'), ('/folio', b'folio'),
                                ('/api/messenger/state', ('"version": "'+__version__+'"').encode())]:
            connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
            try:
                connection.request('GET', route)
                response = connection.getresponse()
                body = response.read()
                assert response.status == 200, body
                assert fragment in body
            finally:
                connection.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(3)


@pytest.mark.parametrize('marker_value', [*preview20.LEGACY_MARKERS, preview20.MARKER])
def test_explicit_legacy_preview_profile_keeps_identity_and_marker(tmp_path, marker_value):
    """An explicitly chosen old preview can reopen; default 2.1 data stays separate."""
    profile = tmp_path/'legacy-preview'
    first = preview20.create_preview_server(profile)
    try:
        fingerprint = first.messenger.fingerprint
        key = (profile/'identity.key').read_bytes()
    finally:
        first.server_close()
    marker = json.dumps(marker_value)
    (profile/preview20.MARKER_NAME).write_text(marker)
    second = preview20.create_preview_server(profile)
    try:
        assert second.messenger.fingerprint == fingerprint
        assert (profile/'identity.key').read_bytes() == key
        assert (profile/preview20.MARKER_NAME).read_text() == marker
    finally:
        second.server_close()
