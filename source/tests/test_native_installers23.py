"""Installer delivery preserves a qualified app and never installs or opens data."""
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess

import pytest


def load_script(name):
    path = Path(__file__).parents[1] / 'packaging' / (name + '.py')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def installer():
    return load_script('package_native_installers')


@pytest.fixture
def app(tmp_path, installer):
    app = tmp_path / 'path with spaces' / (installer.APP_NAME + '.app')
    (app / 'Contents/MacOS').mkdir(parents=True)
    (app / 'Contents/Resources/BraidCLI').mkdir(parents=True)
    for name in (installer.APP_NAME, 'braid-client'):
        path = app / 'Contents/MacOS' / name
        path.write_bytes(b'fixture executable'); path.chmod(0o755)
    library = app / 'Contents/Resources/library.dylib'
    library.write_bytes(b'immutable bundled fixture library')
    (app / 'Contents/Resources/BraidCLI/shared.dylib').symlink_to('../library.dylib')
    info = {'CFBundleIdentifier': installer.BUNDLE_ID,
            'CFBundleShortVersionString': installer.SHORT_VERSION,
            'CFBundleVersion': installer.MAC_BUILD,
            'CFBundleName': installer.APP_NAME, 'CFBundleExecutable': installer.APP_NAME}
    (app / 'Contents/Info.plist').write_bytes(plistlib.dumps(info))
    return app


def evidence(installer, app, path):
    path.write_text(json.dumps({'passed': True, 'version': installer.VERSION,
        'architecture': 'arm64', 'platform': 'Darwin 15.5',
        'checks': ['actual qualified app fixture'], 'count': 1,
        'app_fingerprint': installer.app_fingerprint(app)}))
    return path


