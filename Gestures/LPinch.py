"""Thumb touching the index finger — primary mouse button."""

from Gestures.GenericGesture import Gesture

PINCH_RATIO = 1.7


class LPinchGesture(Gesture):
    """A pinch that can be held down for dragging."""

    def match(self, hand_landmarks, handedness) -> bool:
        return (handedness == self.hand
                and self.pinch_ratio(hand_landmarks, 8) < PINCH_RATIO
                and self.pinch_allowed(hand_landmarks, 8))
