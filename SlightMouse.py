import ctypes
try:
    ctypes.windll.kernel32.SetProcessDescriptionW("SlightMouse")
except Exception:
    pass
import os
import ctypes
import math
import threading
import time
from collections import deque

try:
    ctypes.windll.kernel32.SetProcessTitleW("SlightMouse")
except Exception:
    pass

import cv2
import mp_fast as mp
from globals import FINGER_TIPS

cv2.setNumThreads(1)   # OpenCV only does a colour convert here; threads cost stack memory

import actions
import camwatch
import config as cfgmod
import gesture_recorder as rec
import camera_caps
import overlay
from custom_gestures import (ClapDetector, CustomGesture, GestureEngine,
                             palm_point, pinch_set, run_action,
                             set_primary_hand)
from Gestures.Fist import FistGesture
from Gestures.GenericGesture import Gesture
from Gestures.LPinch import LPinchGesture
from Gestures.MPinch import MPinchGesture
from Gestures.Palm import PalmGesture
from Gestures.RPinch import RPinchGesture
from Gestures.Ring import RingGesture
from Gestures.Snap import SnapGesture
from Gestures.V import VGesture
from math_funcs import is_facing_camera, reset_facing




class Container:
    """Two per-hand slots for the last gesture and landmark set."""

    def __init__(self):
        self._by_role = {"Left": None, "Right": None}

    @staticmethod
    def _role(hand):
        return "Right" if str(hand).startswith("R") else "Left"

    def set(self, hand, data):
        self._by_role[self._role(hand)] = data

    def get(self, hand):
        return self._by_role[self._role(hand)]


# Seconds the right-hand V pose must be held before full screen toggles.
# Increased from 1.2 to 3.0 to reduce accidental exits when waving hand etc.
FULLSCREEN_HOLD = 3.0

# A raw gesture match must repeat for this many frames before it is committed.
# Two frames (~66 ms at 30 fps) kills single-frame noise without making a real
# pinch/click feel delayed.
GESTURE_CONFIRM_FRAMES = 2

# Sleep is opt-in and configurable on the General tab (0 = never sleep).
# While sleeping, MediaPipe still probes every IDLE_PROBE_EVERY-th frame so a
# hand re-entering the frame wakes the app promptly.
IDLE_PROBE_EVERY = 15       # ~2 MediaPipe checks/sec at 30 fps while asleep

# Quality is a fraction of the camera's native frame size.  1.00x means "use
# every pixel the camera gives us"; the lowest useful value is set by
# camera_caps.MIN_ANALYSIS_WIDTH (MediaPipe needs about 192 px of hand).
# DirectShow ignores capture-size requests on many cameras, so the frame is
# resized here before MediaPipe and the preview both consume it.
PROCESS_MAX = 1920

# While recording, captured frames are queued in RAM so a slow MediaPipe pass
# never drops them.  The budget is capped by BYTES (not just frame count): a
# long stall with full-size frames used to reach ~1.3 GB.  Oldest frames are
# discarded first, exactly like the old maxlen=900 deque, just far earlier.
RECORD_QUEUE_MB = 150
RECORD_QUEUE_MAX_FRAMES = 900


