"""Shared state for the gesture recorder and the live preview.

The controller thread feeds camera samples here while a recording is running;
the settings window polls :func:`get_preview` for the live picture and
:func:`snapshot` for the recording state.  Everything is guarded by one lock,
and every hook is a no-op unless a recorder window is actually open, so the
normal background app pays nothing for this module.

A recorded gesture is either:

* ``pose``   – a hand shape held for a moment, or
* ``motion`` – a hand shape plus a trajectory (a swipe / circle / stroke).

Trajectories are stored normalised (translated to the first point, scaled to
RMS radius 1), which is what makes the same stroke work at the bottom, top or
side of the frame.
"""

import math
import threading
import time

import custom_gestures as cg

_lock = threading.Lock()
_active = False            # a recorder window is open
_preview_requested = False  # a settings window with a live preview is open
_recording = False
_started_at = 0.0
_auto_stop_at = None
_samples = []
_frames = []           # (timestamp, jpeg bytes) 160x90 thumbnails for replay
_preview_source = None
_pending = 0           # frames still queued in the controller's recorder buffer

MAX_SAMPLES = 600      # ~20 s at 30 fps; the UI stops at 8 s anyway
MAX_FRAMES = 160       # ~16 s at 10 fps, a few hundred KB total


def set_preview_source(func):
    """Register ``SlightMouse.get_preview`` (safe from any thread)."""
    global _preview_source
    _preview_source = func


def get_preview():
    """Latest (frame_bgr, hands, seq) or None.  Called from the Tk thread."""
    func = _preview_source
    if func is None:
        return None
    try:
        return func()
    except Exception:
        return None


def set_active(flag):
    """Mark the recorder window open/closed (suppresses gestures + shows cursor)."""
    global _active
    with _lock:
        _active = bool(flag)
    if not flag:
        stop()


def set_preview_requested(flag):
    """Settings window opened/closed a live camera preview."""
    global _preview_requested
    with _lock:
        _preview_requested = bool(flag)


def is_active():
    return _active


def preview_wanted():
    return _active or _preview_requested


def is_recording():
    return _recording


def start(auto_stop_after=None):
    global _recording, _started_at, _samples, _auto_stop_at, _frames, _pending
    now = time.time()
    with _lock:
        _samples = []
        _frames = []
        _pending = 0
        _recording = True
        _started_at = now
        _auto_stop_at = (now + float(auto_stop_after)) if auto_stop_after else None


def stop():
    global _recording, _auto_stop_at
    with _lock:
        _recording = False
        _auto_stop_at = None


def reset():
    global _samples, _frames
    with _lock:
        _samples = []
        _frames = []


def set_pending(count):
    """Controller tells the UI how many captured frames are still queued."""
    global _pending
    _pending = max(0, int(count))


def pending_frames():
    return _pending


def feed(now, hands, frame_jpeg=None, force=False):
    """Controller thread: append one analysed frame.

    *hands* is ``[(role, landmarks, bent_set, pinch_list), ...]``.
    *frame_jpeg* is an optional tiny JPEG thumbnail for replay.
    *force* keeps draining frames captured just before the user pressed stop.
    """
    global _recording, _auto_stop_at
    if not _recording and not force:
        return
    frame = {"t": now, "hands": {}}
    for role, lm, bent, pinch in hands:
        try:
            x, y = cg.palm_point(lm)
        except Exception:
            continue
        frame["hands"][role] = {
            "x": float(x), "y": float(y),
            "bent": sorted(int(v) for v in bent),
            "pinch": sorted(str(v) for v in (pinch or ())),
        }
    with _lock:
        if not _recording and not force:
            return
        if len(_samples) < MAX_SAMPLES:
            _samples.append(frame)
        if frame_jpeg is not None and len(_frames) < MAX_FRAMES:
            _frames.append((now, frame_jpeg))
        if _auto_stop_at is not None and now >= _auto_stop_at:
            _recording = False
            _auto_stop_at = None


def _hand_counts(samples):
    counts = {"right": 0, "left": 0}
    for frame in samples:
        seen = {cg.physical_for_role(role) for role in frame["hands"]}
        for hand in seen:
            counts[hand] = counts.get(hand, 0) + 1
    return counts


def snapshot():
    with _lock:
        samples = list(_samples)
        recording = _recording
        elapsed = (time.time() - _started_at) if recording else 0.0
    return {
        "active": _active,
        "recording": recording,
        "frames": len(samples),
        "elapsed": elapsed,
        "hands": _hand_counts(samples),
    }


def samples_copy():
    with _lock:
        return list(_samples)


def frames_copy():
    with _lock:
        return list(_frames)


# ── turning a recording into a saved gesture ─────────────────────────────────

def _majority(entries):
    """Most common (bent, pinch) pair, and the fraction that agreed."""
    counts = {}
    for bent, pinch in entries:
        key = (tuple(sorted(bent)), tuple(sorted(pinch)))
        counts[key] = counts.get(key, 0) + 1
    if not counts:
        return None, 0.0
    key, hits = max(counts.items(), key=lambda kv: kv[1])
    return key, hits / float(len(entries))


