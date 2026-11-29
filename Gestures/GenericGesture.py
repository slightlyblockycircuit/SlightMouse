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

    def action(self, *args, **kwargs) -> None:
        if self.action_func is not None:
            self.action_func()

    def drop(self) -> None:
        if self.drop_func is not None:
            self.drop_func()
