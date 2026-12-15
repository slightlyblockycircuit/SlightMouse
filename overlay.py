"""Transparent, always-on-top, click-through full-screen overlay that draws a
compact cyan hand-skeleton at the mouse cursor and hides the system arrow while
a hand is shown.

The window is created once and never moved — only canvas item coordinates
change each frame, which is cheap and cannot flicker.  Hiding the arrow uses
SetSystemCursor (works reliably) but only on real show/hide transitions.

OneEuroFilter smooths every joint and the scale: jitter-free at rest, still
snappy on fast motion.

Runs its own Tk mainloop in a daemon thread.  Push landmarks with
``set_hands(...)``; call ``stop()`` before exiting so the cursor is restored.
"""

import ctypes
import ctypes.wintypes as wintypes
import math
import os
import threading
import time

IS_WINDOWS = os.name == "nt"

import config as cfgmod
import gesture_recorder as rec
from math_funcs import OneEuroFilter

try:
    import tkinter as tk
    _TK_OK = True
except Exception:
    _TK_OK = False

TRANSPARENT = "#010203"     # magic key colour -> see-through
COLOR       = "#00e6ff"     # cyan skeleton
CAM_BLUE    = "#1e90ff"     # camera used by this app only
CAM_RED     = "#ff3b30"     # camera used by another app too
JOINT_R     = 3
LINE_W      = 2
HAND_LEN_PX = 140.0         # on-screen wrist→middle-KNUCKLE length (curl-invariant)
SECOND_DX   = -270.0        # x offset for the 2nd hand (px)
FLIP_X      = True          # mirror x so the skeleton matches your real hand

# OneEuro tuning: low min_cutoff = smooth at rest, beta adds speed on motion.
PT_MIN_CUTOFF = 1.5
PT_BETA       = 0.05
SC_MIN_CUTOFF = 0.6         # scale smoothed hard so the size never "breathes"
SC_BETA       = 0.0

ON_FRAMES    = 4            # frames a hand must be present before hiding cursor
OFF_FRAMES   = 6            # frames with no hand before showing cursor again
HOLD_FRAMES  = 8            # keep the last pose if a hand drops out briefly
POLL_MS      = 33           # 30 Hz matches the hand pipeline; halves Tk load
SHOW_DELAY_S = 0.2         # delay before showing skeleton after detecting hand

# Screen mapping for per-hand positioning (matches actions.py cursor mapping).
CURSOR_LANDMARK = 9
ABS_MARGIN_X    = 0.35
ABS_MARGIN_Y    = 0.28
DIST_REF_SIZE   = 0.11
DIST_GAIN_MIN   = 1.0
DIST_GAIN_MAX   = 6.0

CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 4),          # thumb
    (0, 5), (5, 6), (6, 7), (7, 8),          # index
    (5, 9), (9, 10), (10, 11), (11, 12),     # middle
    (9, 13), (13, 14), (14, 15), (15, 16),   # ring
    (13, 17), (17, 18), (18, 19), (19, 20),  # pinky
    (0, 17),                                 # palm
)

_lock = threading.Lock()
_hands = []
_started = False
_stop = False
_enabled = True

# Camera privacy indicator: 0 = camera idle, 1 = only this app, 2 = other app.
_cam_state = 0

# ── Live settings ─────────────────────────────────────────────────────────────
# Written by apply_config() (any thread) and read by the Tk poll loop.  Plain
# module globals are fine here: assignment of a str/bool/float is atomic under
# the GIL, and the poll loop only cares that it eventually sees the new value.
SKEL_SCALE  = 1.0
SKEL_COLOR  = COLOR
CI_ENABLED  = True
CI_COLOR    = CAM_RED
DOT_ENABLED = False
DOT_COLOR   = "#00c853"

_settings_req = False       # set from the tray thread, handled on the Tk thread
_config_applier = None      # SlightMouse.apply_config, registered at launch
_force_cursor = False       # recorder window open: never hide the real cursor