def _motion_window(sequences):
    """Common (start, end) time window that contains the actual movement."""
    starts, ends = [], []
    for seq in sequences:
        if len(seq) < 2:
            continue
        first = last = None
        for index in range(1, len(seq)):
            t0, x0, y0 = seq[index - 1][0], seq[index - 1][1], seq[index - 1][2]
            t1, x1, y1 = seq[index][0], seq[index][1], seq[index][2]
            dt = t1 - t0
            if dt <= 1e-4:
                continue
            if math.hypot(x1 - x0, y1 - y0) / dt >= 0.08:
                if first is None:
                    first = index - 1
                last = index
        if first is not None:
            starts.append(seq[first][0])
            ends.append(seq[last][0])
    if not starts:
        return None
    return min(starts), max(ends)


def build_spec(samples, name, hands_mode, action, tolerance=0.28, hold=0.60):
    """Build a saveable pose/motion spec from recorded samples.

    Returns ``(spec, error)``; exactly one of them is set.
    """
    if not samples:
        return None, "Nothing was recorded. Press Space and make the gesture."

    frames = [frame for frame in samples if frame.get("hands")]
    if len(frames) < 3:
        return None, "No hand was detected. Move your hand into view."

    total = float(len(frames))
    counts = _hand_counts(frames)
    mode = str(hands_mode or "auto").lower()

    if mode == "both":
        hands = ["right", "left"]
        if min(counts.values()) < max(2, int(0.25 * total)):
            return None, "Both hands were not visible long enough."
    elif mode in ("right", "left"):
        hands = [mode]
        if counts.get(mode, 0) < max(2, int(0.25 * total)):
            return None, "That hand was not visible long enough."
    else:
        both_ok = (counts["right"] >= 0.60 * total
                   and counts["left"] >= 0.60 * total)
        if both_ok:
            hands = ["right", "left"]
        else:
            hand = "right" if counts["right"] >= counts["left"] else "left"
            if counts[hand] < max(2, int(0.35 * total)):
                return None, "No hand was visible long enough."
            hands = [hand]

    # Per-hand time series in physical-hand terms.
    sequences = {hand: [] for hand in hands}
    for frame in frames:
        for role, data in frame["hands"].items():
            hand = cg.physical_for_role(role)
            if hand in sequences:
                sequences[hand].append(
                    (frame["t"], data["x"], data["y"],
                     data["bent"], data["pinch"]))
    for hand in hands:
        sequences[hand].sort(key=lambda row: row[0])
        if len(sequences[hand]) < 3:
            return None, "The %s hand was not tracked long enough." % hand

    window = _motion_window([sequences[hand] for hand in hands])
    moving = False
    if window is not None:
        span = window[1] - window[0]
        if span >= 0.25:
            moving = True

    trimmed = {}
    if moving:
        for hand in hands:
            seq = [row for row in sequences[hand]
                   if window[0] - 0.05 <= row[0] <= window[1] + 0.05]
            if len(seq) < 3:
                return None, "Not enough samples while moving."
            trimmed[hand] = seq
    else:
        for hand in hands:
            trimmed[hand] = sequences[hand]

    # Pose: majority over the middle of the recording (or the whole hold).
    poses = {}
    for hand in hands:
        seq = trimmed[hand]
        if moving:
            lo = int(len(seq) * 0.20)
            hi = max(lo + 1, int(len(seq) * 0.80))
            pose_rows = seq[lo:hi]
        else:
            pose_rows = seq
        key, fraction = _majority([(row[3], row[4]) for row in pose_rows])
        if key is None or fraction < 0.5:
            return None, "The hand shape kept changing. Hold it steadier."
        poses[hand] = {"bent": list(key[0]), "pinch": list(key[1])}

    if moving:
        paths, lengths = {}, {}
        for hand in hands:
            points = [(row[1], row[2]) for row in trimmed[hand]]
            length = sum(math.hypot(points[i][0] - points[i - 1][0],
                                    points[i][1] - points[i - 1][1])
                         for i in range(1, len(points)))
            if length < cg.MIN_STROKE_LEN:
                return None, ("For a two-hand motion both hands have to move. "
                              "Hold still instead for a pose gesture.")
            normalised, _rms = cg.normalize_path(points)
            if not normalised:
                return None, "That motion was too small to learn."
            paths[hand] = [[round(x, 4), round(y, 4)] for x, y in normalised]
            lengths[hand] = round(length, 4)
        spec = {
            "kind": "motion",
            "name": (str(name).strip()[:60] or "Gesture"),
            "hands": hands,
            "pose": poses,
            "path": paths,
            "length": lengths,
            "duration": round(window[1] - window[0], 2),
            "tolerance": round(float(tolerance), 2),
            "action": dict(action),
        }
        return spec, None

    spec = {
        "kind": "pose",
        "name": (str(name).strip()[:60] or "Gesture"),
        "hands": hands,
        "pose": poses,
        "hold": round(float(hold), 2),
        "action": dict(action),
    }
    return spec, None
