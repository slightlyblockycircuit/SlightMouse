# Changelog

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