def mock_tools(installer, monkeypatch, *, unsafe_payload=False):
    calls, state = [], {}
    monkeypatch.setattr(installer.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(installer.platform, 'machine', lambda: 'arm64')

    def run(args, **kwargs):
        calls.append(list(args))
        tool = Path(args[0]).name
        if tool == 'ditto':
            shutil.copytree(args[1], args[2], symlinks=True)
        elif tool == 'hdiutil' and args[1] == 'create':
            state['dmg_stage'] = Path(args[args.index('-srcfolder') + 1])
            Path(args[-1]).write_bytes(b'fixture dmg')
        elif tool == 'hdiutil' and args[1] == 'makehybrid':
            state['dmg_stage'] = Path(args[-1])
            Path(args[args.index('-o') + 1]).write_bytes(b'fixture raw hybrid')
        elif tool == 'hdiutil' and args[1] == 'convert':
            Path(args[args.index('-o') + 1]).write_bytes(b'fixture complete UDZO')
        elif tool == 'hdiutil' and args[1] == 'attach':
            mount = Path(args[args.index('-mountpoint') + 1])
            shutil.copytree(state['dmg_stage'], mount, symlinks=True, dirs_exist_ok=True)
        elif tool == 'pkgbuild' and '--analyze' in args:
            Path(args[-1]).write_bytes(plistlib.dumps([{
                'RootRelativeBundlePath': 'Applications/' + installer.APP_NAME + '.app',
                'BundleIsRelocatable': True}]))
        elif tool == 'pkgbuild':
            components = Path(args[args.index('--component-plist') + 1])
            parsed = plistlib.loads(components.read_bytes())
            assert parsed[0]['BundleIsRelocatable'] is False
            assert parsed[0]['BundleHasStrictIdentifier'] is True
            assert '--scripts' not in args
            assert args[args.index('--filter') + 1] == r'(^|/)\._'
            assert kwargs['env']['COPYFILE_DISABLE'] == '1'
            state['pkg_stage'] = Path(args[args.index('--root') + 1])
            Path(args[-1]).write_bytes(b'fixture pkg')
        elif tool == 'pkgutil' and '--payload-files' in args:
            value = 'Applications\nApplications/' + installer.APP_NAME + '.app\n'
            if unsafe_payload: value += 'Library/LaunchDaemons/unrequested.plist\n'
            return subprocess.CompletedProcess(args, 0, stdout=value, stderr='')
        elif tool == 'pkgutil' and '--expand-full' in args:
            shutil.copytree(state['pkg_stage'], Path(args[-1]) / 'Payload', symlinks=True)
        elif tool == '7zz' and args[1] == 'x':
            if '-so' in args:
                archive_path = args[4]
                relative = Path(archive_path).relative_to(installer.APP_NAME)
                source = state['dmg_stage'] / relative
                return subprocess.CompletedProcess(args, 0, stdout=os.readlink(source).encode('utf-8'), stderr=b'')
            extracted = Path(next(arg[2:] for arg in args if arg.startswith('-o')))
            exclusion_path = Path(next(arg[3:] for arg in args if arg.startswith('-x@')))
            exclusions = exclusion_path.read_text('utf-8').splitlines()
            assert installer.APP_NAME + '/Applications' in exclusions
            shutil.copytree(state['dmg_stage'], extracted / installer.APP_NAME,
                            symlinks=True, dirs_exist_ok=True)
            for name in exclusions:
                path = extracted / name
                if path.is_symlink(): path.unlink()
        return subprocess.CompletedProcess(args, 0, stdout='', stderr='')
    monkeypatch.setattr(installer, 'run', run)
    return calls


def test_fingerprint_is_relocatable_and_ignores_timestamps(installer, app, tmp_path):
    original = installer.app_fingerprint(app)
    other = tmp_path / 'new location.app'
    shutil.copytree(app, other, symlinks=True)
    for path in other.rglob('*'):
        if not path.is_symlink(): os.utime(path, (1, 2))
    assert installer.app_fingerprint(other) == original
    (other / 'Contents/Resources/library.dylib').write_bytes(b'different content')
    assert installer.app_fingerprint(other) != original


def test_fingerprint_includes_modes_and_link_targets(installer, app):
    original = installer.app_fingerprint(app)
    executable = app / 'Contents/MacOS' / installer.APP_NAME
    executable.chmod(0o700)
    assert installer.app_fingerprint(app) != original
    executable.chmod(0o755)
    assert installer.app_fingerprint(app) == original
    link = app / 'Contents/Resources/BraidCLI/shared.dylib'
    link.unlink(); link.symlink_to('.././library.dylib')
    assert installer.app_fingerprint(app) != original


@pytest.mark.parametrize('target', ['/tmp/absolute-library.dylib', '../../../outside', 'missing'])
def test_dangling_absolute_or_escaping_links_are_rejected(installer, app, target):
    link = app / 'Contents/Resources/BraidCLI/shared.dylib'
    link.unlink(); link.symlink_to(target)
    with pytest.raises(ValueError, match='symlink'):
        installer.app_fingerprint(app)


@pytest.mark.parametrize('change', ['fingerprint', 'version', 'architecture', 'failed', 'checks'])
def test_stale_or_incomplete_native_evidence_is_rejected_before_packaging(installer, app, tmp_path, monkeypatch, change):
    calls = mock_tools(installer, monkeypatch)
    path = evidence(installer, app, tmp_path / 'native.json')
    value = json.loads(path.read_text())
    if change == 'fingerprint': value['app_fingerprint'] = '0' * 64
    if change == 'version': value['version'] = '0.0.0'
    if change == 'architecture': value['architecture'] = 'x86_64'
    if change == 'failed': value['passed'] = False
    if change == 'checks': value['count'] = 2
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError):
        installer.build_installers(app, tmp_path / 'installers', path)
    assert calls == []


def test_builds_both_installers_with_exact_app_and_preview_only_payload(installer, app, tmp_path, monkeypatch):
    calls = mock_tools(installer, monkeypatch)
    original = installer.app_fingerprint(app)
    path = evidence(installer, app, tmp_path / 'native.json')
    out = tmp_path / 'installer output with spaces'
    result = installer.build_installers(app, out, path)
    assert installer.app_fingerprint(app) == original
    assert result['app_fingerprint'] == original
    assert result['dmg_mounted_app_matches'] and result['pkg_payload_paths_checked']
    assert result['pkg_extracted_app_matches']
    assert not result['package_install_executed'] and not result['profile_modified_by_packager']
    assert not result['pkg_signed'] and not result['notarized']
    assert {Path(a['file']).suffix for a in result['artifacts']} == {'.dmg', '.pkg'}
    assert all((out / a['file']).is_file() for a in result['artifacts'])
    assert any(args[1] == 'attach' and '-readonly' in args for args in calls if Path(args[0]).name == 'hdiutil')
    assert not any(Path(args[0]).name == 'installer' for args in calls)
    assert not any('--scripts' in args for args in calls)
    with pytest.raises(ValueError, match='overwrite'):
        installer.build_installers(app, out, path)


