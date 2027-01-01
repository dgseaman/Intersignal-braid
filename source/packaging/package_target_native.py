"""Build native Windows setup or Linux DEB on its target host, without installing.

The input is a self-contained PyInstaller directory, never a Python launcher.
A disposable-profile boot smoke precedes packaging. This does not substitute
for model, persistence, installer-execution, or full platform qualification.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'packaging'))
from braid_client import __version__ as VERSION
from braid_client.release_identity import APP_NAME, BUNDLE_ID, PROFILE_SLUG
from package_native_installers import app_fingerprint, sha256


def run(command, **kwargs):
    return subprocess.run(command, check=True, **kwargs)


def native_inputs(app, system):
    app = Path(app)
    if app.is_symlink() or not app.is_dir() or app.name != APP_NAME:
        raise ValueError('Use the current self-contained target application directory.')
    extension, magic = ('.exe', b'MZ') if system == 'Windows' else ('', b'\x7fELF')
    gui, cli = app / (APP_NAME + extension), app / 'BraidCLI' / ('braid-client' + extension)
    for binary in (gui, cli):
        if binary.is_symlink() or not binary.is_file():
            raise ValueError('Both native GUI and separate companion CLI binaries are required.')
        with binary.open('rb') as handle:
            if handle.read(len(magic)) != magic:
                raise ValueError('Python scripts and shell launchers cannot be packaged as native binaries.')
        if not os.access(binary, os.X_OK):
            raise ValueError('Native application binaries must be executable.')
    return app.resolve(), gui.resolve(), cli.resolve(), app_fingerprint(app)


def target_architecture(system):
    machine = platform.machine().lower()
    if system == 'Windows':
        if machine not in ('amd64', 'x86_64'):
            raise ValueError('This Windows installer recipe requires a native x64 build host.')
        return 'x64'
    if machine in ('amd64', 'x86_64'):
        return 'amd64'
    if machine in ('aarch64', 'arm64'):
        return 'arm64'
    raise ValueError('This Linux installer recipe supports amd64 and arm64 target hosts.')


def smoke_native_app(gui, cli, workspace):
    """Boot actual binaries with no host Python discovery or live profile."""
    workspace = Path(workspace)
    env = dict(os.environ)
    for name in ('PYTHONHOME', 'PYTHONPATH', 'SSL_CERT_FILE', 'SSL_CERT_DIR',
                 'BRAID_MESSENGER_HOME', 'BRAID_RECEIVER_DIR', 'BRAID_FOLIO_LEGACY_HOME'):
        env.pop(name, None)
    env['PATH'] = str(Path(env.get('SYSTEMROOT', 'C:/Windows')) / 'System32') if platform.system() == 'Windows' else '/usr/bin:/bin'
    version = run([str(cli), '--version'], env=env, capture_output=True, text=True,
                  timeout=30, cwd=workspace)
    if version.stdout.strip() != VERSION:
        raise ValueError('The bundled companion CLI has a different version.')
    profile = workspace / 'disposable native installer profile'
    session = profile / 'session.json'
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with (workspace / 'native-boot.log').open('wb') as log:
        process = subprocess.Popen([str(gui), '--profile', str(profile), '--no-browser'],
            env=env, cwd=workspace, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 35
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise ValueError('The native application exited before its local workspace became ready.')
                if session.is_file():
                    try:
                        info = json.loads(session.read_text('utf-8'))
                        port = info['port']
                        if type(port) is not int or not 1024 <= port <= 65535:
                            raise ValueError('The native session reported an invalid port.')
                        base = 'http://127.0.0.1:' + str(port)
                        with opener.open(base + '/api/messenger/state', timeout=2) as response:
                            state = json.load(response)
                        break
                    except (OSError, KeyError, json.JSONDecodeError):
                        pass
                time.sleep(.1)
            else:
                raise ValueError('The native application did not become ready within 35 seconds.')
            if (state.get('version') != VERSION or state.get('peers') != [] or
                    state.get('listener', {}).get('running') is not False or
                    Path(state.get('inbox_path', '')).resolve() != (profile / 'inbox').resolve()):
                raise ValueError('The native app did not use a fresh isolated current-version profile.')
            request = urllib.request.Request(base + '/api/messenger/shutdown', data=b'{}',
                headers={'Content-Type': 'application/json', 'X-Braid-CSRF': state['csrf']})
            with opener.open(request, timeout=3) as response:
                if json.load(response).get('shutting_down') is not True:
                    raise ValueError('The native application did not acknowledge shutdown.')
            process.wait(15)
            if process.returncode != 0 or session.exists():
                raise ValueError('The native application did not shut down cleanly.')
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(10)
                except subprocess.TimeoutExpired:
                    process.kill(); process.wait(10)
    return {'passed': True, 'version': VERSION,
            'method': 'Actual bundled CLI version and GUI fresh-profile boot/shutdown with restricted PATH',
            'full_native_qualification': False, 'model_invoked': False, 'user_profile_opened': False}


def _inno_literal(value):
    value = str(value)
    if any(ord(char) < 32 for char in value):
        raise ValueError('Installer paths cannot contain control characters.')
    return value.replace('{', '{{').replace('"', '""')


def windows_setup_spec(app, output, stem):
    return '\n'.join([
        '; Generated native installer; profiles are intentionally outside {app}.',
        '[Setup]', 'AppId=' + BUNDLE_ID, 'AppName=' + APP_NAME, 'AppVersion=' + VERSION,
        'AppPublisher=Intersignal', 'DefaultDirName={localappdata}\\Programs\\Intersignal\\' + APP_NAME,
        'DefaultGroupName=' + APP_NAME, 'PrivilegesRequired=lowest', 'ArchitecturesAllowed=x64compatible',
        'ArchitecturesInstallIn64BitMode=x64compatible', 'UninstallDisplayIcon={app}\\' + APP_NAME + '.exe',
        'OutputDir=' + _inno_literal(output), 'OutputBaseFilename=' + stem,
        'Compression=lzma2', 'SolidCompression=yes', 'WizardStyle=modern',
        '[Files]', 'Source: "' + _inno_literal(Path(app) / '*') + '"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs',
        '[Icons]', 'Name: "{group}\\' + APP_NAME + '"; Filename: "{app}\\' + APP_NAME + '.exe"',
        'Name: "{userdesktop}\\' + APP_NAME + '"; Filename: "{app}\\' + APP_NAME + '.exe"; Tasks: desktopicon',
        '[Tasks]', 'Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked',
        # No Run, UninstallDelete, Registry, profile copying, or startup entry.
        ''])


def build_target_installer(app, output, *, iscc=None):
    system = platform.system()
    if system not in ('Windows', 'Linux'):
        raise ValueError('Build Windows or Linux native installers on their target OS; use the macOS packager on a Mac.')
    architecture = target_architecture(system)
    app, gui, cli, fingerprint = native_inputs(app, system)
    output = Path(output)
    if output.is_symlink() or (output.exists() and not output.is_dir()):
        raise ValueError('Use an ordinary native installer output directory.')
    output = output.resolve()
    if app == output or app in output.parents or output in app.parents:
        raise ValueError('Keep installer outputs separate from the native application.')
    tool = (iscc or shutil.which('ISCC.exe') or shutil.which('iscc')) if system == 'Windows' else shutil.which('dpkg-deb')
    if not tool:
        raise ValueError('Install Inno Setup 6 on the Windows build host.' if system == 'Windows' else
                         'Install dpkg-deb on the Linux build host.')
    extension = '.exe' if system == 'Windows' else '.deb'
    stem = 'Braid-' + VERSION + '-' + system + '-' + architecture + ('-setup' if system == 'Windows' else '')
    artifact, sidecar = output / (stem + extension), output / (stem + '-installer.json')
    if any(path.exists() or path.is_symlink() for path in (artifact, sidecar)):
        raise ValueError('Refusing to overwrite an existing native installer.')
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='braid-target-native-', dir=output.parent) as temporary:
        work = Path(temporary)
        smoke = smoke_native_app(gui, cli, work)
        if app_fingerprint(app) != fingerprint:
            raise ValueError('The native app changed during the boot smoke.')
        if system == 'Windows':
            spec = work / 'native-installer.iss'
            spec.write_text(windows_setup_spec(app, work, stem), encoding='utf-8-sig')
            run([str(tool), '/Qp', str(spec)])
            built = work / artifact.name
        else:
            package = work / 'debian-root'
            application = package / 'opt/intersignal' / PROFILE_SLUG
            application.parent.mkdir(parents=True)
            shutil.copytree(app, application, symlinks=True)
            if app_fingerprint(application) != fingerprint:
                raise ValueError('The Linux package staging changed native files or links.')
            control = package / 'DEBIAN'; control.mkdir()
            deb_version = re.sub(r'(a|b|rc)([0-9]+)$', r'~\1\2', VERSION)
            name = 'intersignal-' + PROFILE_SLUG
            (control / 'control').write_text(
                'Package: ' + name + '\nVersion: ' + deb_version + '\nArchitecture: ' + architecture +
                '\nMaintainer: Intersignal <dev@intersignal.org>\nDepends: libc6, libgcc-s1, libstdc++6\nRecommends: xdg-utils\n'
                'Description: Local personal intelligence workspace preview\n Bundled native runtime; model server and weights are configured separately.\n', encoding='utf-8')
            desktop = package / 'usr/share/applications'; desktop.mkdir(parents=True)
            (desktop / (PROFILE_SLUG + '.desktop')).write_text(
                '[Desktop Entry]\nType=Application\nName=' + APP_NAME + '\nComment=Local personal intelligence workspace preview\n'
                'Exec="/opt/intersignal/' + PROFILE_SLUG + '/' + APP_NAME + '"\nTerminal=false\nCategories=Office;\n', encoding='utf-8')
            built = work / artifact.name
            run([str(tool), '--root-owner-group', '--build', str(package), str(built)])
            run([str(tool), '--info', str(built)], capture_output=True, text=True)
            run([str(tool), '--contents', str(built)], capture_output=True, text=True)
        if not built.is_file() or built.stat().st_size == 0:
            raise ValueError('The native installer compiler produced no artifact.')
        report = {'schema': 'intersignal.braid.target-native-installer.v1', 'version': VERSION,
            'app_name': APP_NAME, 'platform': system, 'architecture': architecture,
            'app_fingerprint': fingerprint, 'native_boot_smoke': smoke,
            'installer_execution_tested': False, 'full_native_qualification': False,
            'signed': False, 'host_python_required_by_installed_app': False,
            'profile_modified_by_packager': False,
            'artifact': {'file': artifact.name, 'bytes': built.stat().st_size, 'sha256': sha256(built)}}
        staged_report = work / sidecar.name
        staged_report.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        installed = []
        try:
            for source, destination in ((built, artifact), (staged_report, sidecar)):
                os.link(source, destination); installed.append(destination)
        except BaseException:
            for path in installed: path.unlink(missing_ok=True)
            raise
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--iscc', help='Installed Inno Setup 6 compiler path, Windows only.')
    args = parser.parse_args(argv)
    print(json.dumps(build_target_installer(args.app_dir, args.output, iscc=args.iscc), indent=2))


if __name__ == '__main__': main()
