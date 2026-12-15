# Changelog

## v0.4.3

- GPU delegate toggle (MediaPipe on the GPU, CPU fallback) plus a MediaPipe
  CPU thread cap, both in Settings -> Camera -> Performance.
- Recording frame queue capped at 150 MB (was up to ~1.3 GB).
- Cursor crosshair locked to the thumb/index midpoint on the pointer;
  hand-size changes no longer shift it.
- Fixed scroll and volume/brightness gestures never firing.
- Nested `_source` folder layout: launcher at the root, program in
  `SlightMouse-0.4.3_source`.

## v0.4.1

- Replaced `start.bat` and `install_program_files.bat` with a single
  `SLIGHTMOUSE_LAUNCH.bat` that downloads dependencies and the hand model,
  installs into Program Files, creates the desktop shortcut, asks about
  start-at-login, and can launch.
- The updater preserves `SLIGHTMOUSE_LAUNCH.bat` along with config and venv.

## v0.3.1

- Left-hand fist now reliably controls volume (up/down) and brightness
  (left/right) instead of firing a right click.
- Hand roles are assigned from MediaPipe's handedness label (position only
  breaks ties), so a hand can no longer steal the other hand's role.
- A fist rolled sideways (one fingertip hidden behind its joint) is now
  detected as a fist via the 3D fold check instead of falling through to
  pinch clicks.

## v0.3

- Fixed phantom clicks from a folded hand with the hole aimed at the camera:
  pinch clicks now reject that foreshortened pose.
- Removed the retired Horns and ThumbInPalm gesture files.

## v0.2.5

- Sleep-time frame check rate slider: choose how many frames per second the
  camera is checked while asleep, from 1 up to the camera's own maximum.

## v0.2

- Retired the horn and thumb-in-palm gestures.
- Added the updater and moved settings to a config file in the program folder.

## v0.1

First public release.

- Background tray app with on-demand Settings window (General, Overlay,
  Camera, Gestures) that follows the Windows theme.
- Hand cursor with smoothing, pinch clicks, smooth scrolling, volume and
  brightness, browser Back, fullscreen, Alt+Tab / Ctrl+Tab, on-screen keyboard,
  snap-to-toggle-skeleton and single-clap media play/pause.
- Record your own gestures with a live preview, Space to start/stop, two-hand
  support, replay trimming and an Analyze step before saving.
- Persistent JSON settings with safe defaults and live camera/detection
  adjustments.
- Quality and capture-FPS sliders that use the camera's own reported limits;
  quality stops at roughly the smallest frame MediaPipe can work with.
- Configurable sleep timer to keep idle CPU low, with quick wake-up when a hand
  returns.
- Camera indicator and optional always-on status dot.
- Gesture classes and numeric helpers rewritten independently; no third-party
  application code is bundled.
