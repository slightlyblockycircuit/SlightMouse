"""Best-effort camera capability probe.

OpenCV does not expose a list of supported modes, so this opens the default
camera once, reads the mode the driver selected, and caches it.  If no camera
is available (headless machines, CI, a busy webcam) the values fall back to a
common 1080p/30 fps profile so the settings window still works.
"""

import threading

import cv2

# MediaPipe's palm detector runs on a 192x192 input.  Below roughly this width
# a hand is too small for reliable detection, so it is the lower quality bound.
MIN_ANALYSIS_WIDTH = 192

FALLBACK_WIDTH = 1920
FALLBACK_HEIGHT = 1080
FALLBACK_FPS = 30.0

_cache = None
_lock = threading.Lock()


def _clean(value, fallback, low, high):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    if not low <= number <= high:
        return fallback
    return number


def probe(force=False):
    """Return ``{"width", "height", "fps"}`` for the default camera."""
    global _cache
    with _lock:
        if _cache is not None and not force:
            return dict(_cache)

    result = {
        "width": FALLBACK_WIDTH,
        "height": FALLBACK_HEIGHT,
        "fps": FALLBACK_FPS,
    }

    backends = [getattr(cv2, "CAP_DSHOW", None),
                getattr(cv2, "CAP_MSMF", None),
                cv2.CAP_ANY]
    for backend in backends:
        cap = None
        try:
            cap = (cv2.VideoCapture(0, backend) if backend is not None
                   else cv2.VideoCapture(0))
            if cap is None or not cap.isOpened():
                continue
            width = _clean(cap.get(cv2.CAP_PROP_FRAME_WIDTH),
                           FALLBACK_WIDTH, 320, 7680)
            height = _clean(cap.get(cv2.CAP_PROP_FRAME_HEIGHT),
                            FALLBACK_HEIGHT, 240, 4320)
            fps = _clean(cap.get(cv2.CAP_PROP_FPS),
                         FALLBACK_FPS, 1, 240)
            result = {"width": int(width), "height": int(height), "fps": fps}
            break
        except Exception:
            continue
        finally:
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass

    with _lock:
        _cache = result
    return dict(result)


def min_quality(width=None):
    """Smallest quality fraction that still gives MediaPipe enough pixels."""
    if width is None:
        width = probe()["width"]
    return round(min(1.0, MIN_ANALYSIS_WIDTH / float(max(1, width))), 3)
