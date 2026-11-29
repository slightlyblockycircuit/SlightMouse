"""Index and pinky out, middle and ring curled ("horns")."""

from Gestures.GenericGesture import Gesture


class HornsGesture(Gesture):
    """The pause gesture: while visible, other gestures are ignored."""

    def match(self, bent_fingers, handedness) -> bool:
        if handedness != self.hand:
            return False
        curled = set(bent_fingers)
        return {12, 16} <= curled and not ({8, 20} & curled)
