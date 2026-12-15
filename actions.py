from pynput.keyboard import Controller as KeyboardController, Key
from pynput.mouse import Controller as MouseController, Button
from math_funcs import OneEuroFilter
import globals as g
import os
import threading
import time
import ctypes

IS_WINDOWS = os.name == "nt"

kb = KeyboardController()
mouse = MouseController()


def _tap(key):
    """Send a single press/release pair for one key."""
    kb.press(key)
    kb.release(key)


# Media players and a few browsers use 'f' rather than F11 for full screen.
_MEDIA_PLAYERS = {
    "vlc.exe", "mpv.exe", "mpc-hc.exe", "mpc-hc64.exe", "mpc-be.exe",
    "mpc-be64.exe", "potplayer.exe", "potplayermini.exe",
    "potplayermini64.exe", "wmplayer.exe",
}

_k32 = ctypes.windll.kernel32 if IS_WINDOWS else None
if _k32 is not None:
    _k32.OpenProcess.restype = ctypes.c_void_p
    _k32.CloseHandle.argtypes = [ctypes.c_void_p]


def _foreground_exe() -> str:
    """Image name (lower case) of the process owning the focused window."""
    if not IS_WINDOWS:
        return ""
    try:
        u = ctypes.windll.user32
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = ctypes.c_ulong()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = _k32.OpenProcess(0x1000, False, pid.value)   # QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_ulong(len(buf))
            if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return buf.value.rsplit("\\", 1)[-1].lower()
        finally:
            _k32.CloseHandle(h)
    except Exception:
        pass
    return ""


def _foreground_title() -> str:
    """Window title (lower case) of the focused window."""
    if not IS_WINDOWS:
        return ""
    try:
        u = ctypes.windll.user32
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            return ""
        buf = ctypes.create_unicode_buffer(1024)
        if u.GetWindowTextW(hwnd, buf, len(buf)):
            return buf.value.lower()
    except Exception:
        pass
    return ""

# OneEuro smoothing (reconnected). Tests showed cursor would stick
# when new_x = target_x was wired through and the filter stayed unused.
# min_cutoff = low-pass cutoff at rest; beta raises it with velocity.
filter_x = OneEuroFilter(min_cutoff=1.2, beta=0.08)
filter_y = OneEuroFilter(min_cutoff=1.2, beta=0.08)

click_lock = False
lock_time = 0

# Cursor deadzone: ignore sub-pixel-scale moves so the cursor sits perfectly
# still at rest (no micro-jitter) without adding any perceptible lag.
CURSOR_DEADZONE = 1.0    # pixels - skip sub-pixel wobble at rest
_last_cursor = None

# ── Absolute cursor mapping ───────────────────────────────────────────────────
# The hand's position maps directly to a screen position: put your hand
# somewhere and the cursor goes straight there (no relative dragging).  Only the
# inner region of the frame is used so you don't have to reach the frame edges.
CURSOR_LANDMARK = 9      # middle-finger MCP (stable, near the palm centre)
ABS_MARGIN_X    = 0.35   # bigger = more sensitive (edges reached with less travel)
ABS_MARGIN_Y    = 0.28   # bigger = more sensitive (edges reached with less travel)

# ── Distance-adaptive speed (cursor only) ─────────────────────────────────────
# The further your hand is from the camera, the smaller it looks, so the same
# physical movement shifts it less in the frame.  We measure the apparent hand
# size and boost the cursor gain when the hand looks small, so a few cm of real
# movement still drives the cursor across the screen at 0.5 m or 2 m away.
DIST_REF_SIZE  = 0.11    # wrist→middle-MCP size (normalised) at the reference distance
DIST_GAIN_MIN  = 1.0     # never slower than the normal speed
DIST_GAIN_MAX  = 6.0     # 2x more sensitive than original (was 3.0)


def _distance_gain(hand_landmarks) -> float:
    dx = hand_landmarks.landmark[9].x - hand_landmarks.landmark[0].x
    dy = hand_landmarks.landmark[9].y - hand_landmarks.landmark[0].y
    size = (dx * dx + dy * dy) ** 0.5
    if size < 1e-4:
        return 1.0
    gain = DIST_REF_SIZE / size
    if gain < DIST_GAIN_MIN:
        return DIST_GAIN_MIN
    if gain > DIST_GAIN_MAX:
        return DIST_GAIN_MAX
    return gain


# Cursor is written directly from the gesture loop (30 fps), filtered by the
# OneEuro pair above.  The old velocity-interpolation thread was disabled long
# ago and only added per-frame overhead, so it has been removed entirely.


