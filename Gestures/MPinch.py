from Gestures.GenericGesture import Gesture


class MPinchGesture(Gesture):
    """Thumb pinching index AND middle tips at the same time.

    The single-finger pinches are thumb+index (left click) and thumb+middle
    (right click); this one needs both at once, so it is checked before them.
    """

    def __init__(self, is_continuous: bool, action_func: callable,
                 drop_func: callable, allow_mouse_mov: bool, hand: str):
        super().__init__(is_continuous, action_func, drop_func,
                         allow_mouse_mov, hand)

    def match(self, hand_landmarks, handedness: str) -> bool:
        if handedness != self.hand:
            return False
        thumb_tip = hand_landmarks.landmark[4]
        index_tip = hand_landmarks.landmark[8]
        middle_tip = hand_landmarks.landmark[12]

        palm = self.distance_3d(hand_landmarks.landmark[5],
                                hand_landmarks.landmark[9])
        if palm < 1e-6:
            return False

        # More forgiving so all three pinching together actually triggers middle click
        index_d = self.distance_3d(thumb_tip, index_tip) / palm
        middle_d = self.distance_3d(thumb_tip, middle_tip) / palm
        # Easier to trigger - more lenient
        return (index_d < 1.6 and middle_d < 1.6
                and self.pinch_allowed(hand_landmarks, (8, 12)))
