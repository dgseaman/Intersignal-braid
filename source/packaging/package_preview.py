"""Package a tested native release and sanitized public developer inputs."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from braid_client import __version__ as VERSION
APP_NAME='Braid 2.6 Preview.app'
SOURCE_ROOTS={'braid_client','folio','tests','folio_tests','release','packaging','scripts','operator','uat'}
SUFFIXES={'.py','.c','.js','.cjs','.html','.css','.json','.toml','.cfg','.sh','.cmd','.command','.ps1','.plist','.txt','.md','.example','.service'}
PUBLIC_DOCS={'docs/2.2/MEMORY_CONTAINERS.md','README_2_2.md'}
TOP_FILES={'pyproject.toml','setup.py','setup.cfg','LICENSE','THIRD_PARTY_NOTICES.md','MANIFEST.in','start_folio.py','runtime_launch.sh','run_split_tests.sh','BRAID_HETERO_LOCAL_RUN.sh'}


def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as handle:
        for block in iter(lambda:handle.read(1024*1024),b''):h.update(block)
    return h.hexdigest()


def public_sources(root=ROOT):
    """Allow source/test/build inputs; exclude profiles and all private 2.0 docs."""
    for path in sorted(root.rglob('*')):
        relative=path.relative_to(root)
        if any(part.startswith('.') or part in ('__pycache__','build','dist','evidence') for part in relative.parts):continue
        if not path.is_file() or path.is_symlink():continue
        if relative.name.startswith(('DRAFT_','DEMO_SPENDING')):continue
        if relative.parts[0] not in SOURCE_ROOTS and relative.as_posix() not in TOP_FILES|PUBLIC_DOCS:continue
        if path.suffix not in SUFFIXES and relative.name!='LICENSE':continue
        yield path,relative


def source_archive(target,root=ROOT):
    with zipfile.ZipFile(target,'x',zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
        for path,relative in public_sources(root):
            data=path.read_bytes()
            if relative.name=='MANIFEST.in':
                lines=data.decode().splitlines()
                data=('\n'.join(line for line in lines if not any(term in line for term in ('DEMO_SPENDING','docs *.md','TEST_RESULTS.md')))+'\n').encode()
            archive.writestr('Braid-2.6-source/'+relative.as_posix(),data)
        for path in (root/'packaging/public').glob('*.md'):
            archive.writestr('Braid-2.6-source/'+path.name,path.read_bytes())
        archive.writestr('Braid-2.6-source/.gitignore',(root/'.gitignore').read_bytes())


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--app',type=Path,required=True)
    parser.add_argument('--stage',type=Path,required=True)
    parser.add_argument('--out',type=Path,required=True)
    parser.add_argument('--wheel',type=Path,required=True)
    parser.add_argument('--native-evidence',type=Path,required=True)
    args=parser.parse_args()
    if sys.platform!='darwin':raise SystemExit('Stage the Mac native package on macOS to preserve links/signatures.')
    app,stage,out,wheel=(p.resolve() for p in (args.app,args.stage,args.out,args.wheel))
    if stage.exists() or stage==ROOT or ROOT in stage.parents:raise SystemExit('Use a new stage outside source.')
    native=json.loads(args.native_evidence.read_text())
    if native.get('passed') is not True or native.get('version')!=VERSION:raise SystemExit('A passing current native smoke result is required.')
    subprocess.run(['codesign','--verify','--deep','--strict',str(app)],check=True)
    package=stage/('Braid-2.6-'+VERSION);package.mkdir(parents=True)
    subprocess.run(['/usr/bin/ditto',str(app),str(package/APP_NAME)],check=True)
    for path in (ROOT/'packaging/public').glob('*.md'):shutil.copy2(path,package/path.name)
    for name in ('LICENSE','THIRD_PARTY_NOTICES.md'):shutil.copy2(ROOT/name,package/name)
    shutil.copy2(wheel,package/wheel.name)
    shutil.copy2(ROOT/'release/start_preview.py',package/'start_preview.py')
    shutil.copy2(ROOT/'release/dependencies.txt',package/'dependencies.txt')
    (package/'Start Braid.sh').write_text('#!/bin/sh\nset -eu\nHERE=$(CDPATH= cd -P "$(dirname "$0")" && pwd)\nPYTHON=${PYTHON:-python3}\nexec "$PYTHON" "$HERE/start_preview.py" "$@"\n')
    (package/'Start Braid.sh').chmod(0o755)
    (package/'Start Braid.cmd').write_text('@echo off\r\ncd /d "%~dp0"\r\nwhere py >nul 2>nul\r\nif %errorlevel% equ 0 (py -3 "%~dp0start_preview.py" %*) else (python "%~dp0start_preview.py" %*)\r\n')
    source=package/'source'/'Braid-2.6-source.zip';source.parent.mkdir()
    source_archive(source)
    evidence=package/'verification';evidence.mkdir()
    (evidence/'native-smoke.json').write_text(json.dumps(native,indent=2)+'\n')
    components=package/APP_NAME/'Contents/Resources/BraidRelease/runtime-components.json'
    shutil.copy2(components,package/'runtime-components.json')
    manifest={'version':VERSION,'name':'Braid 2.6 Preview','status':'preview','wheel':wheel.name,'sha256':sha(package/wheel.name),
        'macos':{'entry':APP_NAME,'architecture':'arm64','python_required':False,'tested_os':'macOS 15.5','signing':'ad-hoc; not notarized','native_qualified':True},
        'Windows':{'entry':'Start Braid.cmd','python_required':'CPython 3.10–3.13','native_binary':False,'native_qualified':False,'physical_execution_tested':False},
        'Linux':{'entry':'Start Braid.sh','python_required':'CPython 3.10–3.13','native_binary':False,'native_qualified':False,'physical_execution_tested':False},
        'source':{'path':'source/'+source.name,'sha256':sha(source)},'runtime_components':'runtime-components.json',
        'native_tests':{'passed':True,'count':native.get('count'),'report':'verification/native-smoke.json'},
        'model_server':'Separately configured Ollama or local/LAN OpenAI-compatible server; weights not bundled',
        'named_mcp_clients_qualified':[],'default_profile':'Separate Braid 2.6 profile; stable and prerelease profiles are not automatically migrated'}
    (package/'bundle-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    lines=[sha(p)+'  '+p.relative_to(package).as_posix() for p in sorted(package.rglob('*')) if p.is_file()]
    (package/'SHA256SUMS.txt').write_text('\n'.join(lines)+'\n')
    out.mkdir(parents=True,exist_ok=True)
    target=out/('Braid-2.6-'+VERSION+'.zip')
    if target.exists():raise SystemExit('Refusing to overwrite a previous public package.')
    subprocess.run(['/usr/bin/ditto','-c','-k','--sequesterRsrc','--keepParent',str(package),str(target)],check=True)
    result={'product':'Braid 2.6 Preview','version':VERSION,'status':'preview','zip':target.name,'bytes':target.stat().st_size,'sha256':sha(target),
        'platforms':{key:manifest[key] for key in ('macos','Windows','Linux')},'native_tests':manifest['native_tests'],
        'source':manifest['source'],'runtime_components':manifest['runtime_components'],'release_qualified':True,'qualification_scope':'Exact Mac arm64 frozen smoke; Windows and Linux target execution untested'}
    (out/('Braid-2.6-'+VERSION+'-manifest.json')).write_text(json.dumps(result,indent=2)+'\n')
    (out/(target.name+'.sha256')).write_text(result['sha256']+'  '+target.name+'\n')
    print(json.dumps(result,indent=2))


if __name__=='__main__':main()