def move_mouse(prev_hand_landmarks, hand_landmarks):
    global click_lock, _last_cursor

    if click_lock:
        if time.monotonic() - lock_time > 0.10:
            click_lock = False
        else:
            return

    lm = hand_landmarks.landmark[CURSOR_LANDMARK]

    # Camera image is not mirrored, so flip x for natural left/right control.
    nx = 1.0 - lm.x
    ny = lm.y

    nx = (nx - ABS_MARGIN_X) / (1.0 - 2.0 * ABS_MARGIN_X)
    ny = (ny - ABS_MARGIN_Y) / (1.0 - 2.0 * ABS_MARGIN_Y)
    nx = 0.0 if nx < 0.0 else (1.0 if nx > 1.0 else nx)
    ny = 0.0 if ny < 0.0 else (1.0 if ny > 1.0 else ny)

    # Boost sensitivity when the hand is far away (looks small in the frame).
    gain = _distance_gain(hand_landmarks)
    nx = 0.5 + (nx - 0.5) * gain
    ny = 0.5 + (ny - 0.5) * gain
    nx = 0.0 if nx < 0.0 else (1.0 if nx > 1.0 else nx)
    ny = 0.0 if ny < 0.0 else (1.0 if ny > 1.0 else ny)

    # Map the hand across the whole virtual desktop, so a secondary monitor is
    # reachable too (re-read every second, so hot-plugging is picked up).
    vx, vy, vw, vh = g.virtual_rect()
    target_x = vx + nx * (vw - 1)
    target_y = vy + ny * (vh - 1)

    # Monotonic clock: wall-clock jumps (NTP/DST) would corrupt the filter dt.
    t = time.monotonic()

    # Hand (re)appeared: snap the cursor straight to the new spot
    if not prev_hand_landmarks:
        filter_x.reset()
        filter_y.reset()
        _last_cursor = (target_x, target_y)
        try:
            mouse.position = (target_x, target_y)
        except Exception:
            pass
        return

    new_x = filter_x.filter(target_x, t)
    new_y = filter_y.filter(target_y, t)

    if CURSOR_DEADZONE > 0 and _last_cursor is not None:
        if (abs(new_x - _last_cursor[0]) < CURSOR_DEADZONE
                and abs(new_y - _last_cursor[1]) < CURSOR_DEADZONE):
            return

    _last_cursor = (new_x, new_y)
    try:
        mouse.position = (new_x, new_y)
    except Exception:
        pass



# ── Left fist: volume (up/down) + brightness (left/right) ────────────────────
# Sideways motion is ignored for volume and vertical motion for brightness, so
# the two never fight.
AXIS_EPS = 0.012            # vertical movement that counts as a volume step
VOL_MIN_GAP = 0.045         # seconds between two volume key events (rate limit)
_vol_last = 0.0

# Brightness is accumulated rather than stepped per frame: the hand has to
# travel a little before one step is written. This is what makes a slow
# horizontal slide work (a per-frame threshold was ignoring normal speeds).
BRIGHT_AXIS_EPS = 0.002     # minimum horizontal movement per frame
BRIGHT_DOMINANCE = 1.2      # horizontal must lead vertical by this much
BRIGHT_STEP = 3             # percent written per step
BRIGHT_GAIN = 90.0          # hand travel -> percent accumulation
BRIGHT_MIN_GAP = 0.04       # seconds between steps

_bright_acc = 0.0
_bright_last = 0.0
_bright_pending = 0
_bright_thread = None
_bright_lock = threading.Lock()
_bright_event = threading.Event()     # wakes the writer only when work exists


def set_volume(prev_hand_landmarks, hand_landmarks):
    global _vol_last
    if not prev_hand_landmarks:
        return
    cur = hand_landmarks.landmark[9]
    prev = prev_hand_landmarks.landmark[9]

    dy = cur.y - prev.y
    dx = cur.x - prev.x

    # Only vertical, dominant movement changes the volume (hand up = louder).
    if abs(dy) >= abs(dx) and abs(dy) >= AXIS_EPS:
        now = time.monotonic()
        if now - _vol_last < VOL_MIN_GAP:
            return
        _vol_last = now
        if dy < 0:
            __volume_up()
        else:
            __volume_down()


def set_brightness(prev_hand_landmarks, hand_landmarks):
    """Left fist slid sideways: hand to the right = brighter, left = dimmer."""
    global _bright_acc, _bright_last
    if not prev_hand_landmarks:
        _bright_acc = 0.0
        return
    cur = hand_landmarks.landmark[9]
    prev = prev_hand_landmarks.landmark[9]

    dx = cur.x - prev.x
    dy = cur.y - prev.y

    # Horizontal motion must clearly dominate, so a vertical swing never dims.
    if abs(dx) < abs(dy) * BRIGHT_DOMINANCE or abs(dx) < BRIGHT_AXIS_EPS:
        return

    # Camera image is not mirrored, so flip x: moving your hand right (real
    # world) decreases lm.x -> positive accumulator -> brighter.
    _bright_acc -= dx * BRIGHT_GAIN

    now = time.monotonic()
    if abs(_bright_acc) < BRIGHT_STEP or now - _bright_last < BRIGHT_MIN_GAP:
        return
    step = BRIGHT_STEP if _bright_acc > 0 else -BRIGHT_STEP
    _bright_acc = 0.0
    _bright_last = now
    _bright_request(step)


