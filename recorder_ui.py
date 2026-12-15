"""Gesture recorder window.

Shows exactly what SlightMouse sees, lets you record a hand shape (pose) or a
hand movement (motion), name it, and bind an action.  Opened from the Gestures
tab with the **+ Record new gesture** button.

Recording controls
------------------
* **Space** starts and stops (click the preview first so it has focus).
* **Start delay** (default 2 s): after pressing Start you have that many
  seconds to put both hands in position; recording then begins automatically.
* **Hands-free**: hold both palms open to start, both fists to stop.

While this window is open SlightMouse pauses its own gestures and keeps the
real mouse cursor visible, so the UI can be used normally.
"""

import ctypes
import time
import tkinter as tk
from io import BytesIO
from tkinter import filedialog, messagebox

import config as cfgmod
import custom_gestures as cg
import gesture_recorder as rec
import actions
import overlay

try:
    from PIL import Image, ImageTk
except Exception:                      # Pillow missing: recording still works
    Image = ImageTk = None

PREVIEW_W, PREVIEW_H = 560, 315
TOLERANCES = [("strict", 0.20), ("normal", 0.28), ("loose", 0.38)]

CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17),
)


def _contrast(hex_color: str) -> str:
    try:
        r = int(hex_color[1:3], 16)
        g = int(hex_color[3:5], 16)
        b = int(hex_color[5:7], 16)
    except Exception:
        return "#ffffff"
    return "#000000" if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else "#ffffff"


def _dark_titlebar(win, dark: bool) -> None:
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        value = ctypes.c_int(1 if dark else 0)
        for attribute in (20, 19):
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    hwnd, attribute, ctypes.byref(value),
                    ctypes.sizeof(value)) == 0:
                break
    except Exception:
        pass