class SlightMouse:
    def __init__(self, cam_scaling: float = None):
        self.cfg = cfgmod.load()
        if cam_scaling is None:
            cam_scaling = self.cfg["camera_quality"]
        self.scaling = cam_scaling
        self._caps = camera_caps.probe()
        self._proc_max = min(self._caps["width"], PROCESS_MAX)
        self._fps_limit = float(self.cfg.get("fps_limit", 0.0) or 0.0)
        self._last_cap_t = 0.0
        self._primary = self.cfg["primary_hand"]
        self._detection = self.cfg["detection_confidence"]
        self._gpu = bool(self.cfg.get("gpu_delegate", True))
        self._threads = int(self.cfg.get("mp_threads", 0) or 0)
        self._pending_cfg = None
        self._cam_restart = False
        set_primary_hand(self._primary)
        self.hands = self._make_hands(
            self._detection, gpu=self._gpu, threads=self._threads)
        # Open through the shared fallback chain (DSHOW -> MSMF -> default).
        # The reader thread will retry if the camera is busy at startup.
        self.cap = None
        self._open_camera()

        self._controller_thread = None
        # Liveness stamps for the watchdog (see _watchdog).
        self._last_read_t = 0.0
        self._last_loop_t = time.time()
        self._watchdog_thread = None
        self._reader_thread = None
        # Camera I/O lives in its own thread: a stalled driver read can then
        # never freeze gesture processing (that was the "app froze" bug).
        self._frame_lock = threading.Lock()
        self._latest_frame = None
        self._frame_seq = 0
        self._cam_lock = threading.Lock()
        # Live recorder preview: only written while a recorder window is open.
        self._preview_lock = threading.Lock()
        self._preview_frame = None
        self._preview_hands = []
        self._preview_seq = 0
        self._last_record_frame = 0.0
        # Every captured frame is queued while recording so a slow MediaPipe
        # pass can never make the recorder drop camera frames.
        self._record_q = deque()
        self._record_bytes = 0
        self._was_recording = False
        self._idle_hands = None


        self.react_to_gestures = True
        self._peace_hold = 0.0
        self._last_hand_time = time.time()
        # Once the left hand makes a full fist (volume/brightness), the cursor
        # stays frozen until the hand opens again.  This stops the pumping
        # fist's motion-blur frames from being misread as a palm and jerking
        # the cursor while volume/brightness is being adjusted.
        self._left_fist_hold = False
        # Screen-space snapshot of the left-hand landmarks taken when the
        # fist latched; the overlay keeps drawing this frozen pose until the
        # hand opens again (volume/brightness pumping shouldn't wiggle the
        # skeleton on screen).
        self._frozen_left_pts = None
        self.gesture: Gesture = None
        self.prev_gestures = Container()
        self.prev_hand_landmarks = Container()
        # Debounce state per hand: the raw match and how many frames it has
        # repeated for.
        self._gesture_candidate = Container()
        self._gesture_streak = Container()
        # Consecutive frames with no hand detected (idle-probe counter).
        self._no_hand_frames = 0

        # Gesture registry – matched in the order listed in recognize_gesture
        self._build_gesture_registry()
        # Fullscreen hold state.
        self._fullscreen_since = None
        self._fullscreen_fired = False
        overlay.apply_config(self.cfg)

    @staticmethod
    def _make_hands(confidence: float, tracking: float = 0.3, gpu=None,
                    threads=None):
        if gpu is None or threads is None:
            try:
                live = cfgmod.get()
            except Exception:
                live = {}
            if gpu is None:
                gpu = bool(live.get("gpu_delegate", True))
            if threads is None:
                threads = int(live.get("mp_threads", 0) or 0)
        return mp.solutions.hands.Hands(
            max_num_hands=2,
            model_complexity=0,
            # User-tunable detection confidence (default 0.60): higher is
            # stricter and rejects more false hands.
            min_detection_confidence=float(confidence),
            # Recording lowers tracking confidence so fast-moving hands are
            # not lost between frames; normal use restores it to 0.3.
            min_tracking_confidence=float(tracking),
            # GPU delegate when enabled; mp_fast falls back to CPU on failure.
            gpu=bool(gpu),
            # 0 = MediaPipe default, else the user's thread cap.
            threads=int(threads),
        )

    def _build_gesture_registry(self) -> None:
        """(Re)create every gesture object from the current settings."""
        g = self.cfg.get("gestures") or {}
        self._disabled = set(g.get("disabled") or ())
        specs = g.get("custom") or []
        self._custom = [CustomGesture(spec) for spec in specs
                        if spec.get("kind") not in ("pose", "motion")]
        self._engine = GestureEngine(
            [spec for spec in specs if spec.get("kind") in ("pose", "motion")])
        self._clap = ClapDetector(self.cfg.get("clap_sensitivity", "loose"))
        self._hand_tracks = {}


        # Fullscreen: hold the V pose for FULLSCREEN_HOLD seconds
        self.fullscreen_gesture = VGesture(True, None, None, True, 'Right')
        self.scroll_gesture   = FistGesture(True, actions.scroll, None, False, 'Right')
        self.ctrl_tab_gesture = RingGesture(False, actions.press_ctrl_tab, actions.release_ctrl_tab, True, 'Left')
        self.alt_tab_gesture  = RingGesture(False, actions.press_alt_tab, actions.release_alt_tab, True, 'Right')
        self.r_default_gesture = PalmGesture(True, None, None, True, 'Right')
        self.l_default_gesture = PalmGesture(True, None, None, False, 'Left')
        self.l_pinch_gesture  = LPinchGesture(False,
                                              lambda: actions.mouse_down(actions.Button.left),
                                              lambda: actions.mouse_up(actions.Button.left),
                                              True, 'Right')
        # Thumb + index + middle at once -> middle click (checked before the
        # single-finger pinches so the combined pose always wins).
        self.m_pinch_gesture  = MPinchGesture(False,
                                              lambda: actions.mouse.click(actions.Button.middle),
                                              None, True, 'Right')
        self.r_pinch_gesture  = RPinchGesture(False,
                                              lambda: actions.mouse_down(actions.Button.right),
                                              lambda: actions.mouse_up(actions.Button.right),
                                              True, 'Right')
        # Primary-hand fist: vertical = volume, horizontal = brightness (WMI,
        # so the OS pops its normal brightness flyout).
        self.volume_gesture   = FistGesture(True, actions.volume_and_brightness, None, False, 'Left')
        # Finger-snap on the secondary hand toggles the skeleton overlay.
        self.snap_gesture     = SnapGesture(False, overlay.toggle_enabled, None, False, 'Left')

        # These two callbacks consume the previous/current landmarks every
        # frame; all other gestures use zero-argument callables.
        self.scroll_gesture.takes_landmarks = True
        self.volume_gesture.takes_landmarks = True

    def get_preview(self):
        """Latest camera frame + detected hands for the recorder window.

        Returns ``(frame_bgr, hands, seq)`` where hands is
        ``[(role, [(x, y) * 21], bent, pinch, facing), ...]``.
        """
        with self._preview_lock:
            frame = self._preview_frame
            hands = list(self._preview_hands)
            seq = self._preview_seq
        if frame is None:
            return None
        return frame.copy(), hands, seq

    def apply_config(self, cfg) -> None:
        """Settings saved: apply what is safe here, queue the rest for the loops.

        Called from the Tk thread, so nothing heavy happens synchronously:
        MediaPipe is recreated and the camera reopened on their own threads.
        """
        cfg = cfgmod.normalize(cfg)
        old_gestures = self.cfg.get("gestures") or {}
        new_gestures = cfg.get("gestures") or {}
        self.cfg = cfg
        self._primary = cfg["primary_hand"]
        set_primary_hand(self._primary)
        if abs(float(cfg["camera_quality"]) - float(self.scaling)) > 1e-6:
            self.scaling = cfg["camera_quality"]
            self._cam_restart = True
        new_fps = float(cfg.get("fps_limit", 0.0) or 0.0)
        if abs(new_fps - self._fps_limit) > 1e-6:
            self._fps_limit = new_fps
            self._cam_restart = True  # ask the driver for the new mode too
        # Only pay for a registry/MediaPipe rebuild when something that needs it
        # changed.  A pending save keeps the latest snapshot so nothing is lost.
        if (old_gestures != new_gestures
                or abs(cfg["detection_confidence"] - self._detection) > 1e-9
                or bool(cfg.get("gpu_delegate", True)) != self._gpu
                or int(cfg.get("mp_threads", 0) or 0) != self._threads
                or self._pending_cfg is not None):
            self._pending_cfg = cfg
        overlay.apply_config(cfg)

    def _rebuild_from_config(self, cfg) -> None:
        """Controller-thread side of apply_config: rebuild hands + gestures."""
        self._build_gesture_registry()
        # Old gesture objects must not leak into debounce state.
        self.prev_gestures = Container()
        self.prev_hand_landmarks = Container()
        self._gesture_candidate = Container()
        self._gesture_streak = Container()

        confidence = cfg["detection_confidence"]
        gpu = bool(cfg.get("gpu_delegate", True))
        threads = int(cfg.get("mp_threads", 0) or 0)
        if (abs(confidence - self._detection) > 1e-9
                or gpu != self._gpu or threads != self._threads):
            # Build the replacement first so a failure never leaves the app
            # without a detector; the old graph is closed right after.
            new_hands = self._make_hands(confidence, gpu=gpu, threads=threads)
            old_hands = self.hands
            self.hands = new_hands
            self._detection = confidence
            self._gpu = gpu
            self._threads = threads
            try:
                old_hands.close()
            except Exception:
                pass

    def _sleeping_now(self) -> bool:
        """True only when the opt-in idle timer has expired."""
        try:
            delay = float(self.cfg.get("sleep_after", 0.0))
        except Exception:
            delay = 0.0
        return delay > 0 and (time.time() - self._last_hand_time) >= delay

    def _toggle_pause(self) -> None:
        """Tray menu: pause / resume gesture reactions (cursor keeps drawing)."""
        self.react_to_gestures = not self.react_to_gestures
        if not self.react_to_gestures:
            try:
                actions.release_all()
            except Exception:
                pass

    # ── camera ────────────────────────────────────────────────────────────────
    def _set_camera(self, scale: float) -> None:
        # Ask for the camera's native mode.  Drivers are free to ignore this
        # (DirectShow often does), which is why _prepare_frame also resizes.
        caps = self._caps
        h = max(1, int(caps["height"] * scale))
        w = max(1, int(caps["width"] * scale))
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
        # 0 means "leave it at the camera's own maximum".  A lower value is
        # paced in the reader loop as well, so it works with drivers that
        # ignore CAP_PROP_FPS.
        wanted_fps = self._fps_limit if self._fps_limit > 0 else caps["fps"]
        self.cap.set(cv2.CAP_PROP_FPS, wanted_fps)
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    # ── both hands peace sign = permanent exit ────────────────────────────────
    @staticmethod
    def _is_peace(bent) -> bool:
        return bent is not None and 8 not in bent and 12 not in bent \
            and 16 in bent and 20 in bent

    def _exit_app(self) -> None:
        try:
            import tray
            tray.stop()
        except Exception:
            pass
        try:
            rec.set_active(False)
            overlay.set_force_cursor(False)
        except Exception:
            pass
        try:
            overlay.stop()
        except Exception:
            pass
        try:
            actions.release_all()
        except Exception:
            pass
        try:
            if self.cap:
                self.cap.release()
        except Exception:
            pass
        os._exit(0)

    def _drop_hand(self, handedness) -> None:
        """Release any held state for a hand (so a pinch can't stay stuck)."""
        prev_gesture = self.prev_gestures.get(handedness)
        if prev_gesture:
            try:
                prev_gesture.drop()
            except Exception:
                pass
        self.prev_gestures.set(handedness, None)
        self.prev_hand_landmarks.set(handedness, None)
        self._gesture_candidate.set(handedness, None)
        self._gesture_streak.set(handedness, 0)

    # ── gesture recognition ───────────────────────────────────────────────────
    def recognize_gesture(self, hand_landmarks, handedness, bent=None) -> Gesture:
        if bent is None:
            bent = self._bent_fingers(hand_landmarks)

        # User bindings always win over built-ins.
        for custom in self._custom:
            try:
                if custom.match(bent, hand_landmarks, handedness):
                    return custom
            except Exception:
                continue

        off = self._disabled
        if "snap" not in off and self.snap_gesture.match(bent, hand_landmarks, handedness):
            return self.snap_gesture
        if "volume" not in off and self.volume_gesture.match(bent, handedness):
            return self.volume_gesture
        if "scroll" not in off and self.scroll_gesture.match(bent, handedness):
            return self.scroll_gesture
        if "alt_tab" not in off and self.alt_tab_gesture.match(bent, handedness):
            return self.alt_tab_gesture
        if "ctrl_tab" not in off and self.ctrl_tab_gesture.match(bent, handedness):
            return self.ctrl_tab_gesture
        if "middle_click" not in off and self.m_pinch_gesture.match(hand_landmarks, handedness):
            return self.m_pinch_gesture
        if "left_click" not in off and self.l_pinch_gesture.match(hand_landmarks, handedness):
            return self.l_pinch_gesture
        if "right_click" not in off and self.r_pinch_gesture.match(hand_landmarks, handedness):
            return self.r_pinch_gesture
        if "fullscreen" not in off and self.fullscreen_gesture.match(bent, handedness):
            return self.fullscreen_gesture

        return self.r_default_gesture if handedness == "Right" else self.l_default_gesture

    def flip_handedness(self, handedness):
        # MediaPipe assumes a mirrored picture while our camera feed is not,
        # so the reported side is inverted once.  Choosing the left hand as
        # primary inverts it again: "Right" then always means the controlling
        # hand, keeping gestures, overlay and cursor mapping consistent.
        role = "Left" if handedness == "Right" else "Right"
        if self._primary == "left":
            role = "Left" if role == "Right" else "Right"
        return role

    @staticmethod
    def _bent_fingers(hand_landmarks):
        bent = set()
        for tip, pip in FINGER_TIPS.items():
            if hand_landmarks.landmark[tip].y > hand_landmarks.landmark[pip].y:
                bent.add(tip)
        # A fist rolled sideways can hide one fingertip behind its joint and
        # slip through the 2D test, so it is read as a pinch instead.  When the
        # 2D test is one finger short, trust a true 3D fold (all four tips
        # closer to the wrist than their joints).  Skip this for a hand aimed
        # at the lens: that pose is the "hole" fist we deliberately ignore.
        if len(bent) < 4 and not Gesture.pointing_at_camera(hand_landmarks):
            curled = Gesture.curled_fingers_3d(hand_landmarks)
            if len(curled) == 4:
                return curled
        return bent

    @staticmethod
    def _assign_roles(detected, tracks):
        """Give every hand its own handedness role, labels first.

        MediaPipe reports the subject's real hand for this (unmirrored) feed,
        so the label is the trustworthy source.  The old position-first
        matching could hand a second hand the other hand's role whenever the
        two palms were close: the left hand then moved the cursor and its fist
        fired the cursor hand's right-click instead of volume.

        Position matching is kept only to break ties when two detections carry
        the same label (a noisy frame), which is when it is actually needed.
        """
        used = set()
        for item in detected:
            label = item["label"]
            if label not in used:
                item["role"] = label
                used.add(label)
            else:
                item["role"] = None

        for item in detected:
            if item["role"] is not None:
                continue
            best_role, best_distance = None, 0.20
            for role, track in tracks.items():
                if role in used:
                    continue
                distance = math.sqrt((item["x"] - track["x"]) ** 2
                                     + (item["y"] - track["y"]) ** 2)
                if distance < best_distance:
                    best_distance, best_role = distance, role
            if best_role is None:
                free = {"Left", "Right"} - used
                best_role = next(iter(free), item["label"])
            item["role"] = best_role
            used.add(best_role)
        return used

    # ── main controller loop ──────────────────────────────────────────────────
    def __start_controller(self) -> None:
        try:
            self._controller_loop()
        except Exception:
            pass
        finally:
            try:
                overlay.stop()
            except Exception:
                pass
            actions.release_all()

    def _open_camera(self) -> None:
        if self.cap is not None:
            try:
                self.cap.release()
            except Exception:
                pass
        # DSHOW is the fastest path on Windows.  MSMF and the default backend
        # are fallbacks for drivers that refuse DSHOW, so a camera is never
        # silently missing just because one API failed.
        cap = None
        backends = (getattr(cv2, "CAP_DSHOW", None),
                    getattr(cv2, "CAP_MSMF", None),
                    cv2.CAP_ANY)
        for backend in backends:
            try:
                cand = cv2.VideoCapture(0, backend)
                if cand is not None and cand.isOpened():
                    cap = cand
                    break
                if cand is not None:
                    cand.release()
            except Exception:
                pass
        if cap is None:
            self.cap = None
            return
        self.cap = cap
        self._set_camera(self.scaling)
        try:
            for _ in range(5):
                ret, _ = self.cap.read()
                if ret:
                    break
                time.sleep(0.02)
        except Exception:
            pass

    @staticmethod
    def _analysis_width(scale, maximum=None):
        """Width of the image actually fed to MediaPipe for a quality value."""
        full = PROCESS_MAX if maximum is None else maximum
        value = min(1.0, max(0.01, float(scale)))
        return max(1, int(round(full * value)))

    def _prepare_frame(self, frame):
        """Downscale the camera frame to the width chosen by the slider."""
        try:
            fh, fw = frame.shape[:2]
            target = self._analysis_width(self.scaling, self._proc_max)
            if fw > target:
                ratio = target / float(fw)
                frame = cv2.resize(
                    frame, (target, max(1, int(fh * ratio))),
                    interpolation=cv2.INTER_LINEAR)
        except Exception:
            pass
        return frame

    def _reader_loop(self) -> None:
        """Pull frames from the camera; the controller only ever consumes.

        Keeping blocking camera I/O out of the controller is what stops the
        app from freezing when the driver stalls.
        """
        while True:
            # A settings change may have asked for a new capture resolution.
            if self._cam_restart:
                self._cam_restart = False
                with self._cam_lock:
                    try:
                        self._open_camera()
                    except Exception:
                        pass
            with self._cam_lock:
                cap = self.cap
            if cap is None or not cap.isOpened():
                with self._cam_lock:
                    try:
                        self._open_camera()
                    except Exception:
                        pass
                    cap = self.cap
                if cap is None or not cap.isOpened():
                    time.sleep(0.3)
                    continue

            # Software pacing: some drivers ignore CAP_PROP_FPS, so wait here
            # as well.  0 (the default) means run the camera as fast as it can.
            if self._fps_limit > 0 and self._last_cap_t:
                interval = 1.0 / self._fps_limit
                remaining = interval - (time.monotonic() - self._last_cap_t)
                if remaining > 0:
                    time.sleep(remaining)

            try:
                ret, frame = cap.read()
            except Exception:
                ret, frame = False, None
            self._last_cap_t = time.monotonic()

            if ret and frame is not None:
                # Only a *successful* read proves the camera is alive. Stamping
                # failed reads kept the watchdog blind to a camera that returns
                # errors quickly (unplugged / taken by another app), so it never
                # reopened the capture. This is the "gestures silently die"
                # freeze fix.
                self._last_read_t = time.time()
                frame = self._prepare_frame(frame)
                with self._frame_lock:
                    self._latest_frame = frame
                    self._frame_seq += 1
                    if rec.is_recording():
                        self._record_q.append((self._frame_seq, frame))
                        self._record_bytes += frame.nbytes
                        # Same drop-oldest policy as the old maxlen deque,
                        # now bounded by memory as well.
                        while self._record_q and (
                                self._record_bytes > RECORD_QUEUE_MB * 1048576
                                or len(self._record_q) > RECORD_QUEUE_MAX_FRAMES):
                            _seq, _frame = self._record_q.popleft()
                            self._record_bytes -= _frame.nbytes
                        rec.set_pending(len(self._record_q))
                camwatch.report_capture(True)
            else:
                camwatch.report_capture(False)
                time.sleep(0.02)

    def _controller_loop(self) -> None:
        prev_both_fists = False
        last_seq = -1
        now_sleep_probe = 0.0  # last MediaPipe check while asleep (seconds)

        # Bound once: this loop runs on every camera frame.
        rec_mod = rec
        overlay_mod = overlay
        actions_mod = actions
        pinch_of = pinch_set
        clock = time.time
        nap = time.sleep

        while True:
            try:
                self._last_loop_t = clock()
                # Apply a saved settings change on this thread (MediaPipe and
                # gesture objects are only ever swapped here).
                cfg = self._pending_cfg
                if cfg is not None:
                    self._pending_cfg = None
                    self._rebuild_from_config(cfg)
                # Bound after the config swap so these point at the live
                # objects (rebuild replaces detectors and debounce containers).
                tracks = self._hand_tracks
                disabled = self._disabled
                prev_gestures = self.prev_gestures
                prev_landmarks = self.prev_hand_landmarks
                gesture_candidate = self._gesture_candidate
                gesture_streak = self._gesture_streak
                clap = self._clap
                engine = self._engine
                recorder_open = rec_mod.is_active()
                recording = rec_mod.is_recording()
                want_preview = rec_mod.preview_wanted()

                if recording and not self._was_recording:
                    with self._frame_lock:
                        self._record_q.clear()
                        self._record_bytes = 0
                    rec_mod.set_pending(0)
                    try:
                        self._idle_hands = self.hands
                        self.hands = self._make_hands(self._detection, 0.1)
                    except Exception:
                        self._idle_hands = None
                elif (not recording and not self._record_q
                      and self._idle_hands is not None):
                    try:
                        used = self.hands
                        self.hands = self._idle_hands
                        self._idle_hands = None
                        try:
                            used.close()
                        except Exception:
                            pass
                    except Exception:
                        pass
                self._was_recording = recording

                # While recording (or draining after stop), consume the queue
                # in order so no captured frame is ever overwritten by the
                # reader before MediaPipe sees it.
                with self._frame_lock:
                    if recording or self._record_q:
                        if self._record_q:
                            seq, frame = self._record_q.popleft()
                            self._record_bytes -= frame.nbytes
                            rec_mod.set_pending(len(self._record_q))
                        else:
                            frame, seq = self._latest_frame, self._frame_seq
                    else:
                        frame, seq = self._latest_frame, self._frame_seq

                sleeping = (not recorder_open and not recording
                            and not self._record_q and self._sleeping_now())

                if frame is None or seq == last_seq:
                    nap(0.05 if sleeping else 0.004)
                    continue
                last_seq = seq

                # Only the opt-in sleep timer probes at the configured rate.
                # A time-based gate keeps the requested "checks per second"
                # honest across cameras with different native frame rates;
                # with sleep off (default) every frame is processed at full rate.
                if sleeping:
                    try:
                        probe_fps = float(self.cfg.get("sleep_probe_fps", 2.0) or 2.0)
                    except Exception:
                        probe_fps = 2.0
                    probe_fps = min(max(1.0, probe_fps), max(1.0, self._caps["fps"]))
                    interval = 1.0 / probe_fps
                    if now_sleep_probe and (clock() - now_sleep_probe) < interval:
                        nap(0.01)
                        continue
                    now_sleep_probe = clock()

                now = clock()

                frame_rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                frame.flags.writeable = False
                results = self.hands.process(frame_rgb)

                present = set()
                left_bent = None
                right_bent = None
                hands_data = []

                if results.multi_hand_landmarks:
                    self._no_hand_frames = 0
                    self._last_hand_time = clock()
                    # ── pass 1: collect states for the two-hand keyboard gesture ──
                    detected = []
                    for idx, hand_landmarks in enumerate(results.multi_hand_landmarks):
                        # MediaPipe normally keeps these arrays aligned, but a
                        # length mismatch has been seen; never let it IndexError
                        # the whole controller thread.
                        if idx >= len(results.multi_handedness):
                            break
                        px, py = palm_point(hand_landmarks)
                        detected.append({
                            "lm": hand_landmarks,
                            "label": self.flip_handedness(
                                results.multi_handedness[idx]
                                .classification[0].label),
                            "bent": self._bent_fingers(hand_landmarks),
                            "x": px, "y": py,
                        })

                    self._assign_roles(detected, tracks)

                    for item in detected:
                        role = item["role"]
                        bent = item["bent"]
                        facing = is_facing_camera(item["lm"], role)
                        present.add(role)
                        if role == "Left":
                            left_bent = bent
                        else:
                            right_bent = bent
                        hands_data.append((item["lm"], role, bent, facing))

                    # Pinch sets are reused by the recorder feed and preview.
                    # Only build them when one of those actually needs them.
                    if recording or want_preview:
                        pinch_by_role = {
                            role: pinch_of(lm)
                            for lm, role, _bent, _facing in hands_data
                        }
                    else:
                        pinch_by_role = None

                    # Always refresh the position/velocity tracks: they keep
                    # hand roles stable even when clap is turned off.
                    for item, (_lm, role, _bent, _facing) in zip(detected, hands_data):
                        x, y = item["x"], item["y"]
                        old = tracks.get(role)
                        vx = vy = 0.0
                        if old is not None:
                            dt = now - old["t"]
                            if 0.0 < dt < 0.5:
                                vx = (x - old["x"]) / dt
                                vy = (y - old["y"]) / dt
                        tracks[role] = {
                            "x": x, "y": y, "vx": vx, "vy": vy, "t": now,
                        }
                    for role in list(tracks):
                        if now - tracks[role]["t"] > 0.5:
                            del tracks[role]

                    # Palm points were already computed in the detected[] pass;
                    # reuse them instead of asking GestureEngine to recompute.
                    hands_map = {
                        role: (lm, bent, item["x"], item["y"])
                        for item, (lm, role, bent, facing)
                        in zip(detected, hands_data) if facing
                    }

                    both_fists = (left_bent is not None and len(left_bent) == 4
                                  and right_bent is not None and len(right_bent) == 4)
                    both_open  = (left_bent is not None and len(left_bent) == 0
                                  and right_bent is not None and len(right_bent) == 0)

                    # Both hands peace sign, held 1s → permanent exit.  While the
                    # recorder is open every gesture is paused so the mouse can
                    # be used to drive the recorder UI.
                    if recorder_open:
                        self._peace_hold = 0.0
                        keyboard_toggle = False
                        prev_both_fists = both_fists
                        suppress = True
                    else:
                        if self._is_peace(left_bent) and self._is_peace(right_bent):
                            self._peace_hold += 1 / 30
                            if self._peace_hold >= 1.0:
                                self._exit_app()
                        else:
                            self._peace_hold = 0.0

                        keyboard_toggle = both_open and prev_both_fists
                        prev_both_fists = both_fists

                        # Suppress per-hand gestures during the keyboard prep /
                        # trigger and during the peace-sign hold (right V would
                        # hit fullscreen).
                        suppress = (both_fists or keyboard_toggle
                                    or self._peace_hold > 0)

                        if keyboard_toggle:
                            actions_mod.toggle_keyboard()

                        # Single clap: normal two-hand gesture, plus a tiny
                        # last-known-position ghost for the hand MediaPipe
                        # loses while the palms overlap.  Only x + v*t math.
                        if "clap" not in disabled:
                            fired = False
                            if len(hands_data) >= 2:
                                fired = clap.update_points(
                                    now, (detected[0]["x"], detected[0]["y"]),
                                    (detected[1]["x"], detected[1]["y"]))
                            elif len(hands_data) == 1 and len(tracks) >= 2:
                                visible = hands_data[0][1]
                                other = next(
                                    (role for role in tracks if role != visible),
                                    None)
                                if other is not None:
                                    ghost = tracks[other]
                                    age = now - ghost["t"]
                                    if age <= 0.30:
                                        gx = ghost["x"] + max(
                                            -0.15,
                                            min(0.15, ghost["vx"] * age))
                                        gy = ghost["y"] + max(
                                            -0.15,
                                            min(0.15, ghost["vy"] * age))
                                        px, py = detected[0]["x"], detected[0]["y"]
                                        fired = clap.update_points(
                                            now, (px, py), (gx, gy))
                            if fired:
                                actions_mod.play_pause()
                                tracks.clear()

                    # Recorded pose/motion gestures run once per frame, before
                    # the per-hand built-ins.  A matching pose "claims" its hand
                    # so the built-in pinch click / cursor movement stays quiet.
                    claimed = set()
                    if not recorder_open and engine.specs:
                        try:
                            fired, claimed = engine.update_with_points(now, hands_map)
                            for spec in fired:
                                run_action(spec.get("action") or {})
                        except Exception:
                            claimed = set()

                    if recording:
                        try:
                            jpeg = None
                            if now - self._last_record_frame >= 0.1:
                                thumb = cv2.resize(
                                    frame, (160, 90),
                                    interpolation=cv2.INTER_AREA)
                                ok, buffer = cv2.imencode(
                                    ".jpg", thumb,
                                    [int(cv2.IMWRITE_JPEG_QUALITY), 60])
                                if ok:
                                    jpeg = buffer.tobytes()
                                self._last_record_frame = now
                            # Record every detected hand, even when it is
                            # flipped with the back of the hand toward the
                            # camera — the preview shows those skeletons too.
                            rec_mod.feed(now, [
                                (role, lm, bent, pinch_by_role[role])
                                for lm, role, bent, _facing in hands_data
                            ], jpeg, force=not recording)
                        except Exception:
                            pass

                    # ── pass 2: per-hand gesture processing ───────────────────────
                    for hand_landmarks, handedness, bent, facing in hands_data:
                        # Left-fist freeze latch: a full fist latches the
                        # freeze; only an open hand (<=1 finger curled for a
                        # few frames) releases it.  Motion-blur frames during
                        # pumping keep 2-3 fingers curled, so they never
                        # release the latch.
                        if handedness == "Left":
                            if len(bent) == 4:
                                self._left_fist_hold = True
                            elif len(bent) <= 1:
                                self._left_fist_hold = False
                        if not facing:
                            self._drop_hand(handedness)
                            continue

                        if suppress or handedness in claimed:
                            self._drop_hand(handedness)
                            default = (self.r_default_gesture if handedness == "Right"
                                       else self.l_default_gesture)
                            prev_gestures.set(handedness, default)
                            prev_landmarks.set(handedness, hand_landmarks)
                            continue

                        raw_gesture = self.recognize_gesture(
                            hand_landmarks, handedness, bent=bent)
                        prev_gesture = prev_gestures.get(handedness)

                        # Debounce: a single noisy frame used to be able to flip
                        # palm <-> fist, and because fists do not allow cursor
                        # movement that read as the cursor freezing.  The raw
                        # match must now repeat before it is committed.
                        cand = gesture_candidate.get(handedness)
                        if cand is raw_gesture:
                            streak = (gesture_streak.get(handedness) or 0) + 1
                        else:
                            gesture_candidate.set(handedness, raw_gesture)
                            streak = 1
                        gesture_streak.set(handedness, streak)

                        # One-shot edge gestures (the snap) match on a single
                        # frame by design — the pose exists for exactly one
                        # frame — so the multi-frame debounce would swallow
                        # them every time.  They gate themselves (contact
                        # window + edge), so let them through immediately.
                        if (streak >= GESTURE_CONFIRM_FRAMES
                                or prev_gesture is None
                                or raw_gesture is self.snap_gesture
                                or getattr(raw_gesture, "one_shot", False)):
                            self.gesture = raw_gesture
                        else:
                            self.gesture = prev_gesture

                        prev_hand_landmarks = prev_landmarks.get(handedness)

                        # Fullscreen: hold the V pose. Time based, so a slow camera
                        # frame rate does not stretch the wait.
                        if handedness == "Right":
                            if (self.react_to_gestures
                                    and self.gesture == self.fullscreen_gesture):
                                if not self._fullscreen_fired:
                                    if self._fullscreen_since is None:
                                        self._fullscreen_since = clock()
                                    elif (clock() - self._fullscreen_since
                                      >= FULLSCREEN_HOLD):
                                        if actions_mod._is_fullscreen_allowed():
                                            actions_mod.fullscreen()
                                            self._fullscreen_fired = True
                                        else:
                                            # reset timer so the user can try again later
                                            self._fullscreen_since = None
                                            self._fullscreen_fired = False
                            else:
                                self._fullscreen_since = None
                                self._fullscreen_fired = False

                        if self.react_to_gestures:
                            try:
                                if self.gesture.is_continuous or (self.gesture != prev_gesture):
                                    self.gesture.action(prev_hand_landmarks, hand_landmarks)

                                if prev_gesture and self.gesture != prev_gesture:
                                    prev_gesture.drop()

                                if self.gesture.allow_mouse_movement:
                                    # Freeze the left hand's cursor while the
                                    # volume/brightness fist is held.
                                    if (not rec_mod.is_active()
                                            and (handedness == "Right"
                                                 or not self._left_fist_hold)):
                                        actions_mod.move_mouse(
                                            prev_hand_landmarks,
                                            hand_landmarks)
                            except Exception:
                                try:
                                    actions_mod.release_all()
                                except Exception:
                                    pass

                        prev_gestures.set(handedness, self.gesture)
                        prev_landmarks.set(handedness, hand_landmarks)

                else:
                    self._no_hand_frames += 1
                    for role in list(tracks):
                        if now - tracks[role]["t"] > 0.5:
                            del tracks[role]

                overlay_hands = []
                for hl, hd, _bent, _facing in hands_data:
                    pts = [(lm.x, lm.y) for lm in hl.landmark]
                    if hd == "Left" and self._left_fist_hold:
                        # Fist held: keep the skeleton at the frozen pose.
                        if self._frozen_left_pts is None:
                            self._frozen_left_pts = pts
                        pts = self._frozen_left_pts
                    elif hd == "Left":
                        self._frozen_left_pts = None
                    overlay_hands.append((pts, hd))
                overlay_mod.set_hands(overlay_hands)

                if want_preview:
                    try:
                        preview_hands = [
                            (hd, [(p.x, p.y) for p in hl.landmark],
                             sorted(bent), sorted(pinch_by_role[hd]), facing)
                            for hl, hd, bent, facing in hands_data
                        ]
                        with self._preview_lock:
                            self._preview_frame = frame
                            self._preview_hands = preview_hands
                            self._preview_seq += 1
                    except Exception:
                        pass

                # Forget hands that left the frame → release any held state.
                # Also drop the smoothed facing state so a fresh entry starts a
                # fresh angle history (stale state would defeat the hysteresis).
                if "Left" not in present:
                    try:
                        self._drop_hand("Left")
                        reset_facing("Left")
                        self._left_fist_hold = False
                        self._frozen_left_pts = None
                    except Exception:
                        pass
                if "Right" not in present:
                    try:
                        self._drop_hand("Right")
                        reset_facing("Right")
                        self._fullscreen_since = None
                        self._fullscreen_fired = False
                    except Exception:
                        pass
            except Exception:
                self._last_loop_t = clock()
                try:
                    actions_mod.release_all()
                except Exception:
                    pass
                nap(0.01)
                continue

    # ── watchdog ──────────────────────────────────────────────────────────────
    def _watchdog(self) -> None:
        """Recover from the classic freeze: drawing continues, gestures die.

        That means cap.read() is blocked in the driver (or an action call is
        blocked). Detecting it lets us unblock the capture instead of
        silently sitting there.
        """
        while True:
            time.sleep(1.0)
            now = time.time()
            loop_age = now - self._last_loop_t
            read_age = (now - self._last_read_t) if self._last_read_t else 0.0

            if loop_age > 4.0:
                try:
                    actions.release_all()
                except Exception:
                    pass
                # If the controller thread actually died (e.g. an unexpected
                # exception escaped), start a fresh one.  A merely *blocked*
                # thread is left alone so two controllers never run at once.
                if (self._controller_thread is None
                        or not self._controller_thread.is_alive()):
                    try:
                        self._start_controller_thread()
                    except Exception:
                        pass
                self._last_loop_t = now        # recover each stall once
                continue

            if read_age > 4.0:
                with self._cam_lock:
                    try:
                        if self.cap is not None:
                            self.cap.release()   # unblocks a stuck read
                    except Exception:
                        pass
                    self.cap = None
                self._last_read_t = now

    # ── launch ────────────────────────────────────────────────────────────────
    def _start_controller_thread(self) -> None:
        # Non-daemon on purpose: main.py returns right after launch(), and a
        # daemon-only process would exit immediately.  This thread keeps the app
        # alive for as long as gesture processing runs.
        self._controller_thread = threading.Thread(
            target=self.__start_controller, daemon=False)
        self._controller_thread.start()

    def launch(self):
        if self._controller_thread and self._controller_thread.is_alive():
            return
        try:
            overlay.start()
        except Exception:
            pass
        try:
            overlay.set_config_applier(self.apply_config)
        except Exception:
            pass
        try:
            rec.set_preview_source(self.get_preview)
        except Exception:
            pass
        try:
            import tray
            tray.start(
                on_settings=overlay.open_settings,
                on_toggle_pause=self._toggle_pause,
                is_paused=lambda: not self.react_to_gestures,
                on_exit=self._exit_app,
            )
        except Exception:
            pass
        try:
            camwatch.start()
        except Exception:
            pass
        if self._watchdog_thread is None or not self._watchdog_thread.is_alive():
            self._watchdog_thread = threading.Thread(
                target=self._watchdog, daemon=True)
            self._watchdog_thread.start()
        if self._reader_thread is None or not self._reader_thread.is_alive():
            self._reader_thread = threading.Thread(
                target=self._reader_loop, daemon=True)
            self._reader_thread.start()
        self._start_controller_thread()
