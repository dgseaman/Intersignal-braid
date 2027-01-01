#!/usr/bin/env python3
"""Create the compact Braid 2.2 Windows Python-launcher ZIP.

Usage: python packaging/package_windows.py --stage <verified-package-directory>
       --wheel <final-wheel> --out <output-directory>

The inputs must be an already verified 2.2.0 release stage and its exact wheel.
This copies the launchers, pinned dependencies, and public instructions; it does
not build a Windows executable or qualify target-platform execution.
"""
from __future__ import annotations

import argparse
from email.parser import BytesParser
import hashlib
import json
from pathlib import Path
import re
import shutil
import tempfile
import zipfile


VERSION = '2.2.0'
PRODUCT = 'Braid-2.2-Windows-' + VERSION
PUBLIC_DOCS = ('README.md', 'PLATFORMS.md', 'SECURITY.md', 'MEMORY_CONTAINERS.md',
               'MEMORY_CAPSULES.md', 'MCP.md', 'BUILD.md', 'TEST_RESULTS.md')
REQUIRED = ('start_preview.py', 'dependencies.txt', 'Start Braid.cmd',
            'LICENSE', 'THIRD_PARTY_NOTICES.md', *PUBLIC_DOCS)
WINDOWS_GUIDE = '''Braid 2.2.0 — Windows Python launcher

1. Extract the entire ZIP into a normal folder, keeping its files together.
2. Install normal-GIL CPython 3.10–3.13 with venv/pip if it is not available.
3. Open Start Braid.cmd. First launch prepares a private runtime cache and may
   require internet access to install the packaged pinned dependencies.
4. Configure your separately running Ollama or OpenAI-compatible model server.

The 2.2 profile is separate. Existing stable and preview profiles are not
automatically migrated. Keep your earlier Braid installation and data intact.

Suggested hands-on check:
- Open a Channel and Memory; create a container and a capsule with a unique
  mission phrase, decisions, constraints, and next steps.
- Saving starts with inclusion off. Select a capsule, enable the Channel's
  local-chat context permission, and enable Include Channel context in chat.
- Start New chat and ask for the mission without repeating its unique phrase.
  Inspect the supplied-capsule receipt and compare it with your saved text.
- Turn Channel context off and verify that no capsule receipt is supplied.
- Export a container, inspect its import preview in another Channel, and
  confirm that the imported copies have new identities and inclusion off.
- Close and reopen the app to check that the local collection persists.

Qualification: this is a Windows Python launcher, not a native executable.
Windows execution of 2.2.0 has not been qualified by the packaging step.
Earlier 2.1 testing does not qualify this version. See TEST_RESULTS.md and
PLATFORMS.md for the release's measured evidence and remaining platform limits.

Container and capsule files contain readable exact text. Review them before
sharing; importing a file does not grant any permissions or enable inclusion.
'''


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for part in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(part)
    return digest.hexdigest()


def ordinary_file(path: Path) -> Path:
    if path.is_symlink() or not path.is_file():
        raise ValueError('An ordinary input file is required: ' + path.name)
    return path


