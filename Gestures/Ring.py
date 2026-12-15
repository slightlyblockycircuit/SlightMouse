"""Only the ring finger curled — used for the two Tab shortcuts."""

from Gestures.GenericGesture import Gesture


class RingGesture(Gesture):
    """Right hand holds Alt+Tab, left hand holds Ctrl+Tab."""

    def match(self, bent_fingers, handedness) -> bool:
        if handedness != self.hand:
            return False
        curled = set(bent_fingers)
        return 16 in curled and curled.isdisjoint((8, 12, 20))
