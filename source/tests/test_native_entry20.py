"""Preview startup refuses invalid profiles and reuses only an owned session."""
from unittest.mock import Mock
from braid_client import __version__
from braid_client import native_entry
from braid_client.preview20 import PreviewProfileInUse


def test_invalid_profile_cannot_fall_back_to_another_running_session(tmp_path,monkeypatch):
    monkeypatch.setattr(native_entry,'create_preview_server',Mock(side_effect=ValueError('Invalid profile')))
    session=Mock(return_value=('http://127.0.0.1:1234',{},None))
    monkeypatch.setattr(native_entry,'running_session',session)
    assert native_entry.main(['--profile',str(tmp_path/'bad'),'--no-browser'])==2
    session.assert_not_called()
    assert not (tmp_path/'bad').exists()


def test_only_profile_ownership_conflict_reuses_matching_preview(tmp_path,monkeypatch):
    monkeypatch.setattr(native_entry,'create_preview_server',Mock(side_effect=PreviewProfileInUse('Owned')))
    monkeypatch.setattr(native_entry,'running_session',Mock(return_value=('http://127.0.0.1:1234',{},None)))
    browser=Mock();monkeypatch.setattr(native_entry.webbrowser,'open',browser)
    assert native_entry.main(['--profile',str(tmp_path/'preview'),'--no-browser'])==0
    browser.assert_not_called()


def test_native_version_does_not_open_a_profile(tmp_path,monkeypatch,capsys):
    factory=Mock();monkeypatch.setattr(native_entry,'create_preview_server',factory)
    assert native_entry.main(['--profile',str(tmp_path/'unused'),'--version'])==0
    assert __version__ in capsys.readouterr().out
    factory.assert_not_called()
    assert not (tmp_path/'unused').exists()
