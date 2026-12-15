"""Custom gesture bindings: pattern matching plus the action they run.

A binding is a plain dict (stored in config.json):

    {"hand": "right", "gesture": "fist",
     "action": {"type": "url", "value": "https://youtube.com"}}

``CustomGesture`` is a normal Gesture, so it plugs into SlightMouse's existing
debounce / one-shot machinery unchanged.  Custom bindings are checked before
the built-in gestures.
"""

import math
import os
import re
import subprocess
import webbrowser
from collections import deque

from Gestures.GenericGesture import Gesture

_URL_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")

# Which physical hand the user chose as the cursor hand.  SlightMouse flips the
# role labels when this is "left", so custom bindings (which are written in
# physical left/right terms) have to flip the same way.
_PRIMARY = "right"


def set_primary_hand(hand: str) -> None:
    global _PRIMARY
    _PRIMARY = "left" if str(hand).lower() == "left" else "right"


def _role_for(physical: str) -> str:
    physical = "left" if physical == "left" else "right"
    if _PRIMARY == "left":
        physical = "right" if physical == "left" else "left"
    return "Right" if physical == "right" else "Left"


def physical_for_role(role: str) -> str:
    """Inverse of _role_for: the physical hand behind a controller role."""
    physical = "right" if str(role).startswith("R") else "left"
    if _PRIMARY == "left":
        physical = "right" if physical == "left" else "left"
    return physical


def _distance(a, b) -> float:
    return ((a.x - b.x) ** 2 + (a.y - b.y) ** 2 + (a.z - b.z) ** 2) ** 0.5


def _relative(lm, first: int, second: int) -> float:
    palm = _distance(lm.landmark[5], lm.landmark[9])
    if palm < 1e-6:
        return 99.0
    return _distance(lm.landmark[first], lm.landmark[second]) / palm


class _SnapState:
    """Edge detector for the finger-snap pattern (same rules as SnapGesture)."""

    CONTACT = 1.6
    CONTACT_WINDOW = 45

    def __init__(self):
        self.prev_middle_down = False
        self.contact_age = 10 ** 6


def match_pattern(pattern: str, bent, lm, state=None) -> bool:
    """Match one named pattern against bent-finger ids and landmarks."""
    if pattern == "fist":
        return len(bent) == 4
    if pattern == "palm":
        return len(bent) == 0
    if pattern == "peace":
        return (8 not in bent and 12 not in bent
                and 16 in bent and 20 in bent)
    if pattern == "ring":
        return (8 not in bent and 12 not in bent
                and 16 in bent and 20 not in bent)
    if pattern == "pinch_index":
        return _relative(lm, 4, 8) < 1.7
    if pattern == "pinch_middle":
        return _relative(lm, 4, 12) < 1.7
    if pattern == "pinch_ring":
        return _relative(lm, 4, 16) < 1.7
    if pattern == "snap":
        if state is None:
            return False
        index_up = 8 not in bent
        middle_down = 12 in bent
        if index_up and _relative(lm, 4, 12) < state.CONTACT:
            state.contact_age = 0
        else:
            state.contact_age += 1
        trigger = (index_up and middle_down and not state.prev_middle_down
                   and state.contact_age <= state.CONTACT_WINDOW)
        state.prev_middle_down = middle_down
        return trigger
    return False


_KEY_ALIASES = {
    "ctrl": "ctrl", "control": "ctrl",
    "alt": "alt", "shift": "shift",
    "win": "cmd", "meta": "cmd", "cmd": "cmd",
    "tab": "tab", "enter": "enter", "return": "enter",
    "esc": "esc", "escape": "esc", "space": "space",
    "backspace": "backspace", "delete": "delete", "del": "delete",
    "insert": "insert", "home": "home", "end": "end",
    "pageup": "page_up", "pgup": "page_up",
    "pagedown": "page_down", "pgdn": "page_down",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "capslock": "caps_lock", "printscreen": "print_screen",
    "play": "media_play_pause", "next": "media_next",
    "previous": "media_previous",
    "volumeup": "media_volume_up", "volumedown": "media_volume_down",
    "mute": "media_volume_mute",
}

