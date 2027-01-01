"""Record redistributable dependency metadata/licenses without developer paths."""
from pathlib import Path
import importlib.metadata as metadata
import json
import platform
import shutil
import sys
import sysconfig

COMPONENTS=('certifi','numpy','cryptography','jsonschema','attrs','jsonschema-specifications',
    'referencing','rpds-py','cffi','pycparser','typing-extensions','opencv-python-headless',
    'bleak','pyobjc-core','pyobjc-framework-Cocoa','pyobjc-framework-CoreBluetooth',
    'pyobjc-framework-libdispatch','macholib','packaging','pyinstaller','pyinstaller-hooks-contrib','altgraph')


def write_manifest(destination, version):
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=True)
    rows=[]
    for name in COMPONENTS:
        try:dist=metadata.distribution(name)
        except metadata.PackageNotFoundError:continue
        folder=destination/'licenses'/name;folder.mkdir(parents=True,exist_ok=True)
        copied=[]
        for relative in dist.files or []:
            if relative.suffix.lower() not in ('.so','.dylib','.dll','.pyd','.py','.pyi','.pyc','.yml','.yaml') and any(word in relative.name.lower() for word in ('license','copyright','notice','copying')):
                source=dist.locate_file(relative)
                if source.is_file() and source.stat().st_size<3_000_000:
                    target=folder/relative.name
                    if target.exists() and target.read_bytes()!=source.read_bytes():target=folder/(str(len(copied))+'-'+relative.name)
                    shutil.copyfile(source,target);copied.append(str(target.relative_to(destination)))
        upstream={'pyobjc-core':'pyobjc-core-LICENSE.txt','pyobjc-framework-libdispatch':'pyobjc-libdispatch-LICENSE.txt'}.get(name)
        if upstream:
            source=Path(__file__).parent/'licenses'/upstream
            target=folder/'LICENSE.txt';shutil.copyfile(source,target);copied.append(str(target.relative_to(destination)))
        rows.append({'name':dist.metadata.get('Name',name),'version':dist.version,
                     'license':dist.metadata.get('License-Expression') or dist.metadata.get('License') or 'See upstream notices',
                     'license_files':copied})
    candidates=(Path(sysconfig.get_path('stdlib'))/'LICENSE.txt',
                Path(sys.base_prefix)/'LICENSE.txt', Path(sys.base_prefix)/'Lib/LICENSE.txt',
                Path(sys.base_prefix)/'lib'/('python'+str(sys.version_info.major)+'.'+str(sys.version_info.minor))/'LICENSE.txt')
    python_license=next((path for path in candidates if path.is_file()),None)
    if python_license is None:raise RuntimeError('Python runtime license is required for distribution.')
    python_target=destination/'licenses'/'Python';python_target.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(python_license,python_target/'LICENSE.txt')
    report={'schema':'intersignal.braid.runtime-components.v1','version':version,
        'self_contained_runtime':True,'self_contained_macos':sys.platform=='darwin',
        'python':platform.python_version(),'platform':platform.platform(),'machine':platform.machine(),
        'folio':'0.4.0','native_signing':'Inspect the delivered code signature and installer report; notarization is not implied.','components':rows}
    (destination/'runtime-components.json').write_text(json.dumps(report,indent=2)+'\n')
    (destination/'build-environment.txt').write_text('Python=='+platform.python_version()+'\n'+''.join(r['name']+'=='+r['version']+'\n' for r in rows))
    (destination/'build-platform.json').write_text(json.dumps({k:report[k] for k in ('version','python','platform','machine','folio')},indent=2)+'\n')
    return report