def set_force_cursor(flag: bool) -> None:
    """Keep the system cursor visible (used while the gesture recorder is open)."""
    global _force_cursor
    _force_cursor = bool(flag)
    if _force_cursor:
        show_cursor()


def apply_config(cfg) -> None:
    """Push the visual settings into the overlay (thread-safe, never raises)."""
    global SKEL_SCALE, SKEL_COLOR, CI_ENABLED, CI_COLOR, DOT_ENABLED, DOT_COLOR
    try:
        ov = cfg.get("overlay") or {}
        ci = cfg.get("camera_indicator") or {}
        dot = cfg.get("status_dot") or {}
        SKEL_SCALE = min(2.0, max(0.5, float(ov.get("scale", 1.0))))
        SKEL_COLOR = str(ov.get("color") or COLOR).lower()
        CI_ENABLED = bool(ci.get("enabled", True))
        CI_COLOR = str(ci.get("color") or CAM_RED).lower()
        DOT_ENABLED = bool(dot.get("enabled", False))
        DOT_COLOR = str(dot.get("color") or "#00c853").lower()
    except Exception:
        pass


def apply_live(cfg) -> None:
    """Push a settings change into the running app without closing the window."""
    func = _config_applier
    if func is not None:
        try:
            func(cfg)
        except Exception:
            pass


def set_config_applier(func) -> None:
    """Register the callback that applies non-visual settings to the app."""
    global _config_applier
    _config_applier = func


def open_settings() -> None:
    """Ask the Tk thread to show the settings window.  Safe from any thread."""
    global _settings_req
    _settings_req = True


def set_camera_state(state: int) -> None:
    global _cam_state
    _cam_state = state


def set_hands(hands) -> None:
    """hands: list of ([(x, y) * 21], handedness).

    Sorted so the Right hand (which drives the cursor) always lands in slot 0
    (drawn at the cursor) and the Left hand in slot 1 (offset to its left) —
    otherwise MediaPipe's output order can flip the two skeletons.
    """
    global _hands
    # Stable Right-then-Left split, identical to the old sorted() key but
    # without building a key list on every controller frame.
    rights, lefts = [], []
    for hand in hands:
        (rights if str(hand[1]) == "Right" else lefts).append(hand)
    with _lock:
        _hands = rights + lefts


def toggle_enabled() -> bool:
    """Flip hand-skeleton visibility.  Returns the new state."""
    global _enabled
    _enabled = not _enabled
    return _enabled


def is_enabled() -> bool:
    return _enabled