_MODIFIERS = {"ctrl", "alt", "shift", "cmd"}


def _resolve_key(token: str, Key):
    token = token.strip().lower()
    if not token:
        return None
    name = _KEY_ALIASES.get(token)
    if name:
        return getattr(Key, name, None)
    if len(token) == 1:
        return token
    if re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", token):
        return getattr(Key, token, None)
    return getattr(Key, token, None)


def send_hotkey(spec: str) -> None:
    """Send e.g. 'ctrl+shift+s' through pynput."""
    from pynput.keyboard import Key
    import actions

    tokens = [t for t in spec.replace("+", " ").split() if t]
    mods, keys = [], []
    for token in tokens:
        key = _resolve_key(token, Key)
        if key is None:
            continue
        if key in (Key.ctrl, Key.alt, Key.shift, Key.cmd):
            mods.append(key)
        else:
            keys.append(key)
    if not keys:
        return

    kb = actions.kb
    for mod in mods:
        kb.press(mod)
    try:
        for key in keys:
            kb.press(key)
            kb.release(key)
    finally:
        for mod in reversed(mods):
            kb.release(mod)


def run_action(action) -> None:
    """Execute a stored action dict.  Never raises."""
    try:
        atype = str(action.get("type", "")).lower()
        value = str(action.get("value", "")).strip()
        if not value:
            return
        if atype == "url":
            if not _URL_SCHEME.match(value):
                value = "https://" + value
            webbrowser.open(value)
        elif atype == "path":
            os.startfile(os.path.expandvars(os.path.expanduser(value)))
        elif atype == "hotkey":
            send_hotkey(value)
        elif atype == "command":
            subprocess.Popen(value, shell=True,
                             creationflags=0x08000000)  # CREATE_NO_WINDOW
    except Exception:
        pass


class ClapDetector:
    """One clap: palms meet once (and separate) -> one-shot trigger."""

    # Loose is the default: hands need only come reasonably close, re-arm
    # early, and repeat claps are accepted quickly.
    # Class values mirror the loose preset for callers that just want defaults.
    CONTACT = 0.34
    RELEASE = 0.42
    REFRACTORY = 0.25

    PRESETS = {
        "strict": (0.18, 0.28, 0.45),
        "normal": (0.25, 0.35, 0.35),
        "loose": (0.34, 0.42, 0.25),
    }

    def __init__(self, sensitivity="loose"):
        self.configure(sensitivity)
        self.reset()

    def configure(self, sensitivity="loose"):
        self.contact, self.release, self.refractory = self.PRESETS.get(
            str(sensitivity).lower(), self.PRESETS["loose"])

    def reset(self):
        self._armed = True
        self._last = -1e9

    def update(self, now, left_landmarks, right_landmarks) -> bool:
        if left_landmarks is None or right_landmarks is None:
            self.reset()
            return False
        return self.update_points(now, palm_point(left_landmarks),
                                  palm_point(right_landmarks))

    def update_points(self, now, left_point, right_point) -> bool:
        """Same trigger, but from palm positions (used for the ghost track)."""
        lx, ly = left_point
        rx, ry = right_point
        distance = math.sqrt((lx - rx) ** 2 + (ly - ry) ** 2)
        fired = False
        if (self._armed and distance < self.contact
                and now - self._last >= self.refractory):
            self._last = now
            self._armed = False
            fired = True
        if distance > self.release:
            self._armed = True
        return fired


