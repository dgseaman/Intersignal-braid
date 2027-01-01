"""Frozen Braid 2.3 Preview entry; older applications and profiles remain separate."""
import sys
import os
from pathlib import Path
import traceback
import faulthandler
from braid_client.native_entry import main
from braid_client.release_identity import APP_NAME
if __name__ == '__main__':
    # Opt-in developer diagnostics stay outside the app/profile and are never
    # included in a public bundle. Capture startup stalls as well as exceptions.
    trace = None
    if os.environ.get('BRAID_NATIVE_DIAGNOSTICS'):
        trace = Path(os.environ['BRAID_NATIVE_DIAGNOSTICS'] + '.trace').open('w')
        faulthandler.dump_traceback_later(8, file=trace)
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(0)
    except Exception as error:
        diagnostic=os.environ.get('BRAID_NATIVE_DIAGNOSTICS')
        if diagnostic:
            Path(diagnostic).write_text(traceback.format_exc())
            raise SystemExit(1)
        if sys.stderr:print('Braid could not start: '+str(error),file=sys.stderr)
        elif sys.platform=='darwin':
            from AppKit import NSAlert
            alert=NSAlert.alloc().init()
            alert.setMessageText_(APP_NAME+' could not start')
            alert.setInformativeText_(str(error))
            alert.runModal()
        elif sys.platform=='win32':
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,str(error),APP_NAME+' could not start',0x10)
        raise SystemExit(1)
    finally:
        if trace is not None:
            faulthandler.cancel_dump_traceback_later()
            trace.close()
