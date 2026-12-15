"""Relaxed open hand — the neutral pose that drives the cursor."""

from Gestures.GenericGesture import Gesture


class PalmGesture(Gesture):
    """Catch-all matcher; the controller uses this when nothing else fits."""

    @staticmethod
    def match() -> bool:
        return True