class CustomGesture(Gesture):
    """A configured pattern bound to an action, as a normal Gesture."""

    def __init__(self, spec: dict):
        self.spec = spec
        self.spec_hand = str(spec.get("hand", "right")).lower()
        super().__init__(False, self._fire, None, False,
                         _role_for(self.spec_hand))
        self.pattern = str(spec.get("gesture", "fist")).lower()
        self._snap = _SnapState() if self.pattern == "snap" else None
        # The snap exists for one frame only (edge trigger), so the controller
        # must not debounce it away like a held pose.
        self.one_shot = self.pattern == "snap"

    def _fire(self) -> None:
        run_action(self.spec.get("action") or {})

    def match(self, bent, hand_landmarks, handedness: str) -> bool:
        if handedness != _role_for(self.spec_hand):
            return False
        return match_pattern(self.pattern, bent, hand_landmarks, self._snap)


# ── recorded pose / motion gestures ──────────────────────────────────────────
# A recorded gesture stores a pose signature (curled fingers + active thumb
# pinches) and, for motion gestures, a normalised trajectory.  Translation and
# scale are removed when matching, so the same stroke works anywhere in the
# frame; rotation is deliberately *not* removed, so a left swipe and a right
# swipe stay different gestures.

PINCH_TIPS = (("index", 8), ("middle", 12), ("ring", 16))
PINCH_ON = 1.90      # recorded pinch must still be closer than this
PINCH_OFF = 1.45     # a non-pinch must stay farther than this
PATH_POINTS = 24

# Stroke detection, in normalised camera units per second.
MOVE_ON = 0.10
END_PAUSE = 0.22
MIN_STROKE_LEN = 0.08
MIN_STROKE_TIME = 0.15
PENDING_TTL = 1.20
STROKE_MAX = 4.0

_FINGER_LABEL = {8: "index", 12: "middle", 16: "ring", 20: "pinky"}


def palm_point(lm):
    """Stable hand position: mean of wrist and the four knuckles."""
    ids = (0, 5, 9, 13, 17)
    return (sum(lm.landmark[i].x for i in ids) / 5.0,
            sum(lm.landmark[i].y for i in ids) / 5.0)


def pinch_set(lm):
    return [name for name, tip in PINCH_TIPS if _relative(lm, 4, tip) < 1.7]


def pose_signature(bent, lm):
    return {"bent": sorted(int(x) for x in bent), "pinch": sorted(pinch_set(lm))}


def pose_matches(sig, bent, lm):
    """Match a stored pose against a live hand, with pinch hysteresis."""
    if set(int(x) for x in (sig.get("bent") or ())) != set(int(x) for x in bent):
        return False
    want = set(sig.get("pinch") or ())
    for name, tip in PINCH_TIPS:
        rel = _relative(lm, 4, tip)
        if name in want:
            if rel > PINCH_ON:
                return False
        elif rel < PINCH_OFF:
            return False
    return True


def pose_matches_sets(sig, bent, pinch):
    if set(int(x) for x in (sig.get("bent") or ())) != set(int(x) for x in bent):
        return False
    return set(sig.get("pinch") or ()) == set(pinch or ())


def describe_pose(sig):
    bent = set(sig.get("bent") or ())
    if len(bent) == 4:
        text = "fist"
    elif not bent:
        text = "open hand"
    else:
        text = ", ".join(_FINGER_LABEL.get(t, str(t)) + " bent" for t in sorted(bent))
    pinch = list(sig.get("pinch") or ())
    if pinch:
        text += " + " + ", ".join(name + " pinch" for name in pinch)
    return text


def resample_path(points, count=PATH_POINTS):
    """Resample a polyline to *count* points, evenly spaced by arc length."""
    if not points or len(points) < 2:
        return []
    clean = [points[0]]
    for point in points[1:]:
        if abs(point[0] - clean[-1][0]) + abs(point[1] - clean[-1][1]) > 1e-6:
            clean.append(point)
    if len(clean) < 2:
        return []
    dists = [0.0]
    total = 0.0
    for index in range(1, len(clean)):
        total += math.hypot(clean[index][0] - clean[index - 1][0],
                            clean[index][1] - clean[index - 1][1])
        dists.append(total)
    if total < 1e-6:
        return []
    out = []
    cursor = 1
    for step in range(count):
        target = total * step / (count - 1)
        while cursor < len(clean) - 1 and dists[cursor] < target:
            cursor += 1
        span = dists[cursor] - dists[cursor - 1]
        ratio = 0.0 if span < 1e-9 else (target - dists[cursor - 1]) / span
        out.append((clean[cursor - 1][0]
                    + (clean[cursor][0] - clean[cursor - 1][0]) * ratio,
                    clean[cursor - 1][1]
                    + (clean[cursor][1] - clean[cursor - 1][1]) * ratio))
    return out