def _blank_cursor():
    if not IS_WINDOWS:
        return None
    u = ctypes.windll.user32
    u.CreateCursor.restype = ctypes.c_void_p
    and_mask = ctypes.create_string_buffer(b"\xff" * (32 * 32 // 8))
    xor_mask = ctypes.create_string_buffer(b"\x00" * (32 * 32 // 8))
    return u.CreateCursor(None, 0, 0, 32, 32, and_mask, xor_mask)


_cursor_hidden = False


def hide_cursor() -> None:
    """Replace common system cursors with a blank one (reliable hiding).

    ``SetSystemCursor`` takes ownership of each handle and destroys it, so the
    only thing worth avoiding is doing the whole set again while already hidden
    (that is what used to allocate nine cursors on every stray transition).
    """
    global _cursor_hidden
    if _cursor_hidden:
        return
    ids = (32512, 32513, 32514, 32515, 32516, 32644, 32645, 32646, 32649)
    try:
        u = ctypes.windll.user32
        for cid in ids:
            h = _blank_cursor()
            if not h:
                continue
            if not u.SetSystemCursor(ctypes.c_void_p(h), cid):
                # Failed calls do NOT take ownership: destroy or leak forever.
                try:
                    u.DestroyCursor(ctypes.c_void_p(h))
                except Exception:
                    pass
        _cursor_hidden = True
    except Exception:
        pass


def show_cursor() -> None:
    """Reload the cursors from the registry (restores the arrow)."""
    global _cursor_hidden
    try:
        ctypes.windll.user32.SystemParametersInfoW(0x0057, 0, None, 0x02)
        _cursor_hidden = False
    except Exception:
        pass


def stop() -> None:
    global _stop
    _stop = True
    show_cursor()


def _cursor_pos():
    pt = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


class _RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT),
                ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]


def _set_dpi_aware() -> None:
    """Work in real pixels on every monitor (mixed-DPI / scaled displays)."""
    if not IS_WINDOWS:
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # per-monitor aware
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _virtual_rect():
    """(x, y, w, h) of the bounding box of every monitor."""
    if not IS_WINDOWS:
        try:
            return 0, 0, root.winfo_screenwidth(), root.winfo_screenheight()
        except Exception:
            return 0, 0, 1920, 1080
    u = ctypes.windll.user32
    x = u.GetSystemMetrics(76)      # SM_XVIRTUALSCREEN
    y = u.GetSystemMetrics(77)      # SM_YVIRTUALSCREEN
    w = u.GetSystemMetrics(78)      # SM_CXVIRTUALSCREEN
    h = u.GetSystemMetrics(79)      # SM_CYVIRTUALSCREEN
    if w <= 0 or h <= 0:
        return 0, 0, u.GetSystemMetrics(0), u.GetSystemMetrics(1)
    return x, y, w, h


def _hand_screen_pos(pts, vrect):
    """Map normalized hand landmarks to a screen position (per-hand)."""
    if len(pts) <= CURSOR_LANDMARK:
        return None
    lm = pts[CURSOR_LANDMARK]
    nx = 1.0 - lm[0]
    ny = lm[1]
    nx = (nx - ABS_MARGIN_X) / (1.0 - 2.0 * ABS_MARGIN_X)
    ny = (ny - ABS_MARGIN_Y) / (1.0 - 2.0 * ABS_MARGIN_Y)
    nx = 0.0 if nx < 0.0 else (1.0 if nx > 1.0 else nx)
    ny = 0.0 if ny < 0.0 else (1.0 if ny > 1.0 else ny)
    dx = pts[CURSOR_LANDMARK][0] - pts[0][0]
    dy = pts[CURSOR_LANDMARK][1] - pts[0][1]
    size = (dx * dx + dy * dy) ** 0.5
    if size > 1e-4:
        gain = DIST_REF_SIZE / size
        if gain < DIST_GAIN_MIN:
            gain = DIST_GAIN_MIN
        elif gain > DIST_GAIN_MAX:
            gain = DIST_GAIN_MAX
        nx = 0.5 + (nx - 0.5) * gain
        ny = 0.5 + (ny - 0.5) * gain
        nx = 0.0 if nx < 0.0 else (1.0 if nx > 1.0 else nx)
        ny = 0.0 if ny < 0.0 else (1.0 if ny > 1.0 else ny)
    vx, vy, vw, vh = vrect
    return (vx + nx * (vw - 1), vy + ny * (vh - 1))


def _monitors():
    """(x, y, w, h) of each monitor, in virtual-desktop coordinates."""
    out = []
    try:
        u = ctypes.windll.user32
        proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR,
                                  wintypes.HDC, ctypes.POINTER(_RECT),
                                  wintypes.LPARAM)

        def _cb(hmon, hdc, lprc, data):
            mi = _MONITORINFO()
            mi.cbSize = ctypes.sizeof(_MONITORINFO)
            if u.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                r = mi.rcMonitor
                out.append((r.left, r.top,
                            r.right - r.left, r.bottom - r.top))
            return True

        u.EnumDisplayMonitors(None, None, proc(_cb), 0)
    except Exception:
        out = []
    if not out:
        x, y, w, h = _virtual_rect()
        out = [(x, y, w, h)]
    return out


def _place_window(win, x, y, w, h) -> None:
    """Put the toplevel on an exact rect; negative coordinates are fine."""
    try:
        u = ctypes.windll.user32
        hwnd = u.GetParent(win.winfo_id()) or win.winfo_id()
        u.SetWindowPos(ctypes.c_void_p(hwnd), ctypes.c_void_p(-1),
                       x, y, w, h, 0x0010 | 0x0040)   # NOACTIVATE | SHOWWINDOW
    except Exception:
        pass


def _make_click_through(win) -> None:
    try:
        GWL_EXSTYLE = -20
        WS_EX_LAYERED = 0x00080000
        WS_EX_TRANSPARENT = 0x00000020
        WS_EX_NOACTIVATE = 0x08000000
        WS_EX_TOOLWINDOW = 0x00000080
        u = ctypes.windll.user32
        hwnd = u.GetParent(win.winfo_id()) or win.winfo_id()
        style = u.GetWindowLongW(hwnd, GWL_EXSTYLE)
        u.SetWindowLongW(
            hwnd, GWL_EXSTYLE,
            style | WS_EX_LAYERED | WS_EX_TRANSPARENT
            | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
        )
    except Exception:
        pass


def _run() -> None:
    _set_dpi_aware()
    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.configure(bg=TRANSPARENT)
    try:
        root.attributes("-transparentcolor", TRANSPARENT)
    except Exception:
        pass
    # Try to enable XOR/invert if possible
    try:
        root.attributes("-alpha", 0.99)
    except Exception:
        pass

    vx, vy, vw, vh = _virtual_rect()
    geom = [vx, vy, vw, vh]          # live layout; refreshed when displays change
    mon_cache = [_monitors()]
    root.geometry(f"{vw}x{vh}+0+0")

    poll_interval = 33          # ms between poll calls
    _idle_since = time.time()   # track when hands last seen

    c = tk.Canvas(root, width=vw, height=vh, bg=TRANSPARENT,
                  highlightthickness=0)
    c.pack()

    items = []
    for _ in range(2):
        lines = [c.create_line(0, 0, 0, 0, fill=COLOR, width=LINE_W,
                               state="hidden") for _ in CONNECTIONS]
        joints = [c.create_oval(0, 0, 0, 0, fill=COLOR, outline="",
                                state="hidden") for _ in range(21)]
        # Inverted crosshair near thumb/index
        cross_bh = c.create_line(0,0,0,0, fill="#000000", width=3, state="hidden")
        cross_bv = c.create_line(0,0,0,0, fill="#000000", width=3, state="hidden")
        cross_wh = c.create_line(0,0,0,0, fill="#ffffff", width=1, state="hidden")
        cross_wv = c.create_line(0,0,0,0, fill="#ffffff", width=1, state="hidden")
        items.append((lines, joints, cross_bh, cross_bv, cross_wh, cross_wv))

    # Camera-in-use indicator and always-on status dot: two small semicircles
    # hanging from the top middle of every monitor.  The privacy dot is offset
    # slightly left of centre, the status dot right of centre, so both can be
    # visible at once and never overlap.
    PRIV_R = 4
    DOT_GAP = 18
    priv = []
    stat = []

    def _rebuild_priv():
        """(Re)create both indicators per monitor, for the current layout."""
        for a in priv:
            c.delete(a)
        for a in stat:
            c.delete(a)
        priv.clear()
        stat.clear()
        gx, gy = geom[0], geom[1]
        show_ci = CI_ENABLED and _cam_state == 2
        for (mx, my, mw, mh) in mon_cache[0]:
            ccx = mx - gx + mw // 2
            ctop = my - gy
            priv.append(
                c.create_arc(ccx - PRIV_R, ctop - PRIV_R,
                             ccx + PRIV_R, ctop + PRIV_R,
                             start=180, extent=180, style="pieslice",
                             outline="", fill=CI_COLOR,
                             state="normal" if show_ci else "hidden"))
            sx = ccx + DOT_GAP
            stat.append(
                c.create_arc(sx - PRIV_R, ctop - PRIV_R,
                             sx + PRIV_R, ctop + PRIV_R,
                             start=180, extent=180, style="pieslice",
                             outline="", fill=DOT_COLOR,
                             state="normal" if DOT_ENABLED else "hidden"))

    _rebuild_priv()

    root.withdraw()
    root.update_idletasks()
    _make_click_through(root)
    _place_window(root, vx, vy, vw, vh)
    root.deiconify()

    rel = [None, None]        # per-slot smoothed offsets from the cursor
    fx = [None, None]         # per-slot x OneEuro filters (21 each)
    fy = [None, None]         # per-slot y OneEuro filters (21 each)
    fs = [None, None]         # per-slot scale OneEuro filter
    age = [HOLD_FRAMES + 1, HOLD_FRAMES + 1]   # frames since last seen
    hidden = False
    on_ct = 0
    off_ct = 0
    top_tick = 0
    first_seen = [0.0, 0.0]
    show_ready = [False, False]

    def _reset_slot(slot):
        rel[slot] = None
        fx[slot] = fy[slot] = fs[slot] = None
        age[slot] = HOLD_FRAMES + 1
        first_seen[slot] = 0.0
        show_ready[slot] = False

    shown = [False, False]
    last_skel = None         # last (colour) applied to the canvas items
    last_dots = None         # last dot visibility/colour combination applied
    settings_win = [None]    # open settings Toplevel, if any

    def _draw(slot, ox, oy, points, lock_to_pointer=False):
        lines, joints, cross_bh, cross_bv, cross_wh, cross_wv = items[slot]
        if lock_to_pointer:
            # Shift the whole skeleton (before anything is drawn) so the
            # thumb/index midpoint lands on the OS pointer.  The crosshair
            # below is that same midpoint, so it stays centred on the hand
            # and on the pointer at every hand-size setting.
            ox -= (points[4][0] + points[8][0]) / 2.0
            oy -= (points[4][1] + points[8][1]) / 2.0
        for k, (a, b) in enumerate(CONNECTIONS):
            c.coords(lines[k], ox + points[a][0], oy + points[a][1],
                     ox + points[b][0], oy + points[b][1])
        for i in range(21):
            x, y = points[i]
            c.coords(joints[i], ox + x - JOINT_R, oy + y - JOINT_R,
                     ox + x + JOINT_R, oy + y + JOINT_R)
        # Crosshair at midpoint of thumb tip (4) and index tip (8), exactly
        # like V0.4.1.  For the cursor hand the skeleton was shifted above so
        # this midpoint coincides with the OS pointer.
        tx, ty = points[4]
        ix, iy = points[8]
        cxh = ox + (tx + ix) / 2.0
        cyh = oy + (ty + iy) / 2.0
        r = 5
        c.coords(cross_bh, cxh - r, cyh, cxh + r, cyh)
        c.coords(cross_bv, cxh, cyh - r, cxh, cyh + r)
        c.coords(cross_wh, cxh - 3, cyh, cxh + 3, cyh)
        c.coords(cross_wv, cxh, cyh - 3, cxh, cyh + 3)
        # The crosshair fill/width are set once when the items are created;
        # only show/hide changes here, so no per-frame restyling is needed.
        if not shown[slot]:
            for ln in lines:
                c.itemconfigure(ln, state="normal")
            for jt in joints:
                c.itemconfigure(jt, state="normal")
            c.itemconfigure(cross_bh, state="normal")
            c.itemconfigure(cross_bv, state="normal")
            c.itemconfigure(cross_wh, state="normal")
            c.itemconfigure(cross_wv, state="normal")
            shown[slot] = True

    def _hide(slot):
        if not shown[slot]:
            return
        lines, joints, cross_bh, cross_bv, cross_wh, cross_wv = items[slot]
        for ln in lines:
            c.itemconfigure(ln, state="hidden")
        for jt in joints:
            c.itemconfigure(jt, state="hidden")
        c.itemconfigure(cross_bh, state="hidden")
        c.itemconfigure(cross_bv, state="hidden")
        c.itemconfigure(cross_wh, state="hidden")
        c.itemconfigure(cross_wv, state="hidden")
        shown[slot] = False

    disp_tick = 0

    def poll():
        nonlocal hidden, on_ct, off_ct, top_tick, disp_tick, poll_interval, _idle_since
        nonlocal last_skel, last_dots
        global _settings_req
        if _stop:
            try:
                root.destroy()
            except Exception:
                pass
            return

        # Settings requested from the tray: build (or raise) the window on this
        # thread only — Tk is not thread-safe.
        if _settings_req:
            _settings_req = False
            win = settings_win[0]
            if win is not None:
                try:
                    win.deiconify()
                    win.lift()
                    win.focus_force()
                except Exception:
                    settings_win[0] = None
                    win = None
            if win is None:
                try:
                    import settings_ui

                    def _saved(new_cfg):
                        saved = cfgmod.save(new_cfg)
                        apply_config(saved)
                        func = _config_applier
                        if func is not None:
                            try:
                                func(saved)
                            except Exception:
                                pass

                    def _closed():
                        settings_win[0] = None

                    settings_win[0] = settings_ui.open_window(
                        root, cfgmod.get(), _saved, _closed,
                        on_live=apply_live)
                except Exception:
                    settings_win[0] = None

        top_tick += 1
        if top_tick >= 30:            # re-assert topmost every ~1 s
            top_tick = 0
            root.attributes("-topmost", True)

        # Displays can be added, removed, rotated or resized at any time:
        # re-read the layout and follow it, so the overlay always covers the
        # whole desktop no matter the setup.
        disp_tick += 1
        if disp_tick >= 20:           # ~1 s
            disp_tick = 0
            mons = _monitors()
            rect = list(_virtual_rect())
            if mons != mon_cache[0] or rect != geom:
                mon_cache[0] = mons
                geom[:] = rect
                c.configure(width=geom[2], height=geom[3])
                root.geometry(f"{geom[2]}x{geom[3]}+0+0")
                _place_window(root, geom[0], geom[1], geom[2], geom[3])
                _rebuild_priv()

        with _lock:
            hands = list(_hands)

        # Hide the arrow only while the right hand is shown (cursor-driving hand).
        # If only the left hand is present, keep the system cursor visible where it was.
        has_right = any(str(h[1]) == "Right" for h in hands)
        if _enabled and has_right:
            on_ct += 1
            off_ct = 0
        else:
            off_ct += 1
            on_ct = 0
        if _force_cursor:
            want_hidden = False
        elif on_ct >= ON_FRAMES:
            want_hidden = True
        elif off_ct >= OFF_FRAMES:
            want_hidden = False
        else:
            want_hidden = hidden
        if want_hidden and not hidden:
            hide_cursor()
            hidden = True
        elif not want_hidden and hidden:
            show_cursor()
            hidden = False

        if hands:
            _idle_since = time.time()
        # The recorder needs full-rate drawing.  Otherwise the overlay eases
        # off when no right hand has been seen for a while.
        if rec.is_active():
            poll_interval = 33
        elif time.time() - _idle_since > 3.0:
            poll_interval = 200
        else:
            poll_interval = 33

        now = time.time()
        vrect = _virtual_rect()

        # Colour changes are rare; repaint the skeleton only when needed.
        if last_skel != SKEL_COLOR:
            last_skel = SKEL_COLOR
            for lines, joints, *_rest in items:
                for ln in lines:
                    c.itemconfigure(ln, fill=SKEL_COLOR)
                for jt in joints:
                    c.itemconfigure(jt, fill=SKEL_COLOR)

        for slot in range(2):
            live = (_enabled and slot < len(hands) and len(hands[slot][0]) >= 21)
            if live:
                if first_seen[slot] == 0.0:
                    first_seen[slot] = now
                if not show_ready[slot] and (now - first_seen[slot]) >= SHOW_DELAY_S:
                    show_ready[slot] = True
                pts = hands[slot][0]
                # Normalise on the palm (wrist→middle knuckle), not the fingertip:
                # a fist curls the fingertip toward the wrist, which used to blow
                # the skeleton up; an open palm stretched it smaller.
                d = math.hypot(pts[0][0] - pts[9][0], pts[0][1] - pts[9][1])
                if d < 0.01:
                    d = 0.01
                t_scale = HAND_LEN_PX * SKEL_SCALE / d
                t_scale = 300.0 if t_scale < 300.0 else (
                    4000.0 if t_scale > 4000.0 else t_scale)

                if fs[slot] is None:
                    fs[slot] = OneEuroFilter(SC_MIN_CUTOFF, SC_BETA)
                s = fs[slot].filter(t_scale, now)

                sign = -1.0 if FLIP_X else 1.0
                tgt = [(sign * (x - pts[9][0]) * s, (y - pts[9][1]) * s)
                       for (x, y) in pts]

                if fx[slot] is None:          # freshly acquired -> snap, no glide
                    fx[slot] = [OneEuroFilter(PT_MIN_CUTOFF, PT_BETA)
                                for _ in range(21)]
                    fy[slot] = [OneEuroFilter(PT_MIN_CUTOFF, PT_BETA)
                                for _ in range(21)]
                    rel[slot] = tgt
                else:
                    rel[slot] = [(fx[slot][i].filter(tgt[i][0], now),
                                  fy[slot][i].filter(tgt[i][1], now))
                                 for i in range(21)]
                age[slot] = 0
            else:
                age[slot] += 1
                if age[slot] == 1:
                    first_seen[slot] = 0.0
                    show_ready[slot] = False

            pts_rel = rel[slot]
            if _enabled and age[slot] <= HOLD_FRAMES and pts_rel is not None and show_ready[slot]:
                # Draw each hand at its own camera-mapped screen position.
                pos = _hand_screen_pos(hands[slot][0], vrect)
                if pos is None:
                    _hide(slot)
                    if age[slot] > HOLD_FRAMES:
                        _reset_slot(slot)
                    continue
                cursor_hand = str(hands[slot][1]) == "Right"
                if cursor_hand:
                    # Anchor this hand's landmark 9 to the filtered OS pointer
                    # so the skeleton and its crosshair share one origin.
                    mx, my = _cursor_pos()
                    ox = mx - geom[0]
                    oy = my - geom[1]
                else:
                    ox = pos[0] - geom[0] + 70.0
                    oy = pos[1] - geom[1] - 4.0
                _draw(slot, ox, oy, pts_rel, cursor_hand)
            else:
                _hide(slot)
                if age[slot] > HOLD_FRAMES:
                    _reset_slot(slot)

        # Camera privacy dot (red while another app uses the camera) and the
        # optional always-on status dot.  Only touch the canvas on a change.
        dots_key = (CI_ENABLED, CI_COLOR, DOT_ENABLED, DOT_COLOR, _cam_state)
        if dots_key != last_dots:
            last_dots = dots_key
            ci_state = "normal" if (CI_ENABLED and _cam_state == 2) else "hidden"
            dot_state = "normal" if DOT_ENABLED else "hidden"
            for a in priv:
                c.itemconfigure(a, fill=CI_COLOR, state=ci_state)
            for a in stat:
                c.itemconfigure(a, fill=DOT_COLOR, state=dot_state)

        root.after(poll_interval, poll)

    root.after(poll_interval, poll)
    root.mainloop()


def start() -> None:
    global _started, _stop
    if not _TK_OK:
        return
    with _lock:
        if _started:
            return
        _started = True
        _stop = False
    show_cursor()   # recover if a previous run crashed while the arrow was hidden
    threading.Thread(target=_run, daemon=True).start()
