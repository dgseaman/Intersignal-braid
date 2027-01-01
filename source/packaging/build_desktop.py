"""Build a self-contained Braid application on its target OS; never deploys."""
from pathlib import Path
import argparse
import json
import os
import platform
import plistlib
import shutil
import subprocess
import sys
import sysconfig
from compact_macos import compact_app

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from braid_client import __version__ as VERSION
from braid_client.release_identity import APP_NAME, BUNDLE_ID, MAC_BUILD, SHORT_VERSION


def main():
    parser=argparse.ArgumentParser(description='Build self-contained '+APP_NAME+' '+VERSION+' on its target OS')
    parser.add_argument('--output',type=Path,default=ROOT/'dist/desktop')
    parser.add_argument('--work',type=Path,default=ROOT/'build/desktop')
    args=parser.parse_args()
    output=args.output.resolve();work=args.work.resolve()
    if platform.system() not in ('Darwin','Windows','Linux'):
        raise SystemExit('Native desktop builds support macOS, Windows, and Linux target hosts.')
    expected_app=output/(APP_NAME+'.app' if platform.system()=='Darwin' else APP_NAME)
    if expected_app.exists() or expected_app.is_symlink():
        raise SystemExit('Use a new native output directory; an existing app will not be replaced.')
    work.mkdir(parents=True,exist_ok=True)
    # Collection helpers must resolve this checkout too, even if an older wheel
    # happens to be installed in the developer's build environment.
    extra=os.environ.get('BRAID_BUILD_SITE_PACKAGES','')
    env=dict(os.environ,PYINSTALLER_CONFIG_DIR=str(work/'cache'),PYTHONPATH=str(ROOT)+(os.pathsep+extra if extra else ''),PYTHONNOUSERSITE='1')
    common=[sys.executable,'-m','PyInstaller','--noconfirm','--clean',
        '--collect-data','braid_client','--collect-all','folio','--collect-all','cv2',
        '--collect-all','bleak','--collect-all','certifi',
        '--runtime-hook',str(ROOT/'packaging/runtime_tls.py'),'--paths',str(ROOT)]
    # This runtime's hardened SSLContext needs its adjacent nonsecret policy
    # resource, just as it does in the interpreter. Preserve that verification
    # policy in both frozen processes rather than weakening TLS to start them.
    ssl_policy=Path(sysconfig.get_path('stdlib'))/'codex-rejected-cas.pem'
    if ssl_policy.is_file():
        common+=['--add-data',str(ssl_policy)+os.pathsep+'.']
    identity=os.environ.get('BRAID_CODESIGN_IDENTITY','-')
    if platform.system()=='Darwin' and identity!='-':
        if not identity.startswith('Developer ID Application:'):
            raise SystemExit('Use the full Developer ID Application identity.')
        common+=['--codesign-identity',identity]
    desktop=common+['--name',APP_NAME,'--hidden-import','release.start_braid',
        '--distpath',str(output),'--workpath',str(work/'gui'),
        '--specpath',str(work/'gui-spec')]
    if platform.system()=='Darwin':
        desktop+=['--windowed','--osx-bundle-identifier',BUNDLE_ID]
    elif platform.system()=='Windows':
        desktop+=['--windowed']
    desktop+=[str(ROOT/'packaging/desktop_entry.py')]
    subprocess.run(desktop,env=env,check=True)
    cli=common+['--onedir','--console','--name','braid-client','--distpath',str(work/'cli-dist'),
        '--workpath',str(work/'cli'),'--specpath',str(work/'cli-spec'),
        str(ROOT/'packaging/macos/braid_cli_entry.py')]
    subprocess.run(cli,env=env,check=True)
    binary='braid-client.exe' if platform.system()=='Windows' else 'braid-client'
    app=output/(APP_NAME+'.app') if platform.system()=='Darwin' else output/APP_NAME
    executables=app/'Contents/MacOS' if platform.system()=='Darwin' else app
    cli_folder=work/'cli-dist'/'braid-client'
    if platform.system()=='Darwin':
        installed_cli=app/'Contents/Resources/BraidCLI'
        if installed_cli.exists():shutil.rmtree(installed_cli)
        shutil.copytree(cli_folder,installed_cli,symlinks=True)
        wrapper=executables/'braid-client'
        # A Mach-O launcher carries its code signature in the executable data.
        # A signed shell wrapper can depend on xattrs lost by disk-image readers.
        subprocess.run([sys.executable,str(ROOT/'packaging/macos/build_cli_launcher.py'),
                        '--output',str(wrapper)],check=True)
    else:
        # Independent dependency collections must not overwrite one another.
        shutil.copytree(cli_folder,app/'BraidCLI',symlinks=True)
        if platform.system()=='Windows':
            (app/'braid-client.cmd').write_text('@echo off\r\n"%~dp0BraidCLI\\braid-client.exe" %*\r\n')
        else:
            wrapper=app/'braid-client'
            wrapper.write_text('#!/bin/sh\nHERE=$(CDPATH= cd -P "$(dirname "$0")" && pwd)\nexec "$HERE/BraidCLI/braid-client" "$@"\n')
            wrapper.chmod(0o755)
    if platform.system()=='Darwin':
        path=app/'Contents/Info.plist'
        with path.open('rb') as handle:info=plistlib.load(handle)
        info.update(CFBundleShortVersionString=SHORT_VERSION,CFBundleVersion=MAC_BUILD,CFBundleGetInfoString=APP_NAME+' '+VERSION,
            CFBundleDisplayName=APP_NAME,CFBundleName=APP_NAME,LSMinimumSystemVersion='13.0',
            NSCameraUsageDescription='Braid uses the camera only when you explicitly choose optical transport.',
            NSLocalNetworkUsageDescription='Braid exchanges signed state on the local network when you explicitly enable it.',
            NSBluetoothAlwaysUsageDescription='Braid scans for Bluetooth discovery hints only when you explicitly choose sensing.')
        with path.open('wb') as handle:plistlib.dump(info,handle)
    evidence=app/'Contents/Resources/BraidRelease' if platform.system()=='Darwin' else app/'BraidRelease'
    evidence.mkdir(parents=True,exist_ok=True)
    from runtime_manifest import write_manifest
    write_manifest(evidence, VERSION)
    for name in ('LICENSE','THIRD_PARTY_NOTICES.md'):
        shutil.copy2(ROOT/name,evidence/name)
    for path in (ROOT/'packaging/public').glob('*.md'):
        shutil.copy2(path,evidence/path.name)
    if platform.system()=='Darwin':
        compact_app(app)
        if identity=='-':
            subprocess.run(['codesign','--force','--deep','--sign',identity,str(app)],check=True)
        else:
            # Sign the embedded code inside out, then seal the outer bundle.
            sign=['codesign','--force','--options','runtime','--timestamp','--sign',identity]
            for item in sorted(app.rglob('*'),key=lambda p:len(p.parts),reverse=True):
                if item.is_symlink():
                    continue
                if item.is_file():
                    with item.open('rb') as source:
                        if source.read(4) not in (bytes.fromhex('cffaedfe'), bytes.fromhex('cafebabe'),
                                                  bytes.fromhex('cafebabf'), bytes.fromhex('feedfacf')):
                            continue
                elif item.suffix not in ('.framework','.app','.xpc'):
                    continue
                subprocess.run(sign+[str(item)],check=True)
            subprocess.run(sign+[str(app)],check=True)
        subprocess.run(['codesign','--verify','--deep','--strict',str(app)],check=True)
    print(app)


if __name__=='__main__':main()
