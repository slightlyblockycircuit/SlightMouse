"""Closed fist detector: right hand scrolls, left hand changes volume."""

from Gestures.GenericGesture import Gesture


class FistGesture(Gesture):
    """Matches when all four fingers are curled on the selected hand."""

    def match(self, bent_fingers, handedness) -> bool:
        return handedness == self.hand and len(bent_fingers) == 4
