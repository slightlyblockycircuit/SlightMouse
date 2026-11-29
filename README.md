# SlightMouse

Use your webcam and a few hand gestures to move the mouse, click, scroll and
fire off shortcuts. SlightMouse lives in the system tray; it doesn't keep a
window open unless you ask for Settings.

I built this for the lazy cases: leaning back on the couch, watching something
in bed, or having your hands full and not wanting to touch a mouse. It won't
replace your keyboard, but it covers the things you do over and over.

## Where this is at

This is the first version on GitHub — **v0.1**. It includes everything up to
the desktop shortcut and the start-when-you-sign-in option. There's no older
public release behind it; this repo starts here. I'll add newer versions as
the app grows.

## What it can do

- Cursor follows your open right hand, with smoothing and a small deadzone so
  it sits still when you do.
- Click, right-click and middle-click with different pinches. Holds work for
  dragging.
- Right fist scrolls smoothly, including sideways. Left fist handles volume
  (up/down) and brightness (left/right).
- Built-in shortcuts: browser Back, fullscreen, Alt+Tab, Ctrl+Tab, on-screen
  keyboard, and single clap for media play/pause.
- Record your own gestures. Hold Space to start and stop, trim the replay, then
  bind it to a website, app, hotkey or command.
- Skeleton overlay with adjustable colour and size, camera-in-use dot, optional
  status dot, and a live preview of the exact frame being analysed.
- Settings are saved to `config.json` in the SlightMouse folder under
  `LOCALAPPDATA` (Windows) or your home directory. A broken or missing file
  just falls back to defaults.
- The General tab can add a desktop shortcut and make SlightMouse start when
  you sign in. Both are simple launcher files — no installer, no admin rights.
- Sleep timer cuts detection work after a few seconds without a hand, and
  wakes up again as soon as one comes back.
- Quality and capture FPS sliders follow your camera's own limits. Quality goes
  down to roughly 192 px of width, which is about as small as MediaPipe can
  still reliably spot a hand.

## Gestures

| Hand | Shape | Action |
| --- | --- | --- |
| Right | Open palm | Move the cursor |
| Right | Pinch index | Left click / drag |
| Right | Pinch middle | Right click / drag |
| Right | Pinch index + middle | Middle click |
| Right | Fist | Smooth scroll (both directions) |
| Left | Fist | Volume and brightness |
| Right | Thumb in palm | Browser Back (Alt+Left) |
| Right | V / peace sign | Fullscreen in media players and YouTube |
| Right | Horns | Pause all gestures until shown again |
| Right | Ring finger | Hold Alt+Tab |
| Left | Ring finger | Hold Ctrl+Tab |
| Left | Finger snap | Show / hide the skeleton |
| Both | Clap | Media play / pause |
| Both | Fists, then open palms | Toggle the on-screen keyboard |
| Both | Peace signs, held | Quit SlightMouse |

Which hand is "primary" can be swapped in Settings.

## Getting started

You need Python 3.10 or newer and a webcam.

```bash
python install.py
```

That creates `.venv`, downloads the libraries from PyPI and starts SlightMouse.
It only downloads once — running it again just starts the app. Use
`python install.py --update` to upgrade the libraries, or `--no-launch` to
install without starting.

If you'd rather do it by hand:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\pythonw.exe start_slightmouse_v4.pyw
```

On Linux or macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

Then find the tray icon, click it and choose **Settings…**. The four tabs are
General, Overlay, Camera and Gestures. Anything that can be applied without
restarting MediaPipe takes effect as soon as you save or release the slider.

To quit, use **Exit SlightMouse** in the tray menu, or hold both peace signs for
about a second.

## A few notes

- Windows is the main target. The overlay, cursor hiding, brightness control
  and camera privacy dot use Windows APIs directly. On Linux and macOS those
  parts degrade gracefully, so the app still starts and gesture input works,
  but the overlay may not be transparent or click-through and the privacy dot
  has no system equivalent.
- macOS needs Accessibility permission for `pynput` before it can move the
  cursor. On Wayland, global cursor control is restricted by the compositor;
  X11 works best.
- There is no Metal or Vulkan renderer here. The overlay is a plain Tk canvas
  and inference runs through MediaPipe on the CPU, which keeps the app small
  and avoids GPU driver issues.
- `assets/hand_landmarker.task` is the hand model used by MediaPipe. Leave it
  next to `mp_fast.py`.

## License

[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/) — share and
adapt it for non-commercial projects, give credit by linking back to this
repo, and don't use it commercially. The full text is in [LICENSE](LICENSE).

## Thanks

The original gesture set was inspired by TeleMouse. The code here has been
rewritten and expanded over time, but the idea of controlling a browser with a
fist and a pinch came from there.
