"""Persistent user settings for SlightMouse.

Everything lives in one JSON file, stored beside the program (like a normal
installed app) so an update replaces the code but keeps the same settings:

    <program folder>\\config.json

Existing settings from the old %LOCALAPPDATA%\\SlightMouse\\config.json are
migrated automatically on first run.  A fallback to LOCALAPPDATA is used only
if the program folder is read-only.

The file is optional: missing or broken files fall back to DEFAULTS.  The tray
icon's Settings window edits a copy of this dict, and ``save()`` normalises and
writes it atomically.  ``SlightMouse.apply_config`` then pushes the non-visual
values (camera, detection, gestures) into the running pipeline while
``overlay`` picks up the visual ones.
"""

import copy
import json
import math
import os
import re
import sys
import threading

_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

DEFAULTS = {
    "theme": "system",                  # always "system"; kept for old files
    "primary_hand": "right",            # right | left
    "overlay": {
        "scale": 1.0,                   # 0.5 .. 2.0  (skeleton size)
        "color": "#00e6ff",             # skeleton colour
    },
    "camera_indicator": {
        "enabled": True,                # the "red dot" at the top
        "color": "#ff3b30",
    },
    "status_dot": {
        "enabled": False,               # always-on dot while running
        "color": "#00c853",
    },
    "detection_confidence": 0.60,       # 0.30 .. 0.90
    "gpu_delegate": True,              # run MediaPipe on the GPU when available
    "mp_threads": 0,                   # 0 = auto; else MediaPipe CPU thread count
    "camera_quality": 1.00,             # fraction of the camera's native resolution
    "fps_limit": 0.0,                   # 0 = run the camera at its maximum
    "start_delay": 2.0,                 # 0 .. 10 s before a recording starts
    "sleep_after": 3.0,                 # no-hand delay before sleeping; 0 = never
    "sleep_probe_fps": 2.0,             # frames checked per second while asleep
    "clap_sensitivity": "loose",        # strict | normal | loose
    "gestures": {
        "disabled": [],                 # built-in ids that are turned off
        "custom": [],                   # [{hand, gesture, action:{type,value}}]
    },
}

# id -> label shown in the Settings window.  "palm"/cursor movement is not
# listed on purpose: disabling it would leave no cursor control at all.
BUILTIN_GESTURES = [
    ("scroll", "Right fist — scroll"),
    ("volume", "Left fist — volume / brightness"),
    ("alt_tab", "Right ring — Alt+Tab"),
    ("ctrl_tab", "Left ring — Ctrl+Tab"),
    ("left_click", "Pinch index — left click"),
    ("right_click", "Pinch middle — right click"),
    ("middle_click", "Pinch index+middle — middle click"),
    ("fullscreen", "V pose — fullscreen"),
    ("snap", "Left snap — toggle skeleton"),
    ("clap", "Single clap — media play / pause"),
]

# id -> label for the custom-gesture builder.
CUSTOM_PATTERNS = [
    ("fist", "Fist"),
    ("palm", "Open palm"),
    ("peace", "Peace / V"),
    ("ring", "Ring finger"),
    ("pinch_index", "Pinch index"),
    ("pinch_middle", "Pinch middle"),
    ("pinch_ring", "Pinch ring"),
    ("snap", "Finger snap"),
]

ACTION_TYPES = [
    ("url", "Open website"),
    ("path", "Open app / file / folder"),
    ("hotkey", "Send shortcut (e.g. ctrl+shift+s)"),
    ("command", "Run command"),
]

AMOLED = {
    "bg": "#000000",
    "panel": "#0a0a0a",
    "card": "#121212",
    "fg": "#f2f2f2",
    "muted": "#8b8b8b",
    "accent": "#00e6ff",
    "border": "#1f1f1f",
    "trough": "#2b3238",
    "entry": "#0d0d0d",
    "hover": "#1c1c1c",
    "sel": "#003b44",
    "danger": "#ff453a",
}

