"""Release only. Build a notarized ZIP from an already Developer ID signed app."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT/'packaging'))
from braid_client.release_identity import APP_NAME
from qualify26 import qualify


def run(*args):
    return subprocess.run(list(map(str,args)), check=True, capture_output=True, text=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app', required=True, type=Path)
    parser.add_argument('--profile', required=True, help='Existing notarytool keychain profile name')
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    app = args.app.resolve()
    target = args.output.resolve()
    if sys.platform != 'darwin' or app.name != APP_NAME+'.app' or not app.is_dir():
        raise SystemExit('Use the current Braid app on its macOS build host.')
    if target.exists() or target.suffix != '.zip' or app in target.parents:
        raise SystemExit('Choose a new ZIP outside the app.')
    run('codesign','--verify','--strict','--deep',app)
    details = run('codesign','-dvvv',app).stderr
    if 'Authority=Developer ID Application:' not in details or 'runtime' not in details or 'Timestamp=' not in details:
        raise SystemExit('A timestamped Developer ID Application signature with hardened runtime is required.')
    qualify()
    target.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        work = Path(folder)
        signed = work/app.name
        run('ditto',app,signed)
        subprocess.run([sys.executable, str(ROOT/'tests/native_preview20.py'), str(signed),
                        str(work/'evidence')], check=True, cwd=ROOT)
        run('ditto','-c','-k','--keepParent',signed,work/'submit.zip')
        info = json.loads(run('xcrun','notarytool','submit',work/'submit.zip','--keychain-profile',
                              args.profile,'--wait','--output-format','json').stdout)
        if info.get('status') != 'Accepted':
            raise SystemExit('Notarization failed: '+str(info.get('id')))
        run('xcrun','stapler','staple',signed)
        run('ditto','-c','-k','--keepParent',signed,work/'final.zip')
        run('ditto','-x','-k',work/'final.zip',work/'check')
        recovered = work/'check'/app.name
        run('xcrun','stapler','validate',recovered)
        run('codesign','--verify','--strict','--deep',recovered)
        run('spctl','--assess','--type','execute',recovered)
        run(recovered/'Contents/MacOS'/APP_NAME,'--check-runtime')
        target.hardlink_to(work/'final.zip')
        print(target, info['id'])


if __name__ == '__main__':
    main()
