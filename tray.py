"""System-tray icon for SlightMouse.

The tray runs on its own daemon thread and is completely event driven: it costs
one idle Windows message loop, no polling.  All callbacks are passed in from
SlightMouse so this module has no import of the app (no cycles).
"""

import threading

_icon = None
_lock = threading.Lock()


def _image(size: int = 64):
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((1, 1, size - 2, size - 2), radius=14,
                        fill=(0, 0, 0, 255), outline=(0, 230, 255, 255),
                        width=3)
    # palm + four fingers, chunky enough to read at 16 px
    d.rounded_rectangle((23, 32, 41, 51), radius=6, fill=(0, 230, 255, 255))
    for x, top in ((20, 17), (28, 12), (36, 14), (44, 21)):
        d.rounded_rectangle((x, top, x + 6, 36), radius=3,
                            fill=(0, 230, 255, 255))
    return img


def start(on_settings, on_toggle_pause, is_paused, on_exit) -> bool:
    """Create the tray icon.  Returns True when it was started."""
    global _icon
    with _lock:
        if _icon is not None:
            return True
        try:
            import pystray
        except Exception:
            return False

        menu = pystray.Menu(
            pystray.MenuItem("Settings…",
                             lambda icon, item: on_settings(),
                             default=True),
            pystray.MenuItem("Pause gestures",
                             lambda icon, item: on_toggle_pause(),
                             checked=lambda item: is_paused()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Exit SlightMouse",
                             lambda icon, item: on_exit()),
        )
        try:
            _icon = pystray.Icon("SlightMouse", _image(),
                                 "SlightMouse — gesture mouse", menu)
        except Exception:
            _icon = None
            return False

        threading.Thread(target=_icon.run, daemon=True,
                         name="slightmouse-tray").start()
        return True


def stop() -> None:
    global _icon
    with _lock:
        icon, _icon = _icon, None
    if icon is not None:
        try:
            icon.stop()
        except Exception:
            pass
