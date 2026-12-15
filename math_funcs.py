"""Small numeric helpers: a smoothing filter and the palm-facing test."""

import math
import time


class OneEuroFilter:
    """One Euro filter for a single scalar signal.

    Slow signals are smoothed heavily; fast movement lowers the smoothing so
    the output tracks the hand without lagging.  The algorithm is the One Euro
    filter described by Casiez, Roussel and Vogel, implemented here from
    scratch for SlightMouse's landmark streams.
    """

    def __init__(self, min_cutoff=1, beta=0.015, d_cutoff=1.0):
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff
        self._d_tau = 1.0 / (2 * math.pi * self.d_cutoff)
        self._value = None
        self._slope = 0.0
        self._stamp = None

    @staticmethod
    def _weight(cutoff, elapsed):
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / elapsed)

    def filter(self, value, timestamp):
        if self._stamp is None:
            self._stamp, self._value = timestamp, value
            return value

        elapsed = timestamp - self._stamp
        if elapsed <= 0:
            return value

        raw_slope = (value - self._value) / elapsed
        slope_weight = 1.0 / (1.0 + self._d_tau / elapsed)
        smooth_slope = (slope_weight * raw_slope
                        + (1 - slope_weight) * self._slope)

        cutoff = self.min_cutoff + self.beta * abs(smooth_slope)
        weight = self._weight(cutoff, elapsed)
        result = weight * value + (1 - weight) * self._value

        self._value = result
        self._slope = smooth_slope
        self._stamp = timestamp
        return result

    def reset(self):
        self._value = None
        self._slope = 0.0
        self._stamp = None


# ── Palm-facing check ─────────────────────────────────────────────────────────
# MediaPipe's depth channel is noisy, so a single angle sample makes the gate
# flicker when a hand sits near the limit.  Each role instead keeps a smoothed
# angle and only switches state past one of two limits (ENTER to accept,
# EXIT to reject).  That hysteresis keeps the cursor from freezing.
_ACCEPT_DEG = 55.0
_REJECT_DEG = 70.0
_ANGLE_EMA = 0.45
_STATE_TTL = 0.5
_MIN_HAND_SPAN = 0.03

# role -> [smoothed angle, accepted flag, last update (monotonic clock)]
_facing = {}


def reset_facing(hand: str = None) -> None:
    """Forget the remembered facing state for one hand, or for both."""
    if hand is None:
        _facing.clear()
    else:
        _facing.pop(hand, None)


def _xyz(landmarks, index):
    point = landmarks.landmark[index]
    return point.x, point.y, point.z


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _raw_angle_deg(hand_landmarks, hand: str):
    """Angle between the palm's normal and the camera, or None if unusable."""
    wrist = _xyz(hand_landmarks, 0)
    middle = _xyz(hand_landmarks, 9)
    pinky = _xyz(hand_landmarks, 17)

    span_x, span_y = middle[0] - wrist[0], middle[1] - wrist[1]
    if (span_x * span_x + span_y * span_y) ** 0.5 < _MIN_HAND_SPAN:
        return None  # too small in frame — likely incidental background motion

    normal = _cross(
        (middle[0] - wrist[0], middle[1] - wrist[1], middle[2] - wrist[2]),
        (pinky[0] - wrist[0], pinky[1] - wrist[1], pinky[2] - wrist[2]))

    length = math.sqrt(sum(component * component for component in normal))
    if length == 0:
        return None

    facing = -normal[2] / length  # dot with the camera-facing axis (0, 0, -1)
    facing = max(-1.0, min(1.0, facing))
    degrees = math.degrees(math.acos(facing))
    return 180.0 - degrees if hand == "Left" else degrees


def is_facing_camera(hand_landmarks, hand: str, max_angle_deg: float = None) -> bool:
    """Whether a hand is turned toward the camera, with smoothing/hysteresis.

    Passing ``max_angle_deg`` uses that value (and a 15 degree exit margin) for
    compatibility with older callers; otherwise the tuned pair above is used.
    """
    now = time.monotonic()
    accept = _ACCEPT_DEG if max_angle_deg is None else float(max_angle_deg)
    reject = _REJECT_DEG if max_angle_deg is None else float(max_angle_deg) + 15.0

    state = _facing.get(hand)
    if state is None or now - state[2] > _STATE_TTL:
        state = [None, False, now]
        _facing[hand] = state

    angle = _raw_angle_deg(hand_landmarks, hand)
    state[2] = now
    if angle is None:
        state[1] = False
        return False

    if state[0] is None:
        state[0] = angle
    else:
        state[0] += (angle - state[0]) * _ANGLE_EMA

    smoothed = state[0]
    if state[1]:
        if smoothed > reject:
            state[1] = False
    elif smoothed < accept:
        state[1] = True
    return state[1]