def _bright_request(step: int) -> None:
    """Queue a brightness step and make sure the writer thread is running."""
    global _bright_pending, _bright_thread
    with _bright_lock:
        _bright_pending += step
        _bright_event.set()
        if _bright_thread is not None:
            return
        _bright_thread = threading.Thread(target=_brightness_loop, daemon=True)
        _bright_thread.start()


def _brightness_loop() -> None:
    """Coalesce queued steps into one WMI write (~0.1 s each).

    The level is cached, so a slide does not pay for a read every time; a
    failed write drops the cache so the next step re-syncs with the hardware.
    """
    global _bright_pending
    try:
        import screen_brightness_control as sbc
    except Exception:
        sbc = None
    level = None
    while True:
        with _bright_lock:
            step = _bright_pending
            _bright_pending = 0
            # Clear while holding the same lock the producer uses, so a step
            # queued right now cannot be lost between read and wait().
            _bright_event.clear()
        if not step:
            # Block until a step is queued (no 50 Hz idle spin).
            _bright_event.wait(0.5)
            continue
        try:
            if sbc is None:
                raise RuntimeError("no brightness backend")
            method = "wmi" if IS_WINDOWS else None
            if level is None:
                vals = (sbc.get_brightness(method=method) if method
                        else sbc.get_brightness())
                level = int(vals[0]) if vals else 50
            level = max(0, min(100, level + step))
            if method:
                sbc.set_brightness(level, method=method)
            else:
                sbc.set_brightness(level)
        except Exception:
            level = None
            _send_brightness_key(step > 0)
        time.sleep(0.05)


def _send_brightness_key(up: bool) -> None:
    if not IS_WINDOWS:
        return
    VK_BRIGHTNESS_UP = 0x6F
    VK_BRIGHTNESS_DOWN = 0xAE
    vk = VK_BRIGHTNESS_UP if up else VK_BRIGHTNESS_DOWN
    try:
        u = ctypes.windll.user32
        u.keybd_event(vk, 0, 0, 0)
        u.keybd_event(vk, 0, 2, 0)          # KEYEVENTF_KEYUP
    except Exception:
        pass


def volume_and_brightness(prev_hand_landmarks, hand_landmarks):
    """Left-fist action: vertical axis = volume, horizontal axis = brightness."""
    set_volume(prev_hand_landmarks, hand_landmarks)
    set_brightness(prev_hand_landmarks, hand_landmarks)


def go_back():
    """Browser Back, sent as Alt+Left."""
    for key in (Key.alt, Key.left):
        kb.press(key)
    for key in (Key.alt, Key.left):
        kb.release(key)


def toggle_keyboard():
    """Toggle the Windows On-Screen Keyboard via Win+Ctrl+O (works around uiAccess elevation)."""
    try:
        kb.press(Key.cmd)
        kb.press(Key.ctrl)
        kb.press('o')
        kb.release('o')
        kb.release(Key.ctrl)
        kb.release(Key.cmd)
    except Exception:
        pass

def play_pause():
    """Toggle media playback with the dedicated media key."""
    _tap(Key.media_play_pause)


def __volume_up():
    """Step the system volume up with one media key press."""
    _tap(Key.media_volume_up)


def __volume_down():
    """Step the system volume down with one media key press."""
    _tap(Key.media_volume_down)


def mouse_down(but: Button):
    global click_lock, lock_time
    click_lock = True
    lock_time = time.monotonic()
    mouse.press(but)


def mouse_up(but: Button):
    mouse.release(but)


def release_all() -> None:
    """Release any synthetic mouse buttons / keys so nothing stays stuck down."""
    for but in (Button.left, Button.right, Button.middle):
        try:
            mouse.release(but)
        except Exception:
            pass
    for key in (Key.alt, Key.ctrl, Key.cmd, Key.shift, Key.tab):
        try:
            kb.release(key)
        except Exception:
            pass


def press_alt_tab():
    """Hold Alt and Tab to open the window switcher."""
    kb.press(Key.alt)
    kb.press(Key.tab)


def release_alt_tab():
    """Confirm the highlighted window, then let both modifiers go."""
    mouse.click(Button.left)
    for key in (Key.alt, Key.tab):
        kb.release(key)


