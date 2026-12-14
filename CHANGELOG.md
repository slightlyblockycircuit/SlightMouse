# Changelog

## v0.4.0

- Added `install_program_files.bat`: one-click install into
  `C:\Program Files\SlightMouse`, desktop shortcut, optional start-at-login,
  and dependency setup.
- Updates now mirror the program files (removing stale files) while keeping
  `config.json` and `.venv` untouched, then relaunch the app.
- The MediaPipe hand model is downloaded at install time instead of being
  bundled in the repository.
- Settings remain in the program folder and survive every update.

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