def test_extra_installer_payload_is_rejected_without_publishing_artifacts(installer, app, tmp_path, monkeypatch):
    mock_tools(installer, monkeypatch, unsafe_payload=True)
    path = evidence(installer, app, tmp_path / 'native.json')
    out = tmp_path / 'installers'
    with pytest.raises(ValueError, match='outside'):
        installer.build_installers(app, out, path)
    assert list(out.iterdir()) == []


def test_same_source_app_cannot_be_replaced_or_packaged_with_wrong_identity(installer, app, tmp_path, monkeypatch):
    mock_tools(installer, monkeypatch)
    path = evidence(installer, app, tmp_path / 'native.json')
    with pytest.raises(ValueError, match='separate'):
        installer.build_installers(app, app / 'installers', path)
    assert not (app / 'installers').exists()
    info_path = app / 'Contents/Info.plist'
    info = plistlib.loads(info_path.read_bytes()); info['CFBundleIdentifier'] = 'other.app'
    info_path.write_bytes(plistlib.dumps(info))
    with pytest.raises(ValueError, match='identity'):
        installer.build_installers(app, tmp_path / 'installers', path)


def test_other_operating_systems_must_build_their_own_native_installers(installer, app, tmp_path, monkeypatch):
    monkeypatch.setattr(installer.platform, 'system', lambda: 'Linux')
    with pytest.raises(ValueError, match='cross-built'):
        installer.build_installers(app, tmp_path / 'installers', tmp_path / 'missing-report.json')


def test_empty_package_payload_cannot_be_reported_as_a_valid_installer(installer):
    with pytest.raises(ValueError, match='does not contain'):
        installer._assert_payload_paths('.\nApplications\n')


def test_only_exact_generated_appledouble_ancestor_paths_are_allowed(installer):
    listing = '.\n./Applications\n./Applications/' + installer.APP_NAME + '.app\n'
    listing += './._Applications\n./Applications/._' + installer.APP_NAME + '.app\n'
    assert installer._assert_payload_paths(listing) == [
        '._Applications', 'Applications/._' + installer.APP_NAME + '.app']
    for extra in ('./._Other', './Applications/._Other.app', './Library/LaunchDaemons/._unrequested'):
        with pytest.raises(ValueError, match='outside') as error:
            installer._assert_payload_paths(listing + extra + '\n')
        assert extra[2:] in str(error.value)


def test_preserved_ancestor_sidecars_must_be_real_appledouble_not_links_or_code(installer, tmp_path):
    payload = tmp_path / 'Payload'; payload.mkdir()
    sidecar = payload / '._Applications'
    installer._check_pkg_metadata(tmp_path, ['._Applications'])  # macOS can consume the metadata.
    sidecar.write_bytes(b'\x00\x05\x16\x07' + b'fixture metadata')
    installer._check_pkg_metadata(tmp_path, ['._Applications'])
    sidecar.write_bytes(b'#!/bin/sh\n')
    with pytest.raises(ValueError, match='not AppleDouble'):
        installer._check_pkg_metadata(tmp_path, ['._Applications'])
    sidecar.unlink(); sidecar.symlink_to('missing')
    with pytest.raises(ValueError, match='must not be a symlink'):
        installer._check_pkg_metadata(tmp_path, ['._Applications'])


