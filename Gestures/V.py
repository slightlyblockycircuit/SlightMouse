"""Two fingers up in a V shape (peace sign)."""

from Gestures.GenericGesture import Gesture


class VGesture(Gesture):
    """Held briefly on the right hand, it toggles full screen."""

    def match(self, bent_fingers, handedness) -> bool:
        if handedness != self.hand:
            return False
        curled = set(bent_fingers)
        return {16, 20} <= curled and curled.isdisjoint((8, 12))