class RecorderWindow:
    def __init__(self, win, state, on_saved, on_closed):
        self.win = win
        self.state = state
        self.on_saved = on_saved
        self.on_closed = on_closed
        self.pal = cfgmod.palette()
        self._closed = False
        self._after = None
        self._count_after = None
        self._countdown_until = 0.0
        self._last_seq = -1
        self._hands = []
        self._state = "idle"
        self._samples = []
        self._spec = None
        self._spec_error = None
        self._review_points = []
        self._photo = None
        self._overlay_ids = []
        self._open_since = None
        self._fist_since = None
        self._last_hand_seen = time.time()

        self.hands_mode = tk.StringVar(value="auto")
        self.strict = tk.StringVar(value="normal")
        self.start_delay = tk.DoubleVar(
            value=float(state.get("start_delay", 2.0)))
        self.hands_free = tk.BooleanVar(value=False)
        self.action_type = tk.StringVar(value="url")
        self.target = tk.StringVar(value="")
        self._capturing = False
        self._mods = set()
        self._frames = []
        self._trim_start = 0
        self._trim_end = 0
        self._replay_index = 0
        self._playing = False
        self._play_after = None
        self._analyzed = False
        self.name = tk.StringVar(value="Gesture %d" % (
            len(state.get("gestures", {}).get("custom") or []) + 1))

        self._build()
        self._set_state("idle")
        rec.stop()
        rec.set_active(True)
        try:
            actions.release_all()
        except Exception:
            pass
        overlay.set_force_cursor(True)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<space>", self._on_space)
        win.bind("<KeyPress>", self._on_key_press)
        win.bind("<Escape>", self._on_escape)
        win.attributes("-topmost", True)
        win.lift()
        try:
            win.focus_force()
        except Exception:
            pass
        self.canvas.focus_set()
        self._after = win.after(50, self._poll)

    # ── layout ────────────────────────────────────────────────────────────────
    def _build(self):
        pal = self.pal
        win = self.win
        win.title("SlightMouse — Record gesture")
        win.configure(bg=pal["bg"])
        win.minsize(760, 700)
        win.update_idletasks()
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        width, height = 820, 840
        win.geometry("%dx%d+%d+%d" % (width, height,
                                      max(0, (sw - width) // 2),
                                      max(0, (sh - height) // 2 - 10)))
        _dark_titlebar(win, pal["bg"] == "#000000")

        head = tk.Frame(win, bg=pal["bg"], padx=24, pady=12)
        head.pack(fill="x")
        tk.Label(head, text="Record a gesture", bg=pal["bg"], fg=pal["fg"],
                 font=("Segoe UI Semibold", 17), anchor="w").pack(anchor="w")
        tk.Label(head, text="The preview shows exactly what SlightMouse sees.",
                 bg=pal["bg"], fg=pal["muted"], font=("Segoe UI", 9),
                 anchor="w").pack(anchor="w")

        body = tk.Frame(win, bg=pal["bg"], padx=24)
        body.pack(fill="both", expand=True)

        preview = tk.Frame(body, bg=pal["border"], padx=1, pady=1)
        preview.pack(anchor="w")
        self.canvas = tk.Canvas(preview, width=PREVIEW_W, height=PREVIEW_H,
                                bg="#000000", highlightthickness=0, bd=0)
        self.canvas.pack()
        self._img_item = self.canvas.create_image(0, 0, anchor="nw")
        self.canvas.create_text(PREVIEW_W // 2, PREVIEW_H // 2,
                                text="Waiting for the camera…",
                                fill=pal["muted"], font=("Segoe UI", 10),
                                tags="placeholder")

        self.status = tk.Label(body, text="", bg=pal["bg"], fg=pal["accent"],
                               font=("Segoe UI Semibold", 10), anchor="w",
                               justify="left", wraplength=760)
        self.status.pack(fill="x", pady=(8, 4))

        opts = tk.Frame(body, bg=pal["bg"])
        opts.pack(fill="x", pady=(2, 0))
        self.opts = opts

        # Replay / trim controls, hidden until a recording is stopped.
        self.trim_row = tk.Frame(body, bg=pal["bg"])
        self.trim_info = tk.Label(
            body, text="", bg=pal["bg"], fg=pal["muted"], font=("Segoe UI", 8),
            anchor="w")
        self.trim_scale = tk.Scale(
            self.trim_row, from_=0, to=1, orient="horizontal", showvalue=False,
            variable=tk.IntVar(value=0), bg=pal["accent"],
            troughcolor=pal.get("trough", pal["entry"]),
            activebackground=pal["accent"], highlightthickness=0, bd=0,
            sliderlength=14, width=8, length=240, cursor="hand2",
            command=lambda value: self._scrub(int(float(value))))
        self.trim_scale.pack(side="left", padx=(0, 6))
        for text, command in (("◀", lambda: self._step(-1)),
                              ("▶", lambda: self._step(1))):
            tk.Button(self.trim_row, text=text, command=command, bg=pal["card"],
                      fg=pal["fg"], activebackground=pal["hover"],
                      activeforeground=pal["fg"], relief="flat", bd=0,
                      padx=8, pady=3, cursor="hand2", takefocus=0,
                      font=("Segoe UI", 9)).pack(side="left", padx=(0, 4))
        for text, command in (("Set start", self._set_start),
                              ("Set end", self._set_end),
                              ("Analyze", self._analyze),
                              ("Play ▶", self._toggle_play),
                              ("Reset", self._reset_trim)):
            tk.Button(self.trim_row, text=text, command=command, bg=pal["card"],
                      fg=pal["fg"], activebackground=pal["hover"],
                      activeforeground=pal["fg"], relief="flat", bd=0,
                      padx=8, pady=3, cursor="hand2", takefocus=0,
                      font=("Segoe UI", 9)).pack(side="left", padx=(0, 4))

        tk.Label(opts, text="Hands", bg=pal["bg"], fg=pal["muted"],
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 8))
        for value, label in (("auto", "Auto"), ("right", "Right"),
                             ("left", "Left"), ("both", "Both")):
            tk.Radiobutton(
                opts, text=label, value=value, variable=self.hands_mode,
                bg=pal["bg"], fg=pal["fg"], selectcolor=pal["entry"],
                activebackground=pal["bg"], activeforeground=pal["fg"],
                highlightthickness=0, bd=0, font=("Segoe UI", 9),
                cursor="hand2", takefocus=0,
            ).pack(side="left", padx=(0, 12))

        tk.Label(opts, text="Strictness", bg=pal["bg"], fg=pal["muted"],
                 font=("Segoe UI", 9)).pack(side="left", padx=(18, 8))
        self._menu_button(opts, self.strict,
                          [("strict", "Strict"), ("normal", "Normal"),
                           ("loose", "Loose")], width=10).pack(side="left")

        checks = tk.Frame(body, bg=pal["bg"])
        checks.pack(fill="x", pady=(8, 0))
        tk.Label(checks, text="Start delay (seconds)", bg=pal["bg"],
                 fg=pal["muted"], font=("Segoe UI", 9)).pack(
            side="left", padx=(0, 8))
        tk.Spinbox(
            checks, from_=0.0, to=10.0, increment=0.5, format="%.1f",
            width=5, textvariable=self.start_delay, bg=pal["entry"],
            fg=pal["fg"], buttonbackground=pal["card"], relief="flat",
            highlightthickness=1, highlightbackground=pal["border"],
            font=("Segoe UI", 9)).pack(side="left")
        tk.Checkbutton(
            checks, text="Hands-free: both palms start, both fists stop",
            variable=self.hands_free, bg=pal["bg"], fg=pal["fg"],
            selectcolor=pal["entry"], activebackground=pal["bg"],
            activeforeground=pal["fg"], highlightthickness=0, bd=0,
            font=("Segoe UI", 9), cursor="hand2", takefocus=0,
        ).pack(side="left", padx=(24, 0))

        form = tk.Frame(body, bg=pal["bg"])
        form.pack(fill="x", pady=(10, 0))
        form.grid_columnconfigure(1, weight=1)

        tk.Label(form, text="Name", bg=pal["bg"], fg=pal["fg"],
                 font=("Segoe UI", 9), anchor="w").grid(
            row=0, column=0, sticky="w", pady=3)
        tk.Entry(form, textvariable=self.name, bg=pal["entry"], fg=pal["fg"],
                 insertbackground=pal["fg"], relief="flat",
                 highlightthickness=1, highlightbackground=pal["border"],
                 highlightcolor=pal["accent"], font=("Segoe UI", 9)).grid(
            row=0, column=1, columnspan=2, sticky="ew", pady=3)

        tk.Label(form, text="Action", bg=pal["bg"], fg=pal["fg"],
                 font=("Segoe UI", 9), anchor="w").grid(
            row=1, column=0, sticky="w", pady=3)
        self._menu_button(form, self.action_type, cfgmod.ACTION_TYPES,
                          width=30,
                          on_choose=lambda _v: self._update_action_row()
                          ).grid(row=1, column=1, sticky="w", pady=3)
        tk.Entry(form, textvariable=self.target, bg=pal["entry"], fg=pal["fg"],
                 insertbackground=pal["fg"], relief="flat",
                 highlightthickness=1, highlightbackground=pal["border"],
                 highlightcolor=pal["accent"], font=("Segoe UI", 9)).grid(
            row=2, column=1, sticky="ew", pady=3)
        self.browse_btn = tk.Button(
            form, text="Browse…", command=self._browse,
            bg=pal["card"], fg=pal["fg"], activebackground=pal["hover"],
            activeforeground=pal["fg"], relief="flat", bd=0,
            padx=12, pady=5, cursor="hand2", takefocus=0,
            font=("Segoe UI", 9))
        self.browse_btn.grid(row=2, column=2, padx=(8, 0))

        # Shortcut capture bar (only shown for the "send shortcut" action).
        self.capture_row = tk.Frame(form, bg=pal["bg"])
        self.capture_row.grid(row=3, column=1, columnspan=2,
                              sticky="ew", pady=(4, 0))
        self.capture_label = tk.Label(
            self.capture_row, text="No shortcut captured yet", bg=pal["bg"],
            fg=pal["muted"], font=("Segoe UI", 8), anchor="w")
        self.capture_label.pack(side="left", padx=(0, 8))
        self.capture_btn = tk.Button(
            self.capture_row, text="Capture keys…",
            command=self._start_capture, bg=pal["card"], fg=pal["fg"],
            activebackground=pal["hover"], activeforeground=pal["fg"],
            relief="flat", bd=0, padx=12, pady=4, cursor="hand2",
            takefocus=0, font=("Segoe UI", 9))
        self.capture_btn.pack(side="left")
        self._update_action_row()

        hint = tk.Label(
            body,
            text="Click the preview, then press Space. The start delay gives "
                 "you time to put both hands in position before recording "
                 "begins (0 = immediate). After stopping, trim the replay and "
                 "click Analyze before saving.",
            bg=pal["bg"], fg=pal["muted"], font=("Segoe UI", 8),
            anchor="w", justify="left", wraplength=760)
        hint.pack(fill="x", pady=(8, 0))

        foot = tk.Frame(win, bg=pal["bg"], padx=24, pady=14)
        foot.pack(fill="x")
        self.start_btn = self._button(foot, "Start recording (Space)",
                                      self._toggle, accent=True)
        self.start_btn.pack(side="left")
        self.save_btn = self._button(foot, "Save gesture", self._save,
                                     accent=True)
        self.save_btn.pack(side="right")
        self._button(foot, "Cancel", self.close).pack(side="right", padx=(0, 8))

    def _button(self, parent, text, command, accent=False):
        pal = self.pal
        bg = pal["accent"] if accent else pal["card"]
        fg = _contrast(pal["accent"]) if accent else pal["fg"]
        return tk.Button(
            parent, text=text, command=command, bg=bg, fg=fg,
            activebackground=pal["hover"], activeforeground=pal["fg"],
            relief="flat", bd=0, padx=16, pady=7, cursor="hand2",
            font=("Segoe UI Semibold", 9), takefocus=0,
        )

    def _menu_button(self, parent, var, options, width=22, on_choose=None):
        pal = self.pal
        labels = dict(options)
        btn = tk.Menubutton(
            parent, text=labels.get(var.get(), var.get()), bg=pal["entry"],
            fg=pal["fg"], activebackground=pal["hover"],
            activeforeground=pal["fg"], relief="flat", bd=0, padx=10, pady=5,
            anchor="w", width=width, cursor="hand2", highlightthickness=1,
            highlightbackground=pal["border"], font=("Segoe UI", 9),
            takefocus=0,
        )
        menu = tk.Menu(btn, tearoff=0, bg=pal["panel"], fg=pal["fg"],
                       activebackground=pal["accent"],
                       activeforeground=_contrast(pal["accent"]), bd=0)

        def choose(value, label):
            var.set(value)
            btn.configure(text=label)
            if on_choose is not None:
                on_choose(value)

        for value, label in options:
            menu.add_command(label=label,
                             command=lambda v=value, l=label: choose(v, l))
        btn.configure(menu=menu)
        return btn

    # ── state ─────────────────────────────────────────────────────────────────
    def _set_state(self, state):
        self._state = state
        if state == "recording":
            self.start_btn.configure(text="Stop (Space)")
        elif state == "countdown":
            self.start_btn.configure(text="Cancel countdown")
        elif state == "review":
            self.start_btn.configure(text="Record again (Space)")
        else:
            self.start_btn.configure(text="Start recording (Space)")
        ok = state == "review" and self._analyzed and self._spec is not None
        self.save_btn.configure(state="normal" if ok else "disabled")
        if state == "idle":
            self.status.configure(text="Press Space to start recording.",
                                  fg=self.pal["accent"])
        elif state == "recording":
            self.status.configure(text="Recording…", fg=self.pal["danger"])
        self.canvas.focus_set()

    def _toggle(self):
        if self._state == "recording":
            rec.stop()   # the UI waits for the frame queue to drain
        elif self._state == "countdown":
            self._cancel_countdown()
            self._set_state("idle")
        elif self._state == "review":
            self._begin()
        else:
            self._start_countdown()

    def _on_space(self, _event):
        if self._capturing:
            return None
        focus = self.win.focus_get()
        if isinstance(focus, (tk.Entry, tk.Text)):
            return None
        self._toggle()
        return "break"

    # ── keyboard shortcut capture ─────────────────────────────────────────────
    _KEY_NAMES = {
        "Control_L": "ctrl", "Control_R": "ctrl",
        "Shift_L": "shift", "Shift_R": "shift",
        "Alt_L": "alt", "Alt_R": "alt",
        "Win_L": "win", "Win_R": "win", "Super_L": "win", "Super_R": "win",
        "Return": "enter", "Escape": "esc", "BackSpace": "backspace",
        "Delete": "delete", "Insert": "insert", "Home": "home", "End": "end",
        "Prior": "page_up", "Next": "page_down",
        "space": "space", "Tab": "tab", "Caps_Lock": "capslock",
    }

    def _update_action_row(self):
        if not hasattr(self, "capture_row"):
            return
        if self.action_type.get() == "hotkey":
            self.capture_row.grid()
            self.browse_btn.configure(text="Capture…")
            if not self._capturing:
                text = self.target.get()
                self.capture_label.configure(
                    text=("Shortcut: " + text) if text
                    else "No shortcut captured yet",
                    fg=self.pal["fg"] if text else self.pal["muted"])
        else:
            self._capturing = False
            self.browse_btn.configure(text="Browse…")
            self.capture_row.grid_remove()

    def _start_capture(self):
        self._capturing = True
        self._mods = set()
        self.capture_label.configure(
            text="Press the keys now (e.g. Ctrl+Shift+S)…",
            fg=self.pal["accent"])
        self.capture_btn.configure(text="Listening…")
        self.canvas.focus_set()

    def _on_key_press(self, event):
        if not self._capturing:
            return None
        keysym = event.keysym
        if keysym in self._KEY_NAMES and self._KEY_NAMES[keysym] in (
                "ctrl", "alt", "shift", "win"):
            self._mods.add(self._KEY_NAMES[keysym])
            return "break"
        if keysym == "Escape":
            self._capturing = False
            self.capture_btn.configure(text="Capture keys…")
            self.capture_label.configure(text="Cancelled", fg=self.pal["muted"])
            return "break"
        key = self._KEY_NAMES.get(keysym, keysym.lower())
        order = [name for name in ("ctrl", "alt", "shift", "win")
                 if name in self._mods]
        spec = "+".join(order + [key])
        self._capturing = False
        self.target.set(spec)
        self.capture_btn.configure(text="Capture keys…")
        self.capture_label.configure(text="Shortcut: " + spec,
                                     fg=self.pal["accent"])
        self.canvas.focus_set()
        return "break"

    def _on_escape(self, _event=None):
        if self._capturing:
            self._capturing = False
            self.capture_btn.configure(text="Capture keys…")
            self.capture_label.configure(text="Cancelled",
                                         fg=self.pal["muted"])
            return "break"
        self.close()
        return "break"

    def _start_countdown(self):
        try:
            delay = max(0.0, min(10.0, float(self.start_delay.get())))
        except Exception:
            delay = 2.0
        if delay <= 0.05:
            self._begin()
            return
        self._countdown_until = time.time() + delay
        self._set_state("countdown")
        self._countdown_tick()

    def _countdown_tick(self):
        if self._closed or self._state != "countdown":
            return
        remaining = self._countdown_until - time.time()
        if remaining <= 0:
            self._begin()
            return
        self.status.configure(
            text="Recording starts in %.1f s…" % remaining,
            fg=self.pal["accent"])
        self._count_after = self.win.after(100, self._countdown_tick)

    def _cancel_countdown(self):
        if self._count_after is not None:
            try:
                self.win.after_cancel(self._count_after)
            except Exception:
                pass
            self._count_after = None

    def _begin(self):
        self._cancel_countdown()
        rec.start(auto_stop_after=8.0)
        self._samples = []
        self._spec = None
        self._spec_error = None
        self._review_points = []
        self._last_hand_seen = time.time()
        self._open_since = self._fist_since = None
        self._analyzed = False
        for item in self._overlay_ids:
            self.canvas.delete(item)
        self._overlay_ids = []
        self._hide_trim()
        self._set_state("recording")

    def _finish(self):
        if self._state != "recording":
            return
        rec.stop()
        self._samples = rec.samples_copy()
        self._frames = rec.frames_copy()
        self._trim_start = 0
        self._trim_end = max(0, len(self._frames) - 1)
        self._replay_index = self._trim_end
        self._analyzed = False
        self._spec = None
        self._spec_error = None
        self._set_state("review")
        self._show_trim()
        if self._frames:
            self.status.configure(
                text="Trim the replay if needed, then click Analyze.",
                fg=self.pal["accent"])
            self._show_replay(self._replay_index)
        else:
            self._analyze()

    def _effective_samples(self):
        if not self._frames:
            return self._samples
        start_t = self._frames[self._trim_start][0]
        end_t = self._frames[self._trim_end][0]
        return [frame for frame in self._samples
                if start_t <= frame["t"] <= end_t]

    def _clear_analysis(self):
        """Trim changed: the old analysis no longer applies."""
        self._analyzed = False
        self._spec = None
        self._spec_error = None
        self._set_state("review")
        self.status.configure(
            text="Trim changed — click Analyze to use this clip.",
            fg=self.pal["accent"])
        for item in self._overlay_ids:
            self.canvas.delete(item)
        self._overlay_ids = []

    def _analyze(self):
        """Analyze the trimmed range and make the gesture ready to save."""
        if self._state != "review":
            return
        value = self.target.get().strip() or "x"
        action = {"type": self.action_type.get(), "value": value}
        tolerance = dict(TOLERANCES).get(self.strict.get(), 0.28)
        self._spec, self._spec_error = rec.build_spec(
            self._effective_samples(), self.name.get(),
            self.hands_mode.get(), action, tolerance)
        self._analyzed = self._spec is not None
        self._set_state("review")
        if self._spec_error:
            self.status.configure(text=self._spec_error, fg=self.pal["danger"])
        else:
            self.status.configure(text=self._summary(), fg=self.pal["accent"])
        self._show_replay(self._replay_index)

    def _show_trim(self):
        if not self._frames:
            return
        count = len(self._frames)
        self.trim_scale.configure(to=count - 1)
        self.trim_row.pack(before=self.opts, fill="x", pady=(6, 2))
        self.trim_info.pack(before=self.opts, fill="x")
        self._update_trim_info()

    def _hide_trim(self):
        self._playing = False
        if self._play_after is not None:
            try:
                self.win.after_cancel(self._play_after)
            except Exception:
                pass
            self._play_after = None
        self.trim_row.pack_forget()
        self.trim_info.pack_forget()

    def _update_trim_info(self):
        if not self._frames:
            return
        count = len(self._frames)
        first, last = self._frames[0][0], self._frames[-1][0]
        start = self._frames[self._trim_start][0] - first
        end = self._frames[self._trim_end][0] - first
        now = self._frames[self._replay_index][0] - first
        self.trim_info.configure(
            text="Frame %d/%d · %.1f s | keep %.1f s .. %.1f s (%.1f s)"
                 % (self._replay_index + 1, count, now, start, end,
                    (last - first)))

    def _scrub(self, index):
        if not self._frames:
            return
        self._replay_index = max(0, min(len(self._frames) - 1, index))
        self._show_replay(self._replay_index)
        self._update_trim_info()

    def _step(self, delta):
        self._scrub(self._replay_index + delta)

    def _set_start(self):
        self._trim_start = min(self._replay_index, self._trim_end - 1)
        self._trim_start = max(0, self._trim_start)
        self._update_trim_info()
        self._clear_analysis()

    def _set_end(self):
        self._trim_end = max(self._replay_index, self._trim_start + 1)
        self._trim_end = min(len(self._frames) - 1, self._trim_end)
        self._update_trim_info()
        self._clear_analysis()

    def _reset_trim(self):
        self._trim_start = 0
        self._trim_end = max(0, len(self._frames) - 1)
        self._update_trim_info()
        self._clear_analysis()

    def _toggle_play(self):
        if not self._frames:
            return
        self._playing = not self._playing
        if self._playing:
            if not (self._trim_start <= self._replay_index <= self._trim_end):
                self._replay_index = self._trim_start
            self._play_tick()
        elif self._play_after is not None:
            try:
                self.win.after_cancel(self._play_after)
            except Exception:
                pass
            self._play_after = None

    def _play_tick(self):
        if not self._playing or self._closed:
            return
        span = self._trim_end - self._trim_start + 1
        self._replay_index = self._trim_start + (
            (self._replay_index - self._trim_start + 1) % span)
        self._scrub(self._replay_index)
        self._play_after = self.win.after(100, self._play_tick)

    def _show_replay(self, index):
        if Image is None or not self._frames:
            return
        try:
            stamp, jpeg = self._frames[index]
            image = Image.open(BytesIO(jpeg)).convert("RGB")
            image = image.resize((PREVIEW_W, PREVIEW_H), Image.BILINEAR)
            self._photo = ImageTk.PhotoImage(image)
            self.canvas.itemconfigure(self._img_item, image=self._photo)
            self.canvas.delete("placeholder")
            for item in self._overlay_ids:
                self.canvas.delete(item)
            self._overlay_ids = []
            closest = (min(self._samples,
                           key=lambda frame: abs(frame["t"] - stamp),
                           default=None) if self._analyzed else None)
            if closest is not None:
                for role, data in closest["hands"].items():
                    colour = (self.pal["accent"] if role == "Right"
                              else "#ffd60a")
                    x, y = data["x"] * PREVIEW_W, data["y"] * PREVIEW_H
                    self._overlay_ids.append(self.canvas.create_oval(
                        x - 4, y - 4, x + 4, y + 4, fill=colour, outline=""))
                    self._overlay_ids.append(self.canvas.create_text(
                        x, y + 12,
                        text="%s · %d bent" % (role[0], len(data["bent"])),
                        fill=colour, font=("Segoe UI", 8)))
        except Exception:
            pass

    def _build_spec(self):
        return self._build_spec_from(self._effective_samples())

    def _build_spec_from(self, samples):
        value = self.target.get().strip() or "x"
        action = {"type": self.action_type.get(), "value": value}
        tolerance = dict(TOLERANCES).get(self.strict.get(), 0.28)
        return rec.build_spec(samples, self.name.get(),
                              self.hands_mode.get(), action, tolerance)

    def _summary(self):
        spec = self._spec
        if spec is None:
            return ""
        if len(spec["hands"]) == 2:
            who = "Both hands"
        else:
            who = "Right hand" if spec["hands"][0] == "right" else "Left hand"
        if spec["kind"] == "motion":
            what = "motion · %.2f s" % spec["duration"]
        else:
            what = "pose · hold %.1f s" % spec["hold"]
        poses = " / ".join(cg.describe_pose(spec["pose"][hand])
                           for hand in spec["hands"])
        return "Recorded: %s · %s · %s" % (who, what, poses)

    # ── preview ───────────────────────────────────────────────────────────────
    def _poll(self):
        if self._closed:
            return
        data = rec.get_preview()
        replaying = self._state == "review" and bool(self._frames)
        if data and not replaying:
            frame, hands, seq = data
            if seq != self._last_seq:
                self._last_seq = seq
                self._hands = hands
                self._draw_frame(frame)
                if self._state != "recording":
                    self._draw_hands(hands)
                self._hands_free_tick(hands)
        self._tick()
        if (self._state == "recording" and not rec.is_recording()
                and rec.pending_frames() == 0):
            self._finish()
        if not self._closed:
            self._after = self.win.after(50, self._poll)

    def _tick(self):
        now = time.time()
        if self._state == "recording":
            hands = [h for h in self._hands if h[4]]
            if hands:
                self._last_hand_seen = now
            elif now - self._last_hand_seen > 1.2:
                rec.stop()
                return
            self.status.configure(
                text="Recording… %.1f s — press Space to stop." % float(
                    rec.snapshot().get("elapsed") or 0.0),
                fg=self.pal["danger"])

    def _hands_free_tick(self, hands):
        if not self.hands_free.get() or self._state not in ("idle", "recording"):
            self._open_since = self._fist_since = None
            return
        facing = [h for h in hands if h[4]]
        roles = {h[0] for h in facing}
        now = time.time()
        if self._state == "idle":
            if roles == {"Right", "Left"} and all(len(h[2]) == 0 for h in facing):
                if self._open_since is None:
                    self._open_since = now
                elif now - self._open_since >= 1.2:
                    self._begin()
            else:
                self._open_since = None
        else:
            if roles == {"Right", "Left"} and all(len(h[2]) == 4 for h in facing):
                if self._fist_since is None:
                    self._fist_since = now
                elif now - self._fist_since >= 1.0:
                    rec.stop()
            else:
                self._fist_since = None

    def _draw_frame(self, frame):
        if Image is None:
            return
        try:
            rgb = frame[:, :, ::-1].copy()
            image = Image.fromarray(rgb).resize(
                (PREVIEW_W, PREVIEW_H), Image.BILINEAR)
            self._photo = ImageTk.PhotoImage(image)
            self.canvas.itemconfigure(self._img_item, image=self._photo)
            self.canvas.delete("placeholder")
        except Exception:
            pass

    def _draw_hands(self, hands):
        for item in self._overlay_ids:
            self.canvas.delete(item)
        self._overlay_ids = []
        pal = self.pal
        for role, points, bent, _pinch, facing in hands:
            if len(points) < 21:
                continue
            colour = pal["accent"] if role == "Right" else "#ffd60a"
            xy = [(x * PREVIEW_W, y * PREVIEW_H) for x, y in points]
            for a, b in CONNECTIONS:
                self._overlay_ids.append(self.canvas.create_line(
                    xy[a][0], xy[a][1], xy[b][0], xy[b][1],
                    fill=colour, width=2))
            for x, y in xy:
                self._overlay_ids.append(self.canvas.create_oval(
                    x - 2, y - 2, x + 2, y + 2, fill=colour, outline=""))
            if bent or not facing:
                text = ("%d bent" % len(bent) if bent else "0 bent")
                if not facing:
                    text += " · back"
                self._overlay_ids.append(self.canvas.create_text(
                    xy[0][0], xy[0][1] + 12, text=text,
                    fill=colour, font=("Segoe UI", 8)))
        if self._state == "review" and self._review_points:
            for hand, x, y in self._review_points:
                colour = pal["accent"] if hand == "right" else "#ffd60a"
                self._overlay_ids.append(self.canvas.create_oval(
                    x * PREVIEW_W - 1.5, y * PREVIEW_H - 1.5,
                    x * PREVIEW_W + 1.5, y * PREVIEW_H + 1.5,
                    fill=colour, outline=""))

    # ── save / close ──────────────────────────────────────────────────────────
    def _browse(self):
        atype = self.action_type.get()
        if atype == "hotkey":
            self._start_capture()
        elif atype == "path":
            path = filedialog.askopenfilename(
                parent=self.win, title="Choose an app, file or folder")
            if path:
                self.target.set(path.replace("/", "\\"))
        else:
            messagebox.showinfo(
                "SlightMouse", "Type the target, e.g. youtube.com or "
                "ctrl+shift+s.", parent=self.win)

    def _save(self):
        value = self.target.get().strip()
        if not value:
            messagebox.showwarning("SlightMouse",
                                   "Enter a target for the action.",
                                   parent=self.win)
            return
        spec, error = self._build_spec()
        if error or spec is None:
            messagebox.showwarning("SlightMouse", error or "Nothing recorded.",
                                   parent=self.win)
            return
        self.state.setdefault("gestures", {}).setdefault("custom", []).append(spec)
        try:
            self.on_saved()
        except Exception:
            pass
        self.close()

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._cancel_countdown()
        self._hide_trim()
        if self._after is not None:
            try:
                self.win.after_cancel(self._after)
            except Exception:
                pass
            self._after = None
        rec.set_active(False)
        try:
            actions.release_all()
        except Exception:
            pass
        overlay.set_force_cursor(False)
        try:
            self.win.destroy()
        finally:
            try:
                self.on_closed()
            except Exception:
                pass



def open_recorder(parent, state, on_saved, on_closed):
    win = tk.Toplevel(parent)
    return RecorderWindow(win, state, on_saved, on_closed)
