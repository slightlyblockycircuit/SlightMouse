"""mediapipe import + a legacy-style ``solutions.hands`` compatibility shim.

mediapipe 1.x — the only line that ships wheels for recent Python — contains
only the new Tasks API and no longer has ``mediapipe.python.solutions``.
SlightMouse was written against the classic interface:

    hands = mp.solutions.hands.Hands(max_num_hands=..., ...)
    results = hands.process(frame_rgb)          # RGB numpy frame
    results.multi_hand_landmarks[i].landmark[k].x/.y/.z
    results.multi_handedness[i].classification[0].label

This module rebuilds exactly that surface on top of ``HandLandmarker`` running
in VIDEO mode (tracking across frames, like the old default), so no other file
needed to change.  The hand-landmark model file lives at
``assets/hand_landmarker.task``.
"""

import os
import time

import mediapipe as _mp
from mediapipe.tasks import python as _mp_python
from mediapipe.tasks.python import vision as _vision

# lite (model_complexity=0) was never published for the Tasks API, so the
# float16 hand landmarker is used for any complexity setting.
_MODEL = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      "assets", "hand_landmarker.task")


class _Classification:
    __slots__ = ("label",)

    def __init__(self, label):
        self.label = label


class _HandednessEntry:
    """Mirrors the legacy .classification[0].label structure."""

    def __init__(self, label):
        self.classification = [_Classification(label)]


class _LandmarkList:
    __slots__ = ("landmark",)

    def __init__(self, landmarks):
        self.landmark = landmarks          # NormalizedLandmark: .x .y .z


class _Result:
    """Mirrors the legacy process() result fields."""

    def __init__(self, hand_landmarks, handedness):
        self.multi_hand_landmarks = hand_landmarks or None
        self.multi_handedness = handedness or None


class _Hands:
    """Legacy-compatible wrapper around vision.HandLandmarker."""

    def __init__(self, max_num_hands=2, model_complexity=0,
                 min_detection_confidence=0.5, min_tracking_confidence=0.5,
                 gpu=False, threads=0, **_ignored):
        common = dict(
            running_mode=_vision.RunningMode.VIDEO,
            num_hands=max_num_hands,
            min_hand_detection_confidence=min_detection_confidence,
            min_tracking_confidence=min_tracking_confidence,
        )
        # 0 keeps MediaPipe's own default; a positive value caps XNNPACK's
        # worker threads (useful to leave CPU headroom for other apps).
        extra = {"cpu_num_threads": int(threads)} if int(threads) > 0 else {}
        self._landmarker = None
        if gpu:
            # GPU is a best-effort delegate: any driver/library problem falls
            # back to CPU below so the app never fails to start.
            try:
                options = _vision.HandLandmarkerOptions(
                    base_options=_mp_python.BaseOptions(
                        model_asset_path=_MODEL,
                        delegate=_mp_python.BaseOptions.Delegate.GPU,
                        **extra),
                    **common)
                self._landmarker = _vision.HandLandmarker.create_from_options(options)
            except Exception:
                self._landmarker = None
        if self._landmarker is None:
            options = _vision.HandLandmarkerOptions(
                base_options=_mp_python.BaseOptions(
                    model_asset_path=_MODEL, **extra),
                **common)
            self._landmarker = _vision.HandLandmarker.create_from_options(options)
        self._last_ts = -1

    def process(self, frame_rgb):
        image = _mp.Image(image_format=_mp.ImageFormat.SRGB, data=frame_rgb)
        ts = int(time.monotonic() * 1000)
        if ts <= self._last_ts:            # VIDEO mode needs strictly increasing
            ts = self._last_ts + 1
        self._last_ts = ts

        result = self._landmarker.detect_for_video(image, ts)
        hand_landmarks = [_LandmarkList(lms) for lms in result.hand_landmarks]
        # MediaPipe Tasks reports the SUBJECT's actual hand (Left/Right), while
        # the legacy solutions API assumed a mirrored (selfie) image and
        # reported the opposite.  SlightMouse's flip_handedness() was built
        # for the legacy output, so swap here to keep behaviour identical.
        def _legacy(label):
            return "Left" if label == "Right" else "Right"

        handedness = [_HandednessEntry(_legacy(cats[0].category_name))
                      for cats in result.handedness]
        return _Result(hand_landmarks, handedness)

    def close(self):
        try:
            self._landmarker.close()
        except Exception:
            pass


class _Solutions:
    pass


solutions = _Solutions()


class _HandsModule:
    Hands = _Hands


solutions.hands = _HandsModule()
