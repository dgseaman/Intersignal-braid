"""Exercise the real relocatable native launcher without any installed profile."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest


def module():
    path = Path(__file__).parents[1] / 'packaging/macos/build_cli_launcher.py'
    spec = importlib.util.spec_from_file_location('native_cli_build23', path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


@pytest.fixture
def launcher(tmp_path):
    if sys.platform != 'darwin':
        pytest.skip('Actual Mac native compiler and executable check')
    if subprocess.run(['/usr/bin/xcrun', '--find', 'clang'], capture_output=True).returncode:
        pytest.skip('Mac command line compiler unavailable')
    app = tmp_path / 'app with spaces.app'
    output = app / 'Contents/MacOS/braid-client'
    output.parent.mkdir(parents=True)
    module().compile_launcher(output)
    companion = app / 'Contents/Resources/BraidCLI/braid-client'
    companion.parent.mkdir(parents=True)
    return output, companion


def test_real_native_launcher_preserves_arguments_environment_stdio_and_exit(launcher):
    output, companion = launcher
    companion.write_text('#!/bin/sh\nprintf "%s\\0" "$BRAID_LAUNCHER_FIXTURE" "$@"\ncat\nexit 23\n')
    companion.chmod(0o755)
    args = ['space argument', '雪 Δ', '$HOME `false`', '', 'line\nbreak']
    result = subprocess.run([str(output), *args], input=b'stdin survives', capture_output=True,
                            env=dict(os.environ, BRAID_LAUNCHER_FIXTURE='fixture environment'))
    expected = b'\0'.join(value.encode() for value in ['fixture environment', *args]) + b'\0stdin survives'
    assert result.returncode == 23 and result.stdout == expected and result.stderr == b''
    assert output.read_bytes()[:4] in (b'\xcf\xfa\xed\xfe', b'\xfe\xed\xfa\xcf')


def test_real_native_launcher_rejects_missing_or_escaping_companion(launcher, tmp_path):
    output, companion = launcher
    result = subprocess.run([str(output)], capture_output=True)
    assert result.returncode == 127 and b'resolve bundled companion' in result.stderr
    companion.symlink_to('/bin/echo')
    result = subprocess.run([str(output), 'must not execute outside'], capture_output=True)
    assert result.returncode == 126 and b'must remain inside' in result.stderr and result.stdout == b''


def test_real_native_launcher_rejects_location_outside_app(launcher, tmp_path):
    output, _ = launcher
    outside = tmp_path / 'standalone launcher'
    shutil.copy2(output, outside)
    result = subprocess.run([str(outside)], capture_output=True)
    assert result.returncode == 126 and b'must remain in its application bundle' in result.stderr


def test_compile_refuses_unrequested_replacement_and_symlinks(tmp_path, monkeypatch):
    build = module()
    monkeypatch.setattr(build.platform, 'system', lambda: 'Darwin')
    output = tmp_path / 'preview.app/Contents/MacOS/braid-client'
    output.parent.mkdir(parents=True)
    output.write_bytes(b'preserve existing')
    with pytest.raises(ValueError, match='existing launcher'):
        build.compile_launcher(output)
    assert output.read_bytes() == b'preserve existing'
    output.unlink(); output.symlink_to('/bin/echo')
    with pytest.raises(ValueError, match='symlinks'):
        build.compile_launcher(output, replace=True)


def test_mac_launcher_requires_mac_host(tmp_path, monkeypatch):
    build = module()
    monkeypatch.setattr(build.platform, 'system', lambda: 'Linux')
    with pytest.raises(ValueError, match='macOS'):
        build.compile_launcher(tmp_path / 'braid-client')