def press_ctrl_tab():
    """Open the browser's next-tab switcher (Ctrl+Tab)."""
    kb.press(Key.ctrl)
    kb.press(Key.tab)
    kb.release(Key.tab)


def release_ctrl_tab():
    """Select the highlighted tab and release Ctrl."""
    mouse.click(Button.left)
    kb.release(Key.ctrl)


def fullscreen():
    """Toggle full screen with the media-player 'f' shortcut."""
    _tap('f')


def _is_fullscreen_allowed() -> bool:
    """
    Return True only when the foreground window is a known media player
    or a browser showing a YouTube page.
    """
    exe = _foreground_exe().lower()
    title = _foreground_title().lower()
    if exe in _MEDIA_PLAYERS:
        return True
    if "youtube" in title or "youtu.be" in title:
        return True
    browser = ("chrome", "edge", "firefox")
    if any(exe.startswith(p) for p in browser) and "youtube" in title:
        return True
    return False


# ── Smooth scrolling (right fist) ─────────────────────────────────────────────
# Rather than jumping a fixed number of wheel notches each frame, accumulate the
# hand's normalised motion and emit small fractional wheel deltas every frame.
# Apps sum these into a smooth glide instead of a steppy jump.
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
_u32 = ctypes.windll.user32 if IS_WINDOWS else None


def _wheel(delta, horizontal=False):
    """Emit a wheel step; pynput covers non-Windows desktops."""
    if _u32 is not None:
        event = MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL
        _u32.mouse_event(event, 0, 0, delta, 0)
    else:
        notches = int(delta / 120) or (1 if delta > 0 else -1)
        mouse.scroll(notches, 0) if horizontal else mouse.scroll(0, notches)

SCROLL_GAIN = 6400.0     # wheel-delta units per full-frame hand movement
SCROLL_EPS = 0.004       # ignore tiny noise
SCROLL_SMOOTH = 0.45     # EMA weight for the newest frame (lower = smoother)
SCROLL_MAX_STEP = 240    # units per wheel event (~2 notches), keeps bursts gentle
_scroll_acc_y = 0.0
_scroll_acc_x = 0.0
_scroll_vy = 0.0
_scroll_vx = 0.0


def scroll(prev_hand_landmarks, hand_landmarks):
    global _scroll_acc_y, _scroll_acc_x, _scroll_vy, _scroll_vx
    if not prev_hand_landmarks:
        _scroll_acc_y = _scroll_acc_x = 0.0
        _scroll_vy = _scroll_vx = 0.0
        return

    dy = hand_landmarks.landmark[9].y - prev_hand_landmarks.landmark[9].y
    dx = hand_landmarks.landmark[9].x - prev_hand_landmarks.landmark[9].x

    if abs(dy) < SCROLL_EPS:
        dy = 0.0
    if abs(dx) < SCROLL_EPS:
        dx = 0.0

    # Low-pass the per-frame motion: landmark noise no longer turns into a
    # jerky wheel, and the hand stopping decays to zero in a few frames.
    _scroll_vy += (dy - _scroll_vy) * SCROLL_SMOOTH
    _scroll_vx += (dx - _scroll_vx) * SCROLL_SMOOTH
    if abs(_scroll_vy) < SCROLL_EPS * 0.5:
        _scroll_vy = 0.0
    if abs(_scroll_vx) < SCROLL_EPS * 0.5:
        _scroll_vx = 0.0

    # Same direction as the original SlightMouse (hand down scrolls up).
    _scroll_acc_y += _scroll_vy * SCROLL_GAIN
    _scroll_acc_x += -_scroll_vx * SCROLL_GAIN

    # Clamp the reservoir as well as the emitted step.  Without this a fast
    # swipe could leave a large leftover that keeps the wheel turning after the
    # hand has already stopped.
    if _scroll_acc_y > SCROLL_MAX_STEP:
        _scroll_acc_y = SCROLL_MAX_STEP
    elif _scroll_acc_y < -SCROLL_MAX_STEP:
        _scroll_acc_y = -SCROLL_MAX_STEP
    if _scroll_acc_x > SCROLL_MAX_STEP:
        _scroll_acc_x = SCROLL_MAX_STEP
    elif _scroll_acc_x < -SCROLL_MAX_STEP:
        _scroll_acc_x = -SCROLL_MAX_STEP

    step_y = int(_scroll_acc_y)
    if step_y:
        step_y = max(-SCROLL_MAX_STEP, min(SCROLL_MAX_STEP, step_y))
        _wheel(step_y)
        _scroll_acc_y -= step_y

    step_x = int(_scroll_acc_x)
    if step_x:
        step_x = max(-SCROLL_MAX_STEP, min(SCROLL_MAX_STEP, step_x))
        _wheel(step_x, horizontal=True)
        _scroll_acc_x -= step_x