@pytest.mark.parametrize('formats', ['pkg', 'dmg'])
def test_each_installer_builds_independently_with_only_its_own_verification(installer, app, tmp_path, monkeypatch, formats):
    calls = mock_tools(installer, monkeypatch)
    path = evidence(installer, app, tmp_path / 'native.json')
    result = installer.build_installers(app, tmp_path / 'installers', path, formats=formats)
    assert result['selected_formats'] == [formats]
    assert len(result['artifacts']) == 1 and Path(result['artifacts'][0]['file']).suffix == '.' + formats
    if formats == 'pkg':
        assert not any(Path(args[0]).name == 'hdiutil' for args in calls)
        assert result['dmg_mounted_app_matches'] is None and result['dmg_signed'] is None
        assert result['pkg_extracted_app_matches'] is True
    else:
        assert not any(Path(args[0]).name in ('pkgbuild', 'pkgutil') for args in calls)
        assert result['pkg_payload_paths_checked'] is None and result['pkg_extracted_app_matches'] is None
        assert result['pkg_signed'] is None


def test_failed_dmg_support_does_not_block_separate_pkg_delivery(installer, app, tmp_path, monkeypatch):
    calls = mock_tools(installer, monkeypatch)
    original_run = installer.run
    def no_disk_images(args, **kwargs):
        if Path(args[0]).name == 'hdiutil':
            raise subprocess.CalledProcessError(6, args, stderr='Device not configured')
        return original_run(args, **kwargs)
    monkeypatch.setattr(installer, 'run', no_disk_images)
    path = evidence(installer, app, tmp_path / 'native.json')
    output = tmp_path / 'installers'
    with pytest.raises(subprocess.CalledProcessError):
        installer.build_installers(app, output, path)
    assert list(output.iterdir()) == []
    result = installer.build_installers(app, output, path, formats='pkg')
    assert len(result['artifacts']) == 1 and result['artifacts'][0]['file'].endswith('.pkg')
    assert result['dmg_mounted_app_matches'] is None


def test_changed_extracted_pkg_cannot_publish_an_installer(installer, app, tmp_path, monkeypatch):
    mock_tools(installer, monkeypatch)
    original_run = installer.run
    def changed_payload(args, **kwargs):
        result = original_run(args, **kwargs)
        if Path(args[0]).name == 'pkgutil' and '--expand-full' in args:
            (Path(args[-1]) / 'Payload/Applications' / app.name / 'Contents/Resources/library.dylib').write_bytes(b'damaged')
        return result
    monkeypatch.setattr(installer, 'run', changed_payload)
    path = evidence(installer, app, tmp_path / 'native.json')
    output = tmp_path / 'installers'
    with pytest.raises(ValueError, match='extracted installer payload'):
        installer.build_installers(app, output, path, formats='pkg')
    assert list(output.iterdir()) == []


def verifier_file(tmp_path):
    path = tmp_path / '7zz'
    path.write_bytes(b'fixture external verifier'); path.chmod(0o755)
    return path


def test_userspace_dmg_test_and_extraction_never_claim_a_mount(installer, app, tmp_path, monkeypatch):
    calls = mock_tools(installer, monkeypatch)
    path = evidence(installer, app, tmp_path / 'native.json')
    verifier = verifier_file(tmp_path)
    result = installer.build_installers(app, tmp_path / 'installers', path,
                                       formats='dmg', dmg_verifier=verifier)
    assert result['dmg_verification_method'] == 'userspace_hfs_extraction'
    assert result['dmg_mounted_app_matches'] is None
    assert result['dmg_extracted_app_matches'] is True
    assert result['dmg_verifier_sha256'] == installer.sha256(verifier)
    assert result['dmg_symlink_targets_verified'] == 1
    operations = [args[1] for args in calls if Path(args[0]).name == 'hdiutil']
    assert operations == ['makehybrid', 'convert', 'verify']
    assert [args[1] for args in calls if Path(args[0]).name == '7zz'] == ['t', 'x', 'x']
    extraction = next(args for args in calls if Path(args[0]).name == '7zz' and args[1] == 'x' and '-so' not in args)
    assert '-scsUTF-8' in extraction and '-spd' in extraction
    assert len([arg for arg in extraction if arg.startswith('-x@')]) == 1
    assert not any('-snld' in args for args in calls)
    assert result['pkg_extracted_app_matches'] is None