def validate_inputs(stage: Path, wheel: Path):
    manifest = json.loads(ordinary_file(stage/'bundle-manifest.json').read_text('utf-8'))
    expected = 'braid_client-' + VERSION + '-py3-none-any.whl'
    if (manifest.get('status') != 'released' or manifest.get('version') != VERSION
            or manifest.get('wheel') != expected or wheel.name != expected):
        raise ValueError('The stage and wheel must identify the exact ' + VERSION + ' release.')
    ordinary_file(wheel)
    wheel_sha = sha256(wheel)
    if manifest.get('sha256') != wheel_sha:
        raise ValueError('The final wheel does not match the verified stage manifest.')
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        metadata_names = [name for name in names if name.endswith('.dist-info/METADATA')]
        if (len(names) != len(set(names)) or len(metadata_names) != 1
                or archive.getinfo(metadata_names[0]).file_size > 131072):
            raise ValueError('Invalid wheel metadata.')
        metadata = BytesParser().parsebytes(archive.read(metadata_names[0]))
        if (metadata.get('Version') != VERSION
                or metadata.get('Name', '').lower().replace('_', '-') != 'braid-client'):
            raise ValueError('The wheel metadata has a different product or version.')
    for name in REQUIRED:
        ordinary_file(stage/name)
    launcher = (stage/'start_preview.py').read_text('utf-8')
    if not re.search(r"^VERSION\s*=\s*['\"]" + re.escape(VERSION) + r"['\"]\s*$", launcher, re.MULTILINE):
        raise ValueError('The Python launcher does not match the final wheel version.')
    if 'start_preview.py' not in (stage/'Start Braid.cmd').read_text('utf-8'):
        raise ValueError('The Windows entry must use the packaged Python launcher.')
    requirements = (stage/'dependencies.txt').read_text('utf-8')
    lines = [line.strip() for line in requirements.splitlines()
             if line.strip() and not line.lstrip().startswith('#')]
    if not lines or any('--' in line or not re.fullmatch(
            r'[A-Za-z0-9][A-Za-z0-9._-]*==[A-Za-z0-9][A-Za-z0-9._+!-]*(?:\s*;\s*[^\r\n]+)?', line)
            for line in lines):
        raise ValueError('Only pinned requirements and optional platform markers may be packaged.')
    return manifest, wheel_sha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', type=Path, required=True,
                        help='The verified full package directory containing bundle-manifest.json.')
    parser.add_argument('--wheel', type=Path, required=True,
                        help='The exact final wheel matching that manifest.')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    if args.stage.is_symlink() or not args.stage.is_dir():
        raise ValueError('Use the ordinary verified package directory.')
    stage, wheel = args.stage.resolve(), args.wheel.absolute()
    source_manifest, wheel_sha = validate_inputs(stage, wheel)
    output = args.out.resolve()
    target = output/(PRODUCT+'.zip')
    sidecar = output/(PRODUCT+'-manifest.json')
    checksum = output/(PRODUCT+'.zip.sha256')
    if any(path.exists() or path.is_symlink() for path in (target, sidecar, checksum)):
        raise ValueError('Refusing to overwrite an existing Windows release artifact.')
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='braid-windows22-') as temporary:
        package = Path(temporary)/PRODUCT
        package.mkdir()
        for name in REQUIRED:
            shutil.copy2(stage/name, package/name)
        shutil.copy2(wheel, package/wheel.name)
        (package/'WINDOWS_TESTING.txt').write_text(WINDOWS_GUIDE, encoding='utf-8')
        manifest = {
            'name': 'Braid 2.2 — Windows Python launcher', 'version': VERSION,
            'status': 'released', 'wheel': wheel.name, 'sha256': wheel_sha,
            'platform': {'entry': 'Start Braid.cmd', 'python_required': 'CPython 3.10–3.13',
                         'native_binary': False, 'native_qualified': False,
                         'physical_execution_tested': False},
            'first_launch': 'Pinned dependencies installed in a private runtime cache; internet required if not prepared.',
            'default_profile': 'Separate Braid 2.2 profile; older stable and preview data are not automatically migrated.',
            'inference': 'Existing local model server and weights are configured separately.',
            'source_bundle_status': source_manifest.get('status'),
            'full_source': 'Included with the companion full release package.',
        }
        (package/'bundle-manifest.json').write_text(json.dumps(manifest, indent=2)+'\n', encoding='utf-8')
        sums = [sha256(path)+'  '+path.name for path in sorted(package.iterdir()) if path.is_file()]
        (package/'SHA256SUMS.txt').write_text('\n'.join(sums)+'\n', encoding='utf-8')
        with zipfile.ZipFile(target, 'x', zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in sorted(package.iterdir()):
                archive.write(path, PRODUCT+'/'+path.name)
    with zipfile.ZipFile(target) as archive:
        names = archive.namelist()
        if (archive.testzip() is not None or len(names) != len(set(names))
                or any('.app/' in name for name in names)):
            raise ValueError('Windows ZIP validation failed.')
    result = {
        'product': 'Braid 2.2 Windows Python launcher', 'version': VERSION, 'status': 'released',
        'zip': target.name, 'bytes': target.stat().st_size, 'sha256': sha256(target),
        'wheel_sha256': wheel_sha, 'platform': manifest['platform'],
        'release_qualified': False,
        'qualification_scope': 'Windows Python launcher packaged from verified release inputs; 2.2 Windows execution untested',
    }
    sidecar.write_text(json.dumps(result, indent=2)+'\n', encoding='utf-8')
    checksum.write_text(result['sha256']+'  '+target.name+'\n', encoding='utf-8')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
