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

from SlightMouse import SlightMouse

if __name__ == '__main__':
    smouse = SlightMouse()
    smouse.launch()
