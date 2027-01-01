"""Standard-library bootstrap for the public Python-required launchers."""
from __future__ import annotations
import argparse
from contextlib import contextmanager
from email.parser import BytesParser
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import sysconfig
import venv
import zipfile

VERSION = '2.6.1'
ROOT = Path(__file__).resolve().parent
ENTRY = 'from braid_client.native_entry import main;raise SystemExit(main())'


def default_profile():
    home = Path.home()
    if sys.platform == 'darwin': return home/'Library'/'Application Support'/'Intersignal'/'Braid 2.6 Preview'
    if sys.platform == 'win32': return Path(os.environ.get('LOCALAPPDATA', str(home/'AppData'/'Local')))/'Intersignal'/'Braid 2.6 Preview'
    return Path(os.environ.get('XDG_DATA_HOME', str(home/'.local'/'share')))/'intersignal'/'braid-2.6-preview'


def cache_home():
    home = Path.home()
    if sys.platform == 'darwin': return home/'Library'/'Caches'/'Intersignal'/'Braid Runtimes'
    if sys.platform == 'win32': return Path(os.environ.get('LOCALAPPDATA', str(home/'AppData'/'Local')))/'Intersignal'/'Braid Runtimes'
    return Path(os.environ.get('XDG_CACHE_HOME', str(home/'.cache')))/'intersignal'/'braid-runtimes'


