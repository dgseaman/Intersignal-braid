"""Package an exactly qualified macOS preview app as a DMG and component PKG.

No installer is executed and no profile is opened. Windows/Linux packages are
built on their target OS with package_target_native.py, not relabeled launchers.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from braid_client import __version__ as VERSION
from braid_client.release_identity import APP_NAME, BUNDLE_ID, MAC_BUILD, SHORT_VERSION


def sha256(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


def app_inventory(app):
    """Describe exact relocatable app contents without following symlinks."""
    app = Path(app)
    if app.is_symlink() or not app.is_dir():
        raise ValueError('Use an ordinary application directory.')
    app = app.resolve()
    rows = []
    for path in sorted(app.rglob('*')):
        mode = stat.S_IMODE(path.lstat().st_mode)
        row = {'path': path.relative_to(app).as_posix(), 'mode': mode}
        if path.is_symlink():
            target = os.readlink(path)
            if os.path.isabs(target):
                raise ValueError('Application symlinks must use relocatable relative targets.')
            try:
                path.resolve(strict=True).relative_to(app)
            except (OSError, ValueError, RuntimeError) as exc:
                raise ValueError('Application symlink is missing or escapes the bundle.') from exc
            row.update(type='symlink', target=target)
        elif path.is_file():
            row.update(type='file', sha256=sha256(path))
        elif path.is_dir():
            row.update(type='directory')
        else:
            raise ValueError('Application contains an unsupported special file.')
        rows.append(row)
    return rows


def app_fingerprint(app):
    """SHA-256 of path/type/mode/content/relative-link inventory; no timestamps."""
    raw = json.dumps(app_inventory(app), ensure_ascii=True, sort_keys=True,
                     separators=(',', ':'), allow_nan=False).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def run(command, **kwargs):
    return subprocess.run(command, check=True, **kwargs)


def validate_app(app, evidence):
    app = Path(app)
    if app.name != APP_NAME + '.app' or app.is_symlink() or not app.is_dir():
        raise ValueError('The installer requires the distinct current preview application.')
    info_path = app / 'Contents/Info.plist'
    with info_path.open('rb') as handle:
        info = plistlib.load(handle)
    if (info.get('CFBundleIdentifier') != BUNDLE_ID or
            info.get('CFBundleShortVersionString') != SHORT_VERSION or
            str(info.get('CFBundleVersion')) != str(MAC_BUILD) or
            info.get('CFBundleName') != APP_NAME):
        raise ValueError('Application identity does not match this source version.')
    executable = info.get('CFBundleExecutable')
    if not isinstance(executable, str) or Path(executable).name != executable:
        raise ValueError('The app has an invalid executable name.')
    for path in (app / 'Contents/MacOS' / executable, app / 'Contents/MacOS/braid-client'):
        if not path.is_file() or not os.access(path, os.X_OK):
            raise ValueError('The native GUI and companion CLI must both be executable.')
    if (evidence.get('passed') is not True or evidence.get('version') != VERSION or
            evidence.get('architecture') != platform.machine() or
            not str(evidence.get('platform', '')).startswith('Darwin') or
            type(evidence.get('count')) is not int or evidence['count'] < 1 or
            not isinstance(evidence.get('checks'), list) or
            evidence['count'] != len(evidence['checks'])):
        raise ValueError('A passing current native report for this target Mac is required.')
    fingerprint = app_fingerprint(app)
    if evidence.get('app_fingerprint') != fingerprint:
        raise ValueError('The app differs from the exact application qualified by the native report.')
    run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(app)])
    return fingerprint


def _assert_payload_paths(text):
    root = Path('Applications') / (APP_NAME + '.app')
    # pkgbuild can synthesize AppleDouble folder metadata after its input
    # filters. These two names are metadata for the only allowed ancestors,
    # not a general exception for files outside the application.
    metadata_names = {Path('._Applications'), Path('Applications') / ('._' + APP_NAME + '.app')}
    metadata = []
    found_app = False
    for line in text.splitlines():
        value = line.strip()
        while value.startswith('./'):
            value = value[2:]
        if value in ('', '.', 'Applications'):
            continue
        path = Path(value)
        if path in metadata_names:
            metadata.append(path.as_posix())
            continue
        if path.is_absolute() or '..' in path.parts or not (path == root or root in path.parents):
            raise ValueError('Installer payload contains a path outside the preview application: ' + value)
        found_app = True
    if not found_app:
        raise ValueError('Installer payload does not contain the preview application.')
    return sorted(set(metadata))


def _check_pkg_metadata(expanded, paths):
    for relative in paths:
        sidecar = expanded / 'Payload' / relative
        # Apple's expander can consume AppleDouble entries into filesystem
        # metadata. Any entry it leaves as a file must carry AppleDouble magic.
        if sidecar.is_symlink():
            raise ValueError('Installer folder metadata must not be a symlink: ' + relative)
        if sidecar.exists():
            if not sidecar.is_file():
                raise ValueError('Invalid installer folder metadata: ' + relative)
            with sidecar.open('rb') as handle:
                if handle.read(4) != b'\x00\x05\x16\x07':
                    raise ValueError('Installer folder sidecar is not AppleDouble metadata: ' + relative)


def _stage_app(app, destination, fingerprint):
    run(['/usr/bin/ditto', str(app), str(destination)])
    if app_fingerprint(destination) != fingerprint:
        raise ValueError('A staged application copy did not preserve exact files and links.')
    run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(destination)])


def _extract_dmg_app(verifier, image, extracted, app, work):
    """Read validated link targets as bytes, without weakening 7-Zip policy."""
    links = [row for row in app_inventory(app) if row['type'] == 'symlink']
    prefix = APP_NAME + '/' + app.name + '/'
    excluded = [APP_NAME + '/Applications'] + [prefix + row['path'] for row in links]
    if any('\n' in value or '\r' in value for value in excluded):
        raise ValueError('Disk image link paths cannot contain line separators.')
    exclusions = work / 'dmg-link-exclusions.txt'
    exclusions.write_text('\n'.join(excluded) + '\n', encoding='utf-8')
    run([str(verifier), 'x', str(image), '-o' + str(extracted), '-y', '-spd',
         '-scsUTF-8', '-x@' + str(exclusions)], capture_output=True, text=True)
    recovered = extracted / APP_NAME / app.name
    if recovered.is_symlink() or not recovered.is_dir():
        raise ValueError('The extracted disk image has no ordinary preview application directory.')
    recovered.resolve().relative_to(extracted.resolve())
    if any(path.is_symlink() for path in recovered.rglob('*')):
        raise ValueError('An unexpected image symlink was extracted before link verification.')
    verified = []
    for row in links:
        archive_path = prefix + row['path']
        response = run([str(verifier), 'x', '-so', str(image), archive_path, '-spd'], capture_output=True)
        try:
            expected = row['target'].encode('utf-8')
        except UnicodeError as exc:
            raise ValueError('An application link target is not valid UTF-8.') from exc
        if response.stdout != expected:
            raise ValueError('A disk image symlink target differs from the qualified app: ' + row['path'])
        destination = recovered / row['path']
        if destination.exists() or destination.is_symlink() or not destination.parent.is_dir():
            raise ValueError('A disk image link path was unexpectedly materialized or has no parent: ' + row['path'])
        destination.parent.resolve().relative_to(recovered.resolve())
        verified.append((destination, row['target']))
    # Every target was read from this tested image and exactly matched a source
    # link already validated as relative and contained. No -snld override or
    # arbitrary external links are accepted. Full inventory verification follows.
    for destination, target in verified:
        destination.symlink_to(target)
    return recovered, len(verified)


def _build_dmg(app, work, name, fingerprint, signing, verifier=None):
    stage = work / 'dmg'
    stage.mkdir()
    _stage_app(app, stage / app.name, fingerprint)
    (stage / 'Applications').symlink_to('/Applications')
    (stage / 'INSTALLING.txt').write_text(
        APP_NAME + ' ' + VERSION + '\n\n'
        'Drag the application to Applications, then open it from there.\n'
        'This preview has its own app name and default profile; stable apps and data stay separate.\n'
        'Model servers and weights are configured separately; no account or cloud service is required.\n'
        'This development build is ad-hoc signed unless the delivery states Developer ID signing/notarization.\n'
        'macOS may require explicit approval to open an unnotarized downloaded app.\n', encoding='utf-8')
    for source in ('LICENSE', 'THIRD_PARTY_NOTICES.md'):
        shutil.copyfile(ROOT / source, stage / source)
    target = work / name
    if verifier:
        # makehybrid and convert operate in userspace when the host cannot
        # attach DiskImages devices. Convert the hybrid to a complete UDIF
        # container before testing it; raw APM hybrids can advertise a tail
        # beyond their written extent and must not be published as clean DMGs.
        hybrid = work / 'hybrid-input.dmg'
        run(['/usr/bin/hdiutil', 'makehybrid', '-hfs', '-hfs-volume-name', APP_NAME,
             '-o', str(hybrid), str(stage)])
        run(['/usr/bin/hdiutil', 'convert', str(hybrid), '-format', 'UDZO', '-o', str(target)])
    else:
        run(['/usr/bin/hdiutil', 'create', '-quiet', '-volname', APP_NAME,
             '-fs', 'HFS+', '-format', 'UDZO', '-srcfolder', str(stage), str(target)])
    if signing:
        run(['/usr/bin/codesign', '--timestamp', '--sign', signing, str(target)])
        run(['/usr/bin/codesign', '--verify', str(target)])
    run(['/usr/bin/hdiutil', 'verify', str(target)], capture_output=True, text=True)
    if verifier:
        run([str(verifier), 't', str(target)], capture_output=True, text=True)
        extracted = work / 'extracted-dmg'
        extracted.mkdir()
        recovered_app, verified_links = _extract_dmg_app(verifier, target, extracted, app, work)
        if app_fingerprint(recovered_app) != fingerprint:
            raise ValueError('The userspace-extracted disk image changed the qualified app.')
        run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(recovered_app)])
        return target, {'method': 'userspace_hfs_extraction', 'mounted_app_matches': None,
                        'extracted_app_matches': True, 'verifier_sha256': sha256(verifier),
                        'symlink_targets_verified': verified_links}
    mount = work / 'mounted'
    mount.mkdir()
    attached = False
    try:
        run(['/usr/bin/hdiutil', 'attach', '-quiet', '-readonly', '-nobrowse',
             '-mountpoint', str(mount), str(target)])
        attached = True
        if app_fingerprint(mount / app.name) != fingerprint:
            raise ValueError('The mounted disk image changed the qualified app.')
        run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(mount / app.name)])
    finally:
        if attached:
            run(['/usr/bin/hdiutil', 'detach', '-quiet', str(mount)])
    return target, {'method': 'mounted_image', 'mounted_app_matches': True,
                    'extracted_app_matches': None, 'verifier_sha256': None,
                    'symlink_targets_verified': None}


def _build_pkg(app, work, name, fingerprint, signing):
    stage = work / 'pkg-root'
    (stage / 'Applications').mkdir(parents=True)
    _stage_app(app, stage / 'Applications' / app.name, fingerprint)
    components = work / 'components.plist'
    run(['/usr/bin/pkgbuild', '--analyze', '--root', str(stage), str(components)])
    with components.open('rb') as handle:
        rows = plistlib.load(handle)
    if not isinstance(rows, list) or len(rows) != 1 or rows[0].get('RootRelativeBundlePath') != 'Applications/' + app.name:
        raise ValueError('Package analysis did not identify only the preview application.')
    rows[0].update(BundleIsRelocatable=False, BundleHasStrictIdentifier=True,
                   BundleOverwriteAction='upgrade')
    with components.open('wb') as handle:
        plistlib.dump(rows, handle)
    target = work / name
    command = ['/usr/bin/pkgbuild', '--root', str(stage), '--component-plist', str(components),
               '--identifier', BUNDLE_ID + '.installer', '--version', str(MAC_BUILD),
               '--install-location', '/', '--ownership', 'recommended', '--filter', r'(^|/)\._']
    if signing:
        command += ['--sign', signing]
    run(command + [str(target)], env=dict(os.environ, COPYFILE_DISABLE='1'))
    payload = run(['/usr/sbin/pkgutil', '--payload-files', str(target)], capture_output=True, text=True)
    metadata = _assert_payload_paths(payload.stdout)
    expanded = work / 'expanded-pkg'
    run(['/usr/sbin/pkgutil', '--expand-full', str(target), str(expanded)])
    _check_pkg_metadata(expanded, metadata)
    recovered_app = expanded / 'Payload/Applications' / app.name
    if app_fingerprint(recovered_app) != fingerprint:
        raise ValueError('The extracted installer payload changed the qualified app.')
    run(['/usr/bin/codesign', '--verify', '--deep', '--strict', str(recovered_app)])
    if signing:
        run(['/usr/sbin/pkgutil', '--check-signature', str(target)], capture_output=True, text=True)
    return target, metadata


def build_installers(app, output, native_evidence, *, installer_sign_identity=None,
                     dmg_sign_identity=None, formats='both', dmg_verifier=None):
    if formats not in ('both', 'pkg', 'dmg'):
        raise ValueError('Choose installer formats: both, pkg, or dmg.')
    if platform.system() != 'Darwin':
        raise ValueError('Build macOS DMG/PKG installers on macOS; target installers cannot be cross-built.')
    app, output, native_evidence = Path(app), Path(output), Path(native_evidence)
    if native_evidence.is_symlink() or not native_evidence.is_file():
        raise ValueError('Use an ordinary current native evidence file.')
    evidence = json.loads(native_evidence.read_text('utf-8'))
    fingerprint = validate_app(app, evidence)
    if output.is_symlink() or (output.exists() and not output.is_dir()):
        raise ValueError('Use an ordinary installer output directory.')
    output = output.resolve()
    app = app.resolve()
    if app == output or app in output.parents or output in app.parents:
        raise ValueError('Keep installer output separate from the native application.')
    output.mkdir(parents=True, exist_ok=True)
    selected = ('dmg', 'pkg') if formats == 'both' else (formats,)
    verifier = None
    if 'dmg' in selected and dmg_verifier is not None:
        verifier = Path(dmg_verifier)
        if verifier.is_symlink() or not verifier.is_file() or not os.access(verifier, os.X_OK):
            raise ValueError('Use an ordinary executable 7-Zip verifier for userspace DMG verification.')
        verifier = verifier.resolve()
    stem = 'Braid-' + VERSION + '-macOS-' + platform.machine()
    targets = {kind: output / (stem + '.' + kind) for kind in selected}
    metadata_stem = stem if formats == 'both' else stem + '-' + formats
    sidecar = output / (metadata_stem + '-installers.json')
    sums = output / (metadata_stem + '-SHA256SUMS.txt')
    if any(path.exists() or path.is_symlink() for path in (*targets.values(), sidecar, sums)):
        raise ValueError('Refusing to overwrite existing installer artifacts.')
    signing = installer_sign_identity or None
    dmg_signing = dmg_sign_identity or None
    with tempfile.TemporaryDirectory(prefix='braid-native-installers-', dir=output.parent) as temporary:
        work = Path(temporary)
        built = {}
        dmg_verification = None
        pkg_metadata = None
        if 'dmg' in selected:
            built['dmg'], dmg_verification = _build_dmg(app, work, targets['dmg'].name,
                fingerprint, dmg_signing, verifier)
        if 'pkg' in selected:
            built['pkg'], pkg_metadata = _build_pkg(app, work, targets['pkg'].name, fingerprint, signing)
        # Only selected, fully verified artifacts are published. No DiskImages
        # command is needed for the independent PKG path.
        installed = []
        try:
            for kind, source in built.items():
                os.link(source, targets[kind]); installed.append(targets[kind])
            report = {'schema': 'intersignal.braid.native-installers.v1', 'version': VERSION,
                      'app_name': APP_NAME, 'bundle_id': BUNDLE_ID,
                      'app_fingerprint': fingerprint, 'architecture': platform.machine(),
                      'native_smoke_checks': evidence.get('count'), 'native_report_sha256': sha256(native_evidence),
                      'selected_formats': list(selected),
                      'dmg_verification_method': dmg_verification['method'] if dmg_verification else None,
                      'dmg_mounted_app_matches': dmg_verification['mounted_app_matches'] if dmg_verification else None,
                      'dmg_extracted_app_matches': dmg_verification['extracted_app_matches'] if dmg_verification else None,
                      'dmg_verifier_sha256': dmg_verification['verifier_sha256'] if dmg_verification else None,
                      'dmg_symlink_targets_verified': dmg_verification['symlink_targets_verified'] if dmg_verification else None,
                      'pkg_payload_paths_checked': True if 'pkg' in selected else None,
                      'pkg_extracted_app_matches': True if 'pkg' in selected else None,
                      'pkg_appledouble_ancestor_metadata': pkg_metadata,
                      'package_install_executed': False,
                      'dmg_signed': bool(dmg_signing) if 'dmg' in selected else None,
                      'pkg_signed': bool(signing) if 'pkg' in selected else None, 'notarized': False,
                      'profile_modified_by_packager': False,
                      'artifacts': [{'file': path.name, 'bytes': path.stat().st_size, 'sha256': sha256(path)}
                                    for path in targets.values()]}
            with sidecar.open('x', encoding='utf-8') as handle:
                installed.append(sidecar)
                json.dump(report, handle, indent=2); handle.write('\n')
            with sums.open('x', encoding='utf-8') as handle:
                installed.append(sums)
                handle.write(''.join(sha256(path) + '  ' + path.name + '\n' for path in (*targets.values(), sidecar)))
        except BaseException:
            for path in installed:
                path.unlink(missing_ok=True)
            raise
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--native-evidence', required=True, type=Path)
    parser.add_argument('--formats', choices=('both','pkg','dmg'), default='both', help='Build either installer independently, or both atomically.')
    parser.add_argument('--dmg-verifier', type=Path, help='Optional local 7-Zip executable: build/verify DMG in userspace without mounting.')
    parser.add_argument('--installer-sign-identity', default=os.environ.get('BRAID_INSTALLER_SIGN_IDENTITY'))
    parser.add_argument('--dmg-sign-identity', default=os.environ.get('BRAID_DMG_SIGN_IDENTITY'))
    args = parser.parse_args(argv)
    report = build_installers(args.app, args.output, args.native_evidence,
        installer_sign_identity=args.installer_sign_identity, dmg_sign_identity=args.dmg_sign_identity,
        formats=args.formats, dmg_verifier=args.dmg_verifier)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
