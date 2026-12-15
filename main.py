import ctypes
import os
import socket
import sys

# ── Single instance ──────────────────────────────────────────────────────────
# Two copies used to end up running now and then; they fight over the camera
# and over the cursor writer, which shows up as the app "freezing".  Belt and
# braces: a named mutex (fast, per session) plus an exclusive localhost socket
# (released by the OS even if the process is killed).
_k32 = ctypes.WinDLL('kernel32', use_last_error=True)
_mutex = _k32.CreateMutexW(None, False, "SlightMouse_SingleInstance")
if ctypes.get_last_error() == 183:
    os._exit(0)

_lock_sock = None
for _port in (47653, 47654, 47655):
    try:
        _s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        _s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        _s.bind(("127.0.0.1", _port))
        _s.listen(1)
        _lock_sock = _s
        break
    except OSError:
        try:
            _s.close()
        except Exception:
            pass
        continue
if _lock_sock is None:
    os._exit(0)

def _report_crash(exc):
    """Write startup/thread failures to a local log instead of dying silently."""
    try:
        import traceback
        base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
        d = os.path.join(base, 'SlightMouse')
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, 'crash.log'), 'a', encoding='utf-8') as fh:
            fh.write('\n=== SlightMouse crash %s ===\n' % time.strftime('%Y-%m-%d %H:%M:%S'))
            traceback.print_exc(file=fh)
    except Exception:
        pass


def _startup_update_check():
    """Ask once on launch if a newer version exists (never auto-downloads)."""
    def ask(available, remote):
        if not available:
            return
        try:
            import ctypes
            msg = ("A newer SlightMouse version (%s) is available.\n"
                   "Update now? Your settings will be kept." % remote)
            r = ctypes.windll.user32.MessageBoxW(
                0, msg, "SlightMouse update", 0x0004 | 0x0020)  # YESNO|QUESTION
            if r == 6:  # IDYES
                import updater
                updater.apply()
        except Exception:
            pass
    try:
        import updater
        updater.check_async(ask)
    except Exception:
        pass


def _hook_exceptions():
    import threading
    import traceback
    base_hook = threading.excepthook

    def hook(args):
        try:
            _report_crash(args.exc_value)
        except Exception:
            pass
        if base_hook is not None:
            try:
                base_hook(args)
            except Exception:
                pass

    threading.excepthook = hook


import time  # noqa: E402  (used by _report_crash)
from SlightMouse import SlightMouse  # noqa: E402

if __name__ == '__main__':
    try:
        _hook_exceptions()
        smouse = SlightMouse()
        smouse.launch()
        _startup_update_check()
    except Exception:
        _report_crash(None)
        raise