@pytest.mark.parametrize('failure', ['test', 'changed_extraction'])
def test_userspace_verification_failure_cannot_publish_dmg(installer, app, tmp_path, monkeypatch, failure):
    mock_tools(installer, monkeypatch)
    original_run = installer.run
    def fail(args, **kwargs):
        if Path(args[0]).name == '7zz' and args[1] == 't' and failure == 'test':
            raise subprocess.CalledProcessError(2, args, stderr='Unexpected end of data')
        result = original_run(args, **kwargs)
        if Path(args[0]).name == '7zz' and args[1] == 'x' and '-so' not in args and failure == 'changed_extraction':
            extracted = Path(next(arg[2:] for arg in args if arg.startswith('-o')))
            (extracted / installer.APP_NAME / app.name / 'Contents/Resources/library.dylib').write_bytes(b'changed')
        return result
    monkeypatch.setattr(installer, 'run', fail)
    path = evidence(installer, app, tmp_path / 'native.json')
    output = tmp_path / 'installers'
    with pytest.raises((subprocess.CalledProcessError, ValueError)):
        installer.build_installers(app, output, path, formats='dmg', dmg_verifier=verifier_file(tmp_path))
    assert list(output.iterdir()) == []


@pytest.mark.parametrize('wrong_target', [b'../../outside', b'../library.dylib\n', b''])
def test_image_symlink_target_bytes_must_exactly_match_qualified_source(installer, app, tmp_path, monkeypatch, wrong_target):
    mock_tools(installer, monkeypatch)
    original_run = installer.run
    def wrong(args, **kwargs):
        if Path(args[0]).name == '7zz' and '-so' in args:
            return subprocess.CompletedProcess(args, 0, stdout=wrong_target, stderr=b'')
        return original_run(args, **kwargs)
    monkeypatch.setattr(installer, 'run', wrong)
    path = evidence(installer, app, tmp_path / 'native.json')
    output = tmp_path / 'installers'
    with pytest.raises(ValueError, match='symlink target differs'):
        installer.build_installers(app, output, path, formats='dmg', dmg_verifier=verifier_file(tmp_path))
    assert list(output.iterdir()) == []


def test_legitimate_app_applications_folder_is_not_excluded(installer, app, tmp_path, monkeypatch):
    folder = app / 'Contents/Resources/Applications'; folder.mkdir()
    (folder / 'retained.txt').write_text('Legitimate application content')
    mock_tools(installer, monkeypatch)
    path = evidence(installer, app, tmp_path / 'native.json')
    result = installer.build_installers(app, tmp_path / 'installers', path,
        formats='dmg', dmg_verifier=verifier_file(tmp_path))
    assert result['dmg_extracted_app_matches'] is True


@pytest.fixture
def target_installer():
    return load_script('package_target_native')


def target_app(module, tmp_path, system):
    app = tmp_path / module.APP_NAME
    (app / 'BraidCLI').mkdir(parents=True)
    suffix, header = ('.exe', b'MZ') if system == 'Windows' else ('', b'\x7fELF')
    for path in (app / (module.APP_NAME + suffix), app / 'BraidCLI' / ('braid-client' + suffix)):
        path.write_bytes(header + b'fixture native executable'); path.chmod(0o755)
    return app


@pytest.mark.parametrize('system', ['Windows', 'Linux'])
def test_target_packager_requires_native_binaries_not_python_launchers(target_installer, tmp_path, system):
    app = target_app(target_installer, tmp_path, system)
    suffix = '.exe' if system == 'Windows' else ''
    (app / (target_installer.APP_NAME + suffix)).write_text('#!/usr/bin/env python\n')
    with pytest.raises(ValueError, match='launchers'):
        target_installer.native_inputs(app, system)


def test_windows_recipe_installs_program_separately_from_user_profile(target_installer, tmp_path):
    text = target_installer.windows_setup_spec(tmp_path / 'native app', tmp_path / 'output', 'fixture-setup')
    assert 'DefaultDirName={localappdata}\\Programs\\Intersignal\\' in text
    assert 'PrivilegesRequired=lowest' in text
    assert '[Run]' not in text and '[UninstallDelete]' not in text and '[Registry]' not in text
    assert 'AppId=' + target_installer.BUNDLE_ID in text
    assert 'recursesubdirs' in text and '.exe"' in text


