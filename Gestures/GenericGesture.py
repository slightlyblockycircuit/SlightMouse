"""Shared contract for the built-in hand-shape detectors.

A gesture answers two questions for the controller: does this hand currently
have my shape, and what callback should run when that shape is active or
released?  Frame capture, confidence filtering and cursor ownership live in
the controller, not here.
"""

from abc import ABC, abstractmethod
from math import sqrt


class Gesture(ABC):
    """A matcher with an optional start callback and release callback."""

    def __init__(self, is_continuous: bool,
                 action_func: callable,
                 drop_func: callable,
                 allow_mouse_mov: bool,
                 hand: str):
        self.is_continuous = is_continuous
        self.action_func = action_func
        self.drop_func = drop_func
        self.allow_mouse_movement = allow_mouse_mov
        self.hand = hand

    def __repr__(self):
        return type(self).__name__

    @abstractmethod
    def match(self, *args, **kwargs) -> bool:
        """Return True when the given hand data has this gesture's shape."""

    @staticmethod
    def distance_3d(point1, point2) -> float:
        """Euclidean distance between two 3-D MediaPipe landmarks."""
        return sqrt(sum((getattr(point1, axis) - getattr(point2, axis)) ** 2
                        for axis in ("x", "y", "z")))

    def pinch_ratio(self, hand_landmarks, tip: int) -> float:
        """Thumb-to-tip reach divided by the hand's own knuckle span."""
        lm = hand_landmarks.landmark
        return self.distance_3d(lm[4], lm[tip]) / self.distance_3d(lm[5], lm[9])

    @staticmethod
    def pointing_at_camera(hand_landmarks, threshold: float = 0.85) -> bool:
        """True when the hand's long axis is aimed down the camera axis.

        MediaPipe's z channel is roughly in the same unit as x/y, so a hand
        pointing at the lens has a 3D wrist->middle-knuckle length much larger
        than its 2D projection.  In that pose fingertips overlap the palm and
        the 2D fold test (tip below knuckle) reports everything as curled.
        """
        lm = hand_landmarks.landmark
        dx = lm[9].x - lm[0].x
        dy = lm[9].y - lm[0].y
        dz = lm[9].z - lm[0].z
        flat = (dx * dx + dy * dy) ** 0.5
        deep = (dx * dx + dy * dy + dz * dz) ** 0.5
        return deep > 1e-6 and (flat / deep) < threshold

    @staticmethod
    def curled_fingers_3d(hand_landmarks) -> set:
        """Which fingers are folded, measured in 3D (works when hand points
        at the camera, where the 2D y test in SlightMouse._bent_fingers fails).

        A fingertip curled toward the palm sits *closer to the wrist* than its
        neighbouring joint; an extended fingertip sits farther away.
        """
        lm = hand_landmarks.landmark
        wrist = lm[0]
        out = set()
        for tip, joint in ((8, 6), (12, 10), (16, 14), (20, 18)):
            d_tip = Gesture.distance_3d(wrist, lm[tip])
            d_joint = Gesture.distance_3d(wrist, lm[joint])
            if d_tip < d_joint * 1.02:
                out.add(tip)
        return out

    def pinch_allowed(self, hand_landmarks, pinched: int | tuple) -> bool:
        """Reject a 'hole' fist pointing at the camera.

        A genuine pinch brings the pinched finger(s) to the thumb.  A folded
        fist with a hole aimed at the lens has three or four fingers curled and
        foreshortening makes the thumb look close to several tips at once, so
        the plain distance test fires random left/right/middle clicks.  A real
        pinch with tucked fingers is still allowed as long as the hand is not
        aimed at the camera.
        """
        pinched = set((pinched,) if isinstance(pinched, int) else tuple(pinched))
        curled = self.curled_fingers_3d(hand_landmarks)
        if len(curled - pinched) <= 1:
            return True  # clear pinch shape: other fingers are extended
        return not self.pointing_at_camera(hand_landmarks)

    def action(self, *args, **kwargs) -> None:
        if self.action_func is not None:
            # A few callbacks (volume/brightness and scroll) work on the
            # previous + current landmarks; everything else is zero-arg.
            if getattr(self, "takes_landmarks", False):
                self.action_func(*args, **kwargs)
            else:
                self.action_func()

    def drop(self) -> None:
        if self.drop_func is not None:
            self.drop_func()
