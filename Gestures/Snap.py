from Gestures.GenericGesture import Gesture


class SnapGesture(Gesture):
    """Finger-snap on the left hand: thumb and middle finger come together, then
    the middle finger flicks down while the index stays up.

    The middle-down edge alone also occurs while closing a fist, so the trigger
    is gated on a recent thumb<->middle fingertip contact (which a fist never
    produces).  One-shot.
    """

    CONTACT = 1.6        # thumb-tip <-> middle-tip distance (normalised) = touching
    CONTACT_WINDOW = 45  # frames the contact stays valid for the flick (~1s)

    def __init__(self, is_continuous: bool, action_func: callable,
                 drop_func: callable, allow_mouse_mov: bool, hand: str):
        super().__init__(is_continuous, action_func, drop_func,
                         allow_mouse_mov, hand)
        self._prev_middle_down = False
        self._contact_age = 10 ** 6

    def _rel_thumb_middle(self, lm) -> float:
        base = self.distance_3d(lm.landmark[5], lm.landmark[9])
        if base < 1e-6:
            return 99.0
        return self.distance_3d(lm.landmark[4], lm.landmark[12]) / base

    def match(self, bent_fingers, hand_landmarks, handedness: str) -> bool:
        if handedness != self.hand:
            return False
        index_up = 8 not in bent_fingers
        middle_down = 12 in bent_fingers

        if index_up and self._rel_thumb_middle(hand_landmarks) < self.CONTACT:
            self._contact_age = 0
        else:
            self._contact_age += 1

        trigger = (index_up and middle_down and not self._prev_middle_down
                   and self._contact_age <= self.CONTACT_WINDOW)
        self._prev_middle_down = middle_down
        return trigger
