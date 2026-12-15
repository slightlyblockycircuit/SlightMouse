"""Screen geometry shared by the cursor mapping and the overlay."""

import ctypes
import os
import time

IS_WINDOWS = os.name == "nt"

# On Windows we can ask the OS directly.  Elsewhere Tk will supply the real
# size when a window exists; the constants are only a headless fallback.
_user32 = ctypes.windll.user32 if IS_WINDOWS else None

# tip landmark -> neighbouring knuckle, used to decide if a finger is curled
FINGER_TIPS = {
    8: 6,
    12: 10,
    16: 14,
    20: 18,
}

screen_size = ((_user32.GetSystemMetrics(0), _user32.GetSystemMetrics(1))
               if _user32 else (1920, 1080))

# Virtual desktop = the bounding box of every monitor. The origin can be
# negative when a secondary display sits left of / above the primary one.
_virtual_cache = [0.0, (0, 0, 0, 0)]


def virtual_rect():
    """(x, y, w, h) of all monitors, re-read once a second.

    Re-reading matters: monitors can be plugged in, unplugged, rotated or
    resized while the app runs, and the cursor mapping has to follow.
    """
    now = time.time()
    if now - _virtual_cache[0] > 1.0:
        if _user32 is not None:
            x = _user32.GetSystemMetrics(76)
            y = _user32.GetSystemMetrics(77)
            w = _user32.GetSystemMetrics(78)
            h = _user32.GetSystemMetrics(79)
            if w <= 0 or h <= 0:
                x, y = 0, 0
                w, h = _user32.GetSystemMetrics(0), _user32.GetSystemMetrics(1)
        else:
            x, y = 0, 0
            w, h = screen_size
        _virtual_cache[0] = now
        _virtual_cache[1] = (x, y, w, h)
    return _virtual_cache[1]