LIGHT = {
    "bg": "#ffffff",
    "panel": "#f5f6f8",
    "card": "#ffffff",
    "fg": "#111111",
    "muted": "#5f6368",
    "accent": "#0a84ff",
    "border": "#d9dde3",
    "trough": "#c7d2dd",
    "entry": "#ffffff",
    "hover": "#e9edf2",
    "sel": "#cfe6ff",
    "danger": "#d70015",
}

_lock = threading.Lock()
_cfg = None


def program_dir() -> str:
    """Folder the app is installed in (where config.json now lives)."""
    try:
        if getattr(sys, "frozen", False):
            return os.path.dirname(sys.executable)
    except Exception:
        pass
    return os.path.dirname(os.path.abspath(__file__))


def _legacy_config_path() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "SlightMouse", "config.json")


def config_dir() -> str:
    # Prefer the program folder. If it is read-only (e.g. installed under
    # Program Files without admin), fall back to the per-user folder.
    d = program_dir()
    try:
        probe = os.path.join(d, ".slightmouse_write_test")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("")
        os.remove(probe)
        return d
    except Exception:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        d = os.path.join(base, "SlightMouse")
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            pass
        return d


def config_path() -> str:
    path = os.path.join(config_dir(), "config.json")
    # One-time migration from the old LOCALAPPDATA location.
    if not os.path.exists(path):
        old = _legacy_config_path()
        if os.path.exists(old):
            try:
                with open(old, "r", encoding="utf-8") as fh:
                    data = fh.read()
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(data)
            except Exception:
                pass
    return path


_SLEEP_OFF = {"off", "never", "disabled", "none", "no", "0"}
_SLEEP_UNITS = (
    r"(\d+(?:\.\d+)?)\s*(h|hr|hrs|hour|hours|m|min|mins|minute|minutes|"
    r"s|sec|secs|second|seconds)?"
)



def parse_duration(text) -> float:
    """'2 min 30 sec', '90s', '1:30', 'off' -> seconds (0 = disabled)."""
    if text is None:
        return 0.0
    value = str(text).strip().lower()
    if not value or value in _SLEEP_OFF:
        return 0.0
    clock = re.fullmatch(r"(\d+)\s*:\s*([0-5]?\d)", value)
    if clock:
        return min(3600.0, int(clock.group(1)) * 60 + int(clock.group(2)))
    total = 0.0
    for number, unit in re.findall(_SLEEP_UNITS, value):
        amount = float(number)
        unit = unit or "s"
        if unit.startswith("h"):
            total += amount * 3600.0
        elif unit.startswith("m"):
            total += amount * 60.0
        else:
            total += amount
    return min(3600.0, max(0.0, total))


def format_duration(seconds) -> str:
    value = int(round(float(seconds)))
    if value <= 0:
        return "off"
    hours, rest = divmod(value, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return "%d h %d min" % (hours, minutes) if minutes else "%d h" % hours
    if minutes:
        return "%d min %d sec" % (minutes, secs) if secs else "%d min" % minutes
    return "%d sec" % secs


def system_is_light() -> bool:
    """True when Windows is set to the light app theme."""
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        )
        try:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        finally:
            winreg.CloseKey(key)
        return bool(value)
    except Exception:
        return False


def palette(theme: str = None) -> dict:
    """Concrete colours, always following the Windows app theme.

    The old AMOLED/Light override was removed: SlightMouse now always matches
    Windows.  *theme* is accepted (and ignored) so old call sites keep working.
    """
    return dict(LIGHT if system_is_light() else AMOLED)


def _color(value, default: str) -> str:
    return value.lower() if isinstance(value, str) and _HEX.match(value) else default


def _num(value, low, high, default: float) -> float:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


def _bool(value, default: bool) -> bool:
    return bool(value) if isinstance(value, bool) else default


_MOTION_HANDS = ("right", "left")
_PINCH_NAMES = ("index", "middle", "ring")


