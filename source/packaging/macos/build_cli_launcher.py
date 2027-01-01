"""Compile the Mac companion launcher; never signs, launches, or opens a profile."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import platform
import subprocess
import tempfile

SOURCE = Path(__file__).with_name('native_cli_launcher.c')


def compile_launcher(output, *, replace=False):
    if platform.system() != 'Darwin':
        raise ValueError('Compile the Mac native launcher on macOS.')
    output = Path(output).absolute()
    if output.name != 'braid-client' or output.parent.name != 'MacOS' or output.parent.parent.name != 'Contents':
        raise ValueError('Choose the app Contents/MacOS/braid-client output path.')
    if output.is_symlink() or (output.exists() and (not replace or not output.is_file())):
        raise ValueError('An existing launcher is replaced only with --replace; symlinks are refused.')
    if not output.parent.is_dir():
        raise ValueError('The application MacOS directory must already exist.')
    architecture = platform.machine()
    if architecture not in ('arm64', 'x86_64'):
        raise ValueError('The Mac launcher supports native arm64 or x86_64 builds.')
    compiler = subprocess.run(['/usr/bin/xcrun', '--find', 'clang'], check=True,
        capture_output=True, text=True).stdout.strip()
    sdk = subprocess.run(['/usr/bin/xcrun', '--sdk', 'macosx', '--show-sdk-path'], check=True,
        capture_output=True, text=True).stdout.strip()
    with tempfile.TemporaryDirectory(prefix='braid-cli-build-', dir=output.parent) as temporary:
        built = Path(temporary) / 'braid-client'
        command = [compiler, '-std=c11', '-Os', '-Wall', '-Wextra', '-Werror',
                   '-arch', architecture, '-isysroot', sdk, '-mmacosx-version-min=13.0',
                   '-Wl,-no_uuid', str(SOURCE), '-o', str(built)]
        subprocess.run(command, check=True)
        built.chmod(0o755)
        if replace:
            os.replace(built, output)
        else:
            os.link(built, output)
    return {'output': str(output), 'architecture': architecture, 'deployment_target': '13.0',
            'compiler': compiler, 'command': command, 'signed_by_helper': False,
            'note': 'Re-sign and requalify the complete app after compiling or replacing this launcher.'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--replace', action='store_true', help='Explicitly replace an existing ordinary launcher before re-signing the app.')
    args = parser.parse_args(argv)
    print(json.dumps(compile_launcher(args.output, replace=args.replace), indent=2))


if __name__ == '__main__':
    main()