def verify_bundle(root):
    manifest = json.loads((root/'bundle-manifest.json').read_text('utf-8'))
    name = 'braid_client-'+VERSION+'-py3-none-any.whl'
    if manifest.get('version') != VERSION or manifest.get('wheel') != name:
        raise ValueError('The release version and wheel identity do not match.')
    wheel, requirements = root/name, root/'dependencies.txt'
    if wheel.is_symlink() or not wheel.is_file() or requirements.is_symlink():
        raise ValueError('Use the ordinary files from the complete release download.')
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    if manifest.get('sha256') != digest:
        raise ValueError('Release wheel integrity check failed. Re-extract the complete download.')
    with zipfile.ZipFile(wheel) as archive:
        names = [n for n in archive.namelist() if n.endswith('.dist-info/METADATA')]
        if len(names) != 1 or archive.getinfo(names[0]).file_size > 131072:
            raise ValueError('Release wheel metadata is invalid.')
        metadata = BytesParser().parsebytes(archive.read(names[0]))
        if metadata.get('Version') != VERSION or metadata.get('Name', '').replace('_', '-').lower() != 'braid-client':
            raise ValueError('Release wheel metadata has a different product/version.')
    spec = requirements.read_bytes()
    lines = [line.strip() for line in spec.decode('utf-8').splitlines() if line.strip() and not line.lstrip().startswith('#')]
    if not lines or any('--' in line or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*==[A-Za-z0-9][A-Za-z0-9._+!-]*(?:\s*;\s*[^\r\n]+)?', line) for line in lines):
        raise ValueError('The dependency list must contain only pinned package versions and optional platform markers.')
    return wheel, requirements, {'version':VERSION, 'wheel_sha256':digest, 'dependencies_sha256':hashlib.sha256(spec).hexdigest()}


def private_directory(path):
    if path.is_symlink(): raise ValueError('Runtime storage cannot be a linked directory.')
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != 'nt': path.chmod(0o700)


@contextmanager
def install_lock(path):
    if path.is_symlink(): raise ValueError('Runtime lock cannot be a linked file.')
    handle = path.open('a+b')
    if os.name != 'nt': os.fchmod(handle.fileno(), 0o600)
    handle.seek(0)
    if not handle.read(1): handle.write(b'0'); handle.flush()
    handle.seek(0)
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise ValueError('This Braid runtime is already being prepared. Wait for its first launch to finish.') from None
    try: yield
    finally: handle.close()


def runtime_location(identity):
    tag = VERSION+'-py'+'.'.join(map(str, sys.version_info[:2]))+'-'+platform.machine().lower()
    return cache_home()/(tag+'-'+identity['wheel_sha256'][:16]+'-'+identity['dependencies_sha256'][:8])


def prepare_runtime(wheel, requirements, identity, profile, *, offline=False, stop=False):
    runtime = runtime_location(identity)
    target, data = runtime.resolve(), profile.resolve()
    if target == data or target in data.parents or data in target.parents:
        raise ValueError('The application profile and disposable runtime cache must be separate.')
    python = runtime/('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    marker = runtime/'preview-runtime.json'
    if stop and (not python.is_file() or not marker.is_file()):
        raise ValueError('No prepared Braid runtime is available for the stop request. Nothing was installed.')
    if offline and (not python.is_file() or not marker.is_file()):
        raise ValueError('Offline first launch needs an already prepared runtime. No package index was contacted.')
    private_directory(runtime.parent)
    with install_lock(runtime.with_name(runtime.name+'.lock')):
        if runtime.is_symlink(): raise ValueError('Runtime storage cannot be linked.')
        if marker.is_file():
            if marker.is_symlink() or json.loads(marker.read_text()) != identity or not python.is_file():
                raise ValueError('Prepared runtime identity is invalid. Choose a fresh runtime cache.')
            return python
        if offline or stop: raise ValueError('No verified prepared runtime is available. Nothing was installed.')
        print('Preparing a private Braid runtime. Python packages are installed in the user cache, not your workspace.', flush=True)
        venv.EnvBuilder(with_pip=True, clear=runtime.exists(), system_site_packages=False).create(runtime)
        subprocess.run([str(python), '-I', '-m', 'pip', '--isolated', '--disable-pip-version-check', 'install', '--no-input', '--only-binary=:all:', '--timeout', '15', '--retries', '1', '-r', str(requirements)], check=True, timeout=300)
        subprocess.run([str(python), '-I', '-m', 'pip', '--isolated', '--disable-pip-version-check', 'install', '--no-index', '--no-deps', str(wheel)], check=True, timeout=90)
        subprocess.run([str(python), '-I', '-c', 'import braid_client,numpy,cryptography,jsonschema;from braid_client.native_entry import main;assert braid_client.__version__ == '+repr(VERSION)], check=True, timeout=30)
        marker.write_text(json.dumps(identity, sort_keys=True)+'\n')
        if os.name != 'nt': marker.chmod(0o600)
    return python


def main(argv=None):
    parser = argparse.ArgumentParser(description='Braid 2.6 Preview — Python-required Windows/Linux launcher.')
    parser.add_argument('--profile', type=Path, default=default_profile())
    parser.add_argument('--port', type=int, default=0)
    for name in ('no-browser', 'stop', 'check', 'offline'): parser.add_argument('--'+name, action='store_true')
    args = parser.parse_args(argv)
    try:
        if platform.python_implementation() != 'CPython' or sysconfig.get_config_var('Py_GIL_DISABLED') or not (3,10) <= sys.version_info[:2] < (3,14):
            raise ValueError('Use standard CPython 3.10 through 3.13 for this launcher.')
        if args.port != 0 and not 1024 <= args.port <= 65535: raise ValueError('Choose port 0 or a port from 1024 through 65535.')
        wheel, requirements, identity = verify_bundle(ROOT)
        if args.check: print(json.dumps({'verified':True, **identity})); return 0
        profile = args.profile.expanduser().absolute()
        python = prepare_runtime(wheel, requirements, identity, profile, offline=args.offline, stop=args.stop)
        command = [str(python), '-I', '-c', ENTRY, '--profile', str(profile), '--port', str(args.port)]
        if args.no_browser: command.append('--no-browser')
        if args.stop: command.append('--stop')
        options = {'creationflags':subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == 'nt' else {'start_new_session':True}
        child = subprocess.Popen(command, **options)
        try: return child.wait()
        except KeyboardInterrupt:
            try: subprocess.run([str(python), '-I', '-c', ENTRY, '--profile', str(profile), '--stop'], timeout=10, check=False)
            except (OSError, subprocess.TimeoutExpired): pass
            try: return child.wait(timeout=12)
            except subprocess.TimeoutExpired:
                child.terminate()
                try: return child.wait(timeout=5)
                except subprocess.TimeoutExpired: child.kill(); return child.wait()
    except (OSError, ValueError, zipfile.BadZipFile, subprocess.SubprocessError) as error:
        print('Braid could not start: '+str(error), file=sys.stderr)
        return 2


if __name__ == '__main__': raise SystemExit(main())