def _hands_list(raw):
    """Unique physical hands from a recorder spec, at most two."""
    if not isinstance(raw, list):
        return []
    out = []
    for hand in raw:
        hand = str(hand).lower()
        if hand in _MOTION_HANDS and hand not in out:
            out.append(hand)
    return out[:2]


def _pose_map(raw, hands):
    """Validate {hand: {bent:[tips], pinch:[names]}} for the given hands."""
    out = {}
    if not isinstance(raw, dict):
        return out
    for hand in hands:
        pose = raw.get(hand)
        if not isinstance(pose, dict):
            continue
        bent = []
        for value in (pose.get("bent") or []):
            try:
                value = int(value)
            except (TypeError, ValueError):
                continue
            if value in (8, 12, 16, 20) and value not in bent:
                bent.append(value)
        pinch = []
        for value in (pose.get("pinch") or []):
            value = str(value).lower()
            if value in _PINCH_NAMES and value not in pinch:
                pinch.append(value)
        out[hand] = {"bent": sorted(bent), "pinch": sorted(pinch)}
    return out


def _path_map(raw, hands):
    """Validate the normalised trajectory {hand: [[x, y], ...]}."""
    out = {}
    if not isinstance(raw, dict):
        return out
    for hand in hands:
        points = raw.get(hand)
        if not isinstance(points, list):
            continue
        clean = []
        for point in points[:64]:
            if not isinstance(point, (list, tuple)) or len(point) < 2:
                continue
            try:
                x = float(point[0])
                y = float(point[1])
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(x) and math.isfinite(y)):
                continue
            if not (-12.0 <= x <= 12.0 and -12.0 <= y <= 12.0):
                continue
            clean.append([round(x, 4), round(y, 4)])
        if len(clean) >= 8:
            out[hand] = clean
    return out