def normalize_path(points):
    """Translate to the first point and scale to RMS radius 1.

    Returns (normalised_points, rms).  Empty when there is no usable path.
    """
    sampled = resample_path([(x, y) for x, y in points])
    if not sampled:
        return [], 0.0
    ox, oy = sampled[0]
    rel = [(x - ox, y - oy) for x, y in sampled]
    rms = math.sqrt(sum(x * x + y * y for x, y in rel) / len(rel))
    if rms < 1e-6:
        return [], 0.0
    return [(x / rms, y / rms) for x, y in rel], rms


def path_distance(first, second):
    if not first or len(first) != len(second):
        return 9.9
    return sum(math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2)
               for a, b in zip(first, second)) / len(first)


class _RoleState:
    __slots__ = ("hist", "stroke", "moving", "last_move", "pending")

    def __init__(self):
        self.hist = deque(maxlen=160)
        self.stroke = []
        self.moving = False
        self.last_move = 0.0
        self.pending = None


class GestureEngine:
    """Matches recorded pose and motion gestures for one or two hands.

    ``update(now, hands)`` is called once per processed camera frame with
    ``{role: (landmarks, bent_set)}``.  It returns ``(fired_specs, claimed)``:
    the specs whose action should run now, and the roles whose pose belongs to
    a recorded gesture (so built-in clicks/movement stay quiet while it runs).
    """

    def __init__(self, specs):
        specs = [s for s in (specs or []) if isinstance(s, dict)
                 and s.get("kind") in ("pose", "motion")]
        motion_keys = {self._pose_key(s) for s in specs if s.get("kind") == "motion"}
        self.specs = [s for s in specs
                      if not (s.get("kind") == "pose"
                              and self._pose_key(s) in motion_keys)]
        self._states = {"Right": _RoleState(), "Left": _RoleState()}
        self._cooldown = [0.0] * len(self.specs)
        self._pose_since = [None] * len(self.specs)
        self._pose_latch = [False] * len(self.specs)

    @staticmethod
    def _pose_key(spec):
        hands = tuple(spec.get("hands") or ())
        pose = spec.get("pose") or {}
        return (hands, tuple(
            (hand, tuple((pose.get(hand) or {}).get("bent") or ()),
             tuple((pose.get(hand) or {}).get("pinch") or ()))
            for hand in hands))

    @staticmethod
    def _roles(spec):
        return [(_role_for(hand), hand) for hand in (spec.get("hands") or ())]

    def _finalize(self, role, now):
        state = self._states[role]
        stroke = state.stroke
        state.stroke = []
        state.moving = False
        if len(stroke) < 5:
            return
        start, end = stroke[0][0], stroke[-1][0]
        if end - start < MIN_STROKE_TIME:
            return
        length = 0.0
        for index in range(1, len(stroke)):
            length += math.sqrt(
                (stroke[index][1] - stroke[index - 1][1]) ** 2
                + (stroke[index][2] - stroke[index - 1][2]) ** 2)
        if length < MIN_STROKE_LEN:
            return
        counts = {}
        for _t, _x, _y, bent, pinch in stroke:
            key = (tuple(sorted(bent)), tuple(sorted(pinch)))
            counts[key] = counts.get(key, 0) + 1
        (bent_key, pinch_key), hits = max(counts.items(), key=lambda kv: kv[1])
        if hits / float(len(stroke)) < 0.5:
            return
        state.pending = {
            "start": start, "end": end,
            "points": [(t, x, y) for t, x, y, _b, _p in stroke],
            "bent": set(bent_key), "pinch": set(pinch_key),
            "length": length,
        }

    def update(self, now, hands):
        """Backward-compatible entry: ``hands`` maps role -> (landmarks, bent)."""
        if not self.specs:
            return [], set()
        with_points = {
            role: (lm, bent) + palm_point(lm)
            for role, (lm, bent) in hands.items()
        }
        return self.update_with_points(now, with_points)

    def update_with_points(self, now, hands):
        """Same as update(), with palm points supplied by the caller."""
        if not self.specs:
            return [], set()

        present = {}
        for role, (lm, bent, x, y) in hands.items():
            present[role] = (lm, bent, x, y)
            state = self._states.get(role)
            if state is None:
                continue
            state.hist.append((now, x, y))
            speed = 0.0
            if len(state.hist) >= 2:
                t0, x0, y0 = state.hist[-2]
                t1, x1, y1 = state.hist[-1]
                dt = t1 - t0
                if dt > 1e-4:
                    speed = math.sqrt((x1 - x0) ** 2 + (y1 - y0) ** 2) / dt
            if speed >= MOVE_ON:
                if not state.moving:
                    state.moving = True
                    state.stroke = []
                state.stroke.append((now, x, y, bent, pinch_set(lm)))
                state.last_move = now
                if now - state.stroke[0][0] > STROKE_MAX:
                    self._finalize(role, now)
            elif state.moving:
                state.stroke.append((now, x, y, bent, pinch_set(lm)))
                if now - state.last_move >= END_PAUSE:
                    self._finalize(role, now)

        for role, state in self._states.items():
            if role not in present and state.moving:
                self._finalize(role, now)

        fired = []
        claimed = set()
        for index, spec in enumerate(self.specs):
            roles = self._roles(spec)
            if not roles:
                continue
            all_present = all(role in present for role, _hand in roles)
            pose_ok = all_present and all(
                pose_matches(spec["pose"][hand], present[role][1], present[role][0])
                for role, hand in roles)
            if pose_ok:
                claimed.update(role for role, _hand in roles)
            if now < self._cooldown[index]:
                continue

            if spec.get("kind") == "pose":
                if pose_ok:
                    if self._pose_since[index] is None:
                        self._pose_since[index] = now
                    if (not self._pose_latch[index]
                            and now - self._pose_since[index]
                            >= float(spec.get("hold", 0.6))):
                        fired.append(spec)
                        self._cooldown[index] = now + 1.0
                        self._pose_latch[index] = True
                else:
                    self._pose_since[index] = None
                    self._pose_latch[index] = False
                continue

            if not all_present:
                continue
            strokes = []
            usable = True
            for role, hand in roles:
                pending = self._states[role].pending
                if pending is None or now - pending["end"] > PENDING_TTL:
                    usable = False
                    break
                strokes.append((role, hand, pending))
            if not usable:
                continue
            ends = [pending["end"] for _r, _h, pending in strokes]
            if max(ends) - min(ends) > 0.8:
                continue
            if not all(pose_matches_sets(spec["pose"][hand], pending["bent"],
                                         pending["pinch"])
                       for _role, hand, pending in strokes):
                continue
            good = True
            for _role, hand, pending in strokes:
                normalised, _rms = normalize_path(
                    [(x, y) for _t, x, y in pending["points"]])
                if not normalised:
                    good = False
                    break
                if path_distance(normalised, spec["path"][hand]) > float(
                        spec.get("tolerance", 0.28)):
                    good = False
                    break
                wanted = float((spec.get("length") or {}).get(hand, 0.0))
                if wanted > 0.02:
                    ratio = pending["length"] / wanted
                    if ratio < 0.20 or ratio > 5.0:
                        good = False
                        break
            if good:
                fired.append(spec)
                self._cooldown[index] = now + 1.2
                for role, _hand, _pending in strokes:
                    self._states[role].pending = None

        return fired, claimed