@pytest.mark.parametrize('system,machine,expected', [
    ('Windows', 'AMD64', 'x64'), ('Windows', 'x86_64', 'x64'),
    ('Linux', 'x86_64', 'amd64'), ('Linux', 'aarch64', 'arm64')])
def test_target_architecture_names_are_explicit(target_installer, monkeypatch, system, machine, expected):
    monkeypatch.setattr(target_installer.platform, 'machine', lambda: machine)
    assert target_installer.target_architecture(system) == expected


def test_no_cross_built_native_target_is_claimed_on_mac(target_installer, tmp_path, monkeypatch):
    monkeypatch.setattr(target_installer.platform, 'system', lambda: 'Darwin')
    with pytest.raises(ValueError, match='target OS'):
        target_installer.build_target_installer(tmp_path / 'missing', tmp_path / 'output')


@pytest.mark.parametrize('system', ['Windows', 'Linux'])
def test_target_installer_runs_smoke_before_build_and_reports_unqualified_execution(target_installer, tmp_path, monkeypatch, system):
    module = target_installer
    app = target_app(module, tmp_path, system)
    monkeypatch.setattr(module.platform, 'system', lambda: system)
    monkeypatch.setattr(module.platform, 'machine', lambda: 'x86_64')
    monkeypatch.setattr(module.shutil, 'which', lambda name: '/fixture/' + name)
    seen = []
    def smoke(gui, cli, work):
        seen.append(('smoke', str(gui), str(cli)))
        return {'passed': True, 'full_native_qualification': False}
    monkeypatch.setattr(module, 'smoke_native_app', smoke)
    def run(args, **kw):
        assert seen and seen[0][0] == 'smoke'
        seen.append(('tool', args))
        if system == 'Windows':
            spec = Path(args[-1]).read_text('utf-8-sig')
            output = next(line.split('=', 1)[1] for line in spec.splitlines() if line.startswith('OutputDir='))
            stem = next(line.split('=', 1)[1] for line in spec.splitlines() if line.startswith('OutputBaseFilename='))
            (Path(output) / (stem + '.exe')).write_bytes(b'MZ fixture setup')
        elif '--build' in args:
            root = Path(args[-2])
            assert not list((root / 'DEBIAN').glob('*inst'))
            assert (root / 'opt/intersignal' / module.PROFILE_SLUG / module.APP_NAME).is_file()
            desktop = next((root / 'usr/share/applications').iterdir()).read_text()
            assert 'Terminal=false' in desktop
            assert 'profile' not in desktop
            Path(args[-1]).write_bytes(b'fixture DEB archive')
        return subprocess.CompletedProcess(args, 0, stdout='', stderr='')
    monkeypatch.setattr(module, 'run', run)
    result = module.build_target_installer(app, tmp_path / 'native outputs')
    assert result['native_boot_smoke']['passed']
    assert result['installer_execution_tested'] is False and result['full_native_qualification'] is False
    assert result['signed'] is False and result['host_python_required_by_installed_app'] is False
    assert (tmp_path / 'native outputs' / result['artifact']['file']).is_file()


def test_failed_native_smoke_cannot_publish_target_artifacts(target_installer, tmp_path, monkeypatch):
    module = target_installer
    app = target_app(module, tmp_path, 'Linux')
    monkeypatch.setattr(module.platform, 'system', lambda: 'Linux')
    monkeypatch.setattr(module.platform, 'machine', lambda: 'x86_64')
    monkeypatch.setattr(module.shutil, 'which', lambda name: '/fixture/dpkg-deb')
    def failed(*args): raise ValueError('Native runtime failed')
    monkeypatch.setattr(module, 'smoke_native_app', failed)
    output = tmp_path / 'native outputs'
    with pytest.raises(ValueError, match='Native runtime failed'):
        module.build_target_installer(app, output)
    assert list(output.iterdir()) == []