def normalize(raw) -> dict:
    """Return a valid, complete settings dict built from *raw*."""
    out = copy.deepcopy(DEFAULTS)
    if not isinstance(raw, dict):
        return out

    theme = raw.get("theme")
    # Appearance is no longer configurable: always follow Windows.
    out["theme"] = "system"

    hand = str(raw.get("primary_hand", "")).lower()
    if hand in ("right", "left"):
        out["primary_hand"] = hand

    ov = raw.get("overlay")
    if isinstance(ov, dict):
        out["overlay"]["scale"] = round(_num(ov.get("scale"), 0.5, 2.0, 1.0), 2)
        out["overlay"]["color"] = _color(ov.get("color"), DEFAULTS["overlay"]["color"])

    ci = raw.get("camera_indicator")
    if isinstance(ci, dict):
        out["camera_indicator"]["enabled"] = _bool(
            ci.get("enabled"), DEFAULTS["camera_indicator"]["enabled"])
        out["camera_indicator"]["color"] = _color(
            ci.get("color"), DEFAULTS["camera_indicator"]["color"])

    sd = raw.get("status_dot")
    if isinstance(sd, dict):
        out["status_dot"]["enabled"] = _bool(
            sd.get("enabled"), DEFAULTS["status_dot"]["enabled"])
        out["status_dot"]["color"] = _color(
            sd.get("color"), DEFAULTS["status_dot"]["color"])

    out["detection_confidence"] = round(
        _num(raw.get("detection_confidence"), 0.30, 0.90, 0.60), 2)
    out["gpu_delegate"] = _bool(
        raw.get("gpu_delegate"), DEFAULTS["gpu_delegate"])
    out["mp_threads"] = int(round(_num(
        raw.get("mp_threads"), 0, max(1, os.cpu_count() or 1), 0)))
    out["camera_quality"] = round(
        _num(raw.get("camera_quality"), 0.01, 1.00, 1.00), 3)
    out["fps_limit"] = round(_num(raw.get("fps_limit"), 0.0, 240.0, 0.0), 1)
    out["start_delay"] = round(_num(raw.get("start_delay"), 0.0, 10.0, 2.0), 1)
    sleep = raw.get("sleep_after")
    out["sleep_after"] = round(
        _num(parse_duration(sleep) if isinstance(sleep, str) else sleep,
             0.0, 3600.0, 3.0), 1)
    out["sleep_probe_fps"] = round(
        _num(raw.get("sleep_probe_fps"), 1.0, 240.0, 2.0), 1)
    clap = str(raw.get("clap_sensitivity", "")).lower()
    out["clap_sensitivity"] = (
        clap if clap in ("strict", "normal", "loose") else "loose")

    g = raw.get("gestures")
    if isinstance(g, dict):
        known = {key for key, _ in BUILTIN_GESTURES}
        disabled = g.get("disabled")
        if isinstance(disabled, list):
            out["gestures"]["disabled"] = sorted(
                {str(x) for x in disabled if str(x) in known})

        patterns = {key for key, _ in CUSTOM_PATTERNS}
        actions = {key for key, _ in ACTION_TYPES}
        custom = []
        for item in (g.get("custom") or [])[:40]:
            if not isinstance(item, dict):
                continue
            act = item.get("action")
            if not isinstance(act, dict):
                continue
            atype = str(act.get("type", "")).lower()
            value = str(act.get("value", ""))[:2000].strip()
            if atype not in actions or not value:
                continue
            action = {"type": atype, "value": value}

            kind = str(item.get("kind", "static")).lower()
            if kind in ("pose", "motion"):
                hands = _hands_list(item.get("hands"))
                if not hands:
                    continue
                pose = _pose_map(item.get("pose"), hands)
                if set(pose) != set(hands):
                    continue
                name = str(item.get("name", "")).strip()[:60] or "Gesture"
                if kind == "pose":
                    custom.append({
                        "kind": "pose", "name": name, "hands": hands,
                        "pose": pose,
                        "hold": round(_num(item.get("hold"), 0.30, 2.00, 0.60), 2),
                        "action": action,
                    })
                else:
                    path = _path_map(item.get("path"), hands)
                    if set(path) != set(hands):
                        continue
                    raw_lengths = item.get("length")
                    if not isinstance(raw_lengths, dict):
                        raw_lengths = {}
                    lengths = {
                        hand: round(_num(raw_lengths.get(hand), 0.0, 20.0, 0.0), 4)
                        for hand in hands
                    }
                    custom.append({
                        "kind": "motion", "name": name, "hands": hands,
                        "pose": pose, "path": path, "length": lengths,
                        "duration": round(
                            _num(item.get("duration"), 0.20, 5.00, 1.00), 2),
                        "tolerance": round(
                            _num(item.get("tolerance"), 0.08, 0.60, 0.28), 2),
                        "action": action,
                    })
                continue

            pattern = str(item.get("gesture", "")).lower()
            hand = str(item.get("hand", "")).lower()
            if pattern not in patterns or hand not in ("right", "left"):
                continue
            custom.append({"hand": hand, "gesture": pattern, "action": action})
        out["gestures"]["custom"] = custom

    return out


def _read_file() -> dict:
    try:
        with open(config_path(), "r", encoding="utf-8") as fh:
            return normalize(json.load(fh))
    except Exception:
        return copy.deepcopy(DEFAULTS)


def load(force: bool = False) -> dict:
    """Load settings once and cache them."""
    global _cfg
    with _lock:
        if _cfg is None or force:
            _cfg = _read_file()
        return _cfg


def get() -> dict:
    return load()


def set_current(cfg) -> dict:
    """Replace the in-memory settings (no disk write)."""
    global _cfg
    normalized = normalize(cfg)
    with _lock:
        _cfg = normalized
    return normalized


def save(cfg) -> dict:
    """Normalise, cache and write the settings atomically."""
    normalized = set_current(cfg)
    try:
        os.makedirs(config_dir(), exist_ok=True)
        path = config_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(normalized, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception:
        pass
    return normalized
