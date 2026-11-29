"""Open hand with the thumb tucked across the palm (browser Back)."""

from Gestures.GenericGesture import Gesture


class ThumbInPalm(Gesture):
    """Matches an open hand whose thumb tip sits left of the middle knuckle."""

    def match(self, bent_fingers, hand_landmarks, handedness) -> bool:
        if handedness != self.hand or bent_fingers:
            return False
        lm = hand_landmarks.landmark
        return lm[4].x < lm[9].x
