"""Native/installed release entry with a separate, explicitly owned profile."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import platform
import signal
import sys
import urllib.request
import webbrowser
import traceback

from . import __version__
from .release_identity import APP_NAME, PROFILE_SLUG
from .preview20 import create_preview_server, PreviewProfileInUse
from .private_files import atomic_private_write


def default_preview_profile():
    home=Path.home()
    if sys.platform=='darwin':
        return home/'Library'/'Application Support'/'Intersignal'/APP_NAME
    if sys.platform=='win32':
        return Path(os.environ.get('LOCALAPPDATA',str(home/'AppData'/'Local')))/'Intersignal'/APP_NAME
    return Path(os.environ.get('XDG_DATA_HOME',str(home/'.local'/'share')))/'intersignal'/PROFILE_SLUG


def running_session(profile):
    info=json.loads((profile/'session.json').read_text())
    port=info.get('port')
    if type(port) is not int or not 1024<=port<=65535:
        raise ValueError('Invalid preview session port.')
    base='http://127.0.0.1:'+str(port)
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(base+'/api/messenger/state',timeout=2) as response:state=json.load(response)
    if Path(state.get('inbox_path','')).resolve()!=(profile/'inbox').resolve():
        raise ValueError('The local session belongs to another profile.')
    if state.get('version')!=__version__:
        raise ValueError('Close the older Braid session before opening this version. Its data was not changed.')
    return base,state,opener


def stop_preview(profile):
    base,state,opener=running_session(profile)
    request=urllib.request.Request(base+'/api/messenger/shutdown',data=b'{}',
        headers={'Content-Type':'application/json','X-Braid-CSRF':state['csrf']},method='POST')
    with opener.open(request,timeout=3) as response:
        return json.load(response).get('shutting_down') is True


def main(argv=None):
    parser=argparse.ArgumentParser(description='Braid 2.6 Preview — local AI and human-reviewed agent proposals.')
    parser.add_argument('--profile',type=Path,default=default_preview_profile())
    parser.add_argument('--port',type=int,default=0)
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--stop',action='store_true')
    parser.add_argument('--version',action='store_true')
    parser.add_argument('--check-runtime',action='store_true',help='Check Python and TLS trust without opening a profile.')
    args=parser.parse_args(argv)
    if args.check_runtime:
        import ssl
        context=ssl.create_default_context()
        certificate=ssl.get_default_verify_paths().cafile
        bundled=bool(certificate and getattr(sys,'frozen',False) and Path(certificate).resolve()==(Path(sys._MEIPASS)/'certifi/cacert.pem').resolve())
        print(json.dumps({'version':__version__,'python':platform.python_version(),
            'tls_verification':context.verify_mode==ssl.CERT_REQUIRED and context.check_hostname,
            'trusted_roots':context.cert_store_stats()['x509_ca'],'bundled_ca':bundled}))
        return 0
    if args.version:
        print('Braid 2.6 Preview '+__version__)
        return 0
    profile=args.profile.expanduser().absolute()
    if args.stop:
        try:return 0 if stop_preview(profile) else 1
        except (OSError,ValueError,KeyError):
            if sys.stderr:print('No responsive Braid session was found for this profile.',file=sys.stderr)
            return 1
    try:
        server=create_preview_server(profile,args.port)
    except PreviewProfileInUse as error:
        try:
            base,_,_=running_session(profile)
        except (OSError,ValueError,KeyError):
            diagnostic=os.environ.get('BRAID_NATIVE_DIAGNOSTICS')
            if diagnostic:Path(diagnostic).write_text(''.join(traceback.format_exception(error)))
            if sys.stderr:print('Braid could not start: '+str(error),file=sys.stderr)
            return 2
        if not args.no_browser:webbrowser.open(base)
        return 0
    except (ValueError,OSError) as error:
        diagnostic=os.environ.get('BRAID_NATIVE_DIAGNOSTICS')
        if diagnostic:Path(diagnostic).write_text(''.join(traceback.format_exception(error)))
        if sys.stderr:print('Braid could not start: '+str(error),file=sys.stderr)
        return 2
    session=server.preview_profile/'session.json'
    atomic_private_write(session,json.dumps({'port':server.server_port,'version':__version__,'pid':os.getpid()}).encode())
    def stop_signal(signum,frame):raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,stop_signal)
    try:
        if not args.no_browser:webbrowser.open('http://127.0.0.1:'+str(server.server_port)+'/')
        server.serve_forever(poll_interval=.2)
    except KeyboardInterrupt:
        pass
    finally:
        session.unlink(missing_ok=True)
        server.server_close()
    return 0


if __name__=='__main__':raise SystemExit(main())
