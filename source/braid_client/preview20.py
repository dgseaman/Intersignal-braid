"""Launch Braid 2.6 Preview source in a dedicated local profile.

Usage: python -m braid_client.preview20 [--port 0] [--profile PATH] [--open]
This does not install Braid, alter launcher metadata, or migrate an older profile.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import threading
import webbrowser

from folio.integration import FolioSurface
from folio.lifecycle import lock_profile
from .keys import load_or_create_signing_key
from .messenger import MessengerService
from .messenger_http import MessengerHTTPServer, MessengerHandler
from .private_files import atomic_private_write, private_dir

MARKER_NAME = '.braid-2-preview.json'
MARKER = {'schema': 'intersignal.braid.source-preview.v1', 'product': 'Braid 2.6 Preview',
          'isolated_profile': True, 'stable_profile_migration': False}
LEGACY_MARKERS = tuple({**MARKER, 'product': product} for product in ('Braid 2.0', 'Braid 2.1', 'Braid 2.2', 'Braid 2.3 Preview'))
LEGACY_MARKER = LEGACY_MARKERS[0]  # Compatibility for profile tooling.
LOCK_NAME = '.braid-2-preview.lock'


class PreviewProfileInUse(ValueError):
    """A valid preview profile is already owned by a running process."""


def _normal_profile_roots():
    home = Path.home()
    local = Path(os.environ.get('LOCALAPPDATA', str(home/'AppData'/'Local')))
    xdg = Path(os.environ.get('XDG_DATA_HOME', str(home/'.local'/'share')))
    roots = [home/'.braid', home/'Library'/'Application Support'/'Intersignal'/'Braid',
             home/'Library'/'Application Support'/'Intersignal'/'Folio',
             local/'Intersignal'/'Braid', local/'Intersignal'/'Folio',
             xdg/'intersignal'/'braid', xdg/'intersignal'/'folio']
    for name in ('BRAID_MESSENGER_HOME', 'BRAID_FOLIO_LEGACY_HOME'):
        if os.environ.get(name):
            roots.append(Path(os.environ[name]).expanduser())
    return [root.resolve() for root in roots]


def _inspect_profile(profile):
    requested = Path(profile).expanduser()
    if requested.is_symlink():
        raise ValueError('Choose an ordinary dedicated Braid folder, not a linked folder.')
    root = requested.resolve()
    for stable in _normal_profile_roots():
        if root == stable or stable in root.parents:
            raise ValueError('Braid 2.6 Preview cannot use an older Braid or Folio profile location.')
    if root.exists() and not root.is_dir():
        raise ValueError('The Braid 2.6 Preview profile must be a dedicated folder.')
    existing = list(root.iterdir()) if root.exists() else []
    marker = root/MARKER_NAME
    if existing:
        if not marker.is_file() or marker.is_symlink() or marker.stat().st_size > 1024:
            raise ValueError('This nonempty folder is not a marked Braid 2.6 Preview profile. Choose a new empty folder.')
        try:
            value = json.loads(marker.read_text('utf-8'))
        except (ValueError, UnicodeError, OSError):
            raise ValueError('The dedicated Braid profile marker is invalid.') from None
        if not any(json.dumps(value, sort_keys=True) == json.dumps(allowed, sort_keys=True)
                   for allowed in (MARKER, *LEGACY_MARKERS)):
            raise ValueError('The dedicated Braid profile marker does not match this workspace.')
        # A marker does not authorize linked storage to escape into a stable rig.
        for current, directories, files in os.walk(root, followlinks=False):
            if any((Path(current)/name).is_symlink() for name in [*directories, *files]):
                raise ValueError('Braid storage cannot contain linked files or folders.')
        saved = any(path.name not in {MARKER_NAME, LOCK_NAME} for path in existing)
        if saved and not (root/'identity.key').is_file():
            raise ValueError('This Braid profile has saved data but its identity key is missing. Restore the key before reopening it.')
    return root, bool(existing)


class PreviewHTTPServer(MessengerHTTPServer):
    def __init__(self, address, handler, ownership):
        self._preview_ownership = ownership
        self._preview_close_lock = threading.RLock()
        self._preview_closed = False
        super().__init__(address, handler)

    def server_close(self):
        with self._preview_close_lock:
            if self._preview_closed:
                return
            self._preview_closed = True
            try:
                super().server_close()
            finally:
                if self._preview_ownership is not None:
                    self._preview_ownership.close()
                    self._preview_ownership = None


def create_preview_server(profile, port=0):
    """Return a bound, unstarted loopback server owning only a marked preview."""
    if isinstance(port, bool) or not isinstance(port, int) or not 0 <= port <= 65535:
        raise ValueError('Choose a port between 0 and 65535; 0 selects an available local port.')
    root, reused = _inspect_profile(profile)  # Validate before touching storage.
    private_dir(root)
    ownership = lock_profile(root/LOCK_NAME)
    if ownership is None:
        raise PreviewProfileInUse('This Braid profile is already open. Use its existing browser window or choose another dedicated folder.')
    server = service = None
    try:
        if not reused:
            # A concurrent writer cannot silently turn an empty folder into a
            # normal profile between initial inspection and lock acquisition.
            if any(path.name != LOCK_NAME for path in root.iterdir()):
                raise ValueError('The selected folder changed while Braid was starting. Choose a dedicated empty folder.')
            atomic_private_write(root/MARKER_NAME, json.dumps(MARKER, sort_keys=True, indent=2).encode('utf-8'))
        key, _, _ = load_or_create_signing_key(str(root/'identity.key'))
        service = MessengerService(key, root/'inbox', home=root/'messenger')
        server = PreviewHTTPServer(('127.0.0.1', port), MessengerHandler, ownership)
        server.messenger = service
        server.preview_profile = root
        # Existing Folio deliberately skips legacy migration when its destination
        # exists. Precreate ONLY the preview destination, so even an inherited
        # BRAID_FOLIO_LEGACY_HOME cannot cause migration or legacy-profile writes.
        private_dir(service.home/'folio')
        server.folio = FolioSurface(service, server.server_port)
        return server
    except Exception:
        if server is not None:
            server.server_close()
        elif service is not None:
            service.close()
        if not ownership.closed:
            ownership.close()
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description='Open Braid 2.6 Preview source in an isolated profile.')
    parser.add_argument('--port', type=int, default=0, help='Loopback UI port; 0 chooses an available port.')
    parser.add_argument('--profile', type=Path, default=Path.cwd()/'.braid-2.6-preview', help='Dedicated empty or marked Braid folder.')
    parser.add_argument('--open', action='store_true', help='Open the local workspace in your browser.')
    args = parser.parse_args(argv)
    try:
        server = create_preview_server(args.profile, args.port)
    except (ValueError, OSError) as exc:
        print('Braid could not start: '+str(exc), file=sys.stderr)
        return 2
    url = 'http://127.0.0.1:'+str(server.server_port)+'/'
    from . import __version__
    print('Braid 2.6 Preview '+__version__+' — isolated profile.', flush=True)
    print('Local workspace: '+url, flush=True)
    print('Dedicated Braid profile: '+str(server.preview_profile), flush=True)
    print('Fresh profiles start without receiving, MCP grants, or sample content. Press Ctrl+C to close.', flush=True)
    try:
        if args.open:
            webbrowser.open(url)
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
