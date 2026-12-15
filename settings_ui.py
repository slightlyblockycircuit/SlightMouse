"""Tk settings window for SlightMouse.

Opened on demand from the tray icon (or the ``--settings`` command) and closed
again afterwards — there is never a window sitting around while you use the
app.  The window is built and destroyed entirely on the overlay's Tk thread.

The theme always follows Windows (there is no appearance override).  Colours
come from ``config.palette`` so the window, the overlay and the tray stay in
sync.
"""

import copy
import ctypes
import os
import tkinter as tk
from tkinter import colorchooser, messagebox

import camera_caps
import config as cfgmod
import preview_widget
import shortcuts

TABS = [
    ("general", "General"),
    ("overlay", "Overlay"),
    ("camera", "Camera"),
    ("gestures", "Gestures"),
]

PATTERN_LABELS = dict(cfgmod.CUSTOM_PATTERNS)
ACTION_LABELS = dict(cfgmod.ACTION_TYPES)


def _contrast(hex_color: str) -> str:
    try:
        r = int(hex_color[1:3], 16)
        g = int(hex_color[3:5], 16)
        b = int(hex_color[5:7], 16)
    except Exception:
        return "#ffffff"
    return "#000000" if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else "#ffffff"


def _dark_titlebar(win, dark: bool) -> None:
    """Ask DWM for a dark title bar (Windows 10 20H1+ / 11)."""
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


class SettingsWindow:
    def __init__(self, win, cfg, on_save, on_closed, on_live=None):
        self.win = win
        self.state = copy.deepcopy(cfg)
        self.on_save = on_save
        self.on_closed = on_closed
        self.on_live = on_live
        self.tab = "general"
        self.pal = cfgmod.palette()
        self._closed = False
        self._recorder = None
        self.preview = None
        self._caps = camera_caps.probe()
        self._make_vars()

        win.title("SlightMouse Settings")
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.configure(bg=self.pal["bg"])
        win.minsize(560, 420)
        self._center(760, 900)
        win.bind("<Escape>", lambda _e: self.close())
        win.bind("<Control-s>", lambda _e: self._save())
        win.attributes("-topmost", True)
        self._build()
        win.lift()
        try:
            win.focus_force()
        except Exception:
            pass

    # ── layout ────────────────────────────────────────────────────────────────
    def _center(self, w, h):
        self.win.update_idletasks()
        sw = self.win.winfo_screenwidth()
        sh = self.win.winfo_screenheight()
        # Never let the initial geometry hang off a smaller display; the
        # content area scrolls, so a short window still shows everything.
        w = min(w, max(320, sw - 40))
        h = min(h, max(320, sh - 80))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 20)
        self.win.geometry("%dx%d+%d+%d" % (w, h, x, y))

    # ── scrolling ────────────────────────────────────────────────────────────
    def _on_body_configure(self, _event=None):
        try:
            self.body_canvas.configure(scrollregion=self.body_canvas.bbox("all"))
        except Exception:
            pass

    def _on_canvas_configure(self, event=None):
        canvas = getattr(self, "body_canvas", None)
        if canvas is None:
            return
        try:
            # Follow the visible width instead of forcing the body's requested
            # width, so shrinking the window never pushes widgets out of view.
            width = event.width if event is not None else canvas.winfo_width()
            canvas.itemconfigure(self._body_window, width=width)
            self._on_body_configure()
        except Exception:
            pass  # widget torn down mid-rebuild

    def _wheel(self, event):
        # Let sliders and text fields keep their own wheel behaviour.
        if isinstance(event.widget, (tk.Scale, tk.Entry, tk.Spinbox,
                                     tk.Listbox, tk.Text)):
            return
        canvas = getattr(self, "body_canvas", None)
        if canvas is None:
            return
        try:
            step = -1 if int(event.delta) > 0 else 1
            canvas.yview_scroll(step, "units")
        except Exception:
            pass

    def _toggle_startup(self):
        wanted = bool(self.v["autostart"].get())
        try:
            ok = shortcuts.set_autostart(wanted)
        except Exception:
            ok = False
        if not ok:
            self.v["autostart"].set(not wanted)
            messagebox.showerror(
                "SlightMouse",
                "Could not change the startup shortcut.\n"
                "Check that your login folder is writable.", parent=self.win)

    def _toggle_desktop(self):
        wanted = bool(self.v["desktop_icon"].get())
        try:
            ok = shortcuts.set_desktop_shortcut(wanted)
        except Exception:
            ok = False
        if not ok:
            self.v["desktop_icon"].set(not wanted)
            messagebox.showerror(
                "SlightMouse",
                "Could not change the desktop shortcut.\n"
                "Check that your desktop folder is writable.", parent=self.win)

    def _make_vars(self):
        s = self.state
        self.v = {
            "hand": tk.StringVar(value=s["primary_hand"]),
            "scale": tk.DoubleVar(value=s["overlay"]["scale"]),
            "skel_color": tk.StringVar(value=s["overlay"]["color"]),
            "ci_on": tk.BooleanVar(value=s["camera_indicator"]["enabled"]),
            "ci_color": tk.StringVar(value=s["camera_indicator"]["color"]),
            "dot_on": tk.BooleanVar(value=s["status_dot"]["enabled"]),
            "dot_color": tk.StringVar(value=s["status_dot"]["color"]),
            "det": tk.DoubleVar(value=s["detection_confidence"]),
            "quality": tk.DoubleVar(value=max(
                camera_caps.min_quality(self._caps["width"]),
                s["camera_quality"])),
            "fps": tk.DoubleVar(value=(
                self._caps["fps"] if float(s.get("fps_limit", 0) or 0) <= 0
                else min(self._caps["fps"], float(s["fps_limit"])))),
            "gpu_on": tk.BooleanVar(value=bool(s.get("gpu_delegate", True))),
            "mp_threads": tk.DoubleVar(value=float(s.get("mp_threads", 0) or 0)),
            "sleep_on": tk.BooleanVar(value=float(s.get("sleep_after", 0)) > 0),
            "sleep_text": tk.StringVar(
                value=cfgmod.format_duration(s.get("sleep_after", 0))),
            "sleep_probe_fps": tk.DoubleVar(value=min(
                self._caps["fps"],
                max(1.0, float(s.get("sleep_probe_fps", 2.0) or 2.0)))),
            "clap_sensitivity": tk.StringVar(
                value=s.get("clap_sensitivity", "loose")),
            "autostart": tk.BooleanVar(value=shortcuts.autostart_enabled()),
            "desktop_icon": tk.BooleanVar(
                value=shortcuts.desktop_shortcut_exists()),
        }
        disabled = set(s["gestures"]["disabled"])
        self.v["builtin"] = {
            key: tk.BooleanVar(value=key not in disabled)
            for key, _label in cfgmod.BUILTIN_GESTURES
        }

    def _sync(self):
        s = self.state
        v = self.v
        s["primary_hand"] = v["hand"].get()
        s["overlay"]["scale"] = round(float(v["scale"].get()), 2)
        s["overlay"]["color"] = v["skel_color"].get()
        s["camera_indicator"]["enabled"] = bool(v["ci_on"].get())
        s["camera_indicator"]["color"] = v["ci_color"].get()
        s["status_dot"]["enabled"] = bool(v["dot_on"].get())
        s["status_dot"]["color"] = v["dot_color"].get()
        s["detection_confidence"] = round(float(v["det"].get()), 2)
        s["gpu_delegate"] = bool(v["gpu_on"].get())
        s["mp_threads"] = int(round(float(v["mp_threads"].get())))
        s["camera_quality"] = round(float(v["quality"].get()), 3)
        chosen_fps = round(float(v["fps"].get()), 1)
        # Sitting at the top of the slider means "use whatever the camera can".
        s["fps_limit"] = (0.0 if chosen_fps >= self._caps["fps"] - 0.1
                          else chosen_fps)
        s["sleep_after"] = (cfgmod.parse_duration(v["sleep_text"].get())
                            if v["sleep_on"].get() else 0.0)
        s["sleep_probe_fps"] = round(
            min(self._caps["fps"], max(1.0, float(v["sleep_probe_fps"].get()))), 1)
        s["clap_sensitivity"] = v["clap_sensitivity"].get()
        s["gestures"]["disabled"] = [
            key for key, var in v["builtin"].items() if not var.get()
        ]

    def _rebuild(self):
        if self._closed:
            return
        self._sync()
        self._build()

    def _build(self):
        if self.preview is not None:
            self.preview.destroy()
            self.preview = None
        pal = self.pal = cfgmod.palette()
        self.win.configure(bg=pal["bg"])
        for child in self.win.winfo_children():
            child.destroy()
        _dark_titlebar(self.win, pal["bg"] == "#000000")

        head = self._head = tk.Frame(self.win, bg=pal["bg"], padx=24, pady=14)
        head.pack(fill="x")
        tk.Label(head, text="SlightMouse", bg=pal["bg"], fg=pal["fg"],
                 font=("Segoe UI Semibold", 19), anchor="w").pack(anchor="w")
        tk.Label(head, text="Gesture control settings", bg=pal["bg"],
                 fg=pal["muted"], font=("Segoe UI", 9),
                 anchor="w").pack(anchor="w")

        bar = self._bar = tk.Frame(self.win, bg=pal["bg"], padx=22)
        bar.pack(fill="x")
        for key, label in TABS:
            active = key == self.tab
            tk.Button(
                bar, text=label, command=lambda k=key: self._switch(k),
                bg=pal["accent"] if active else pal["panel"],
                fg=_contrast(pal["accent"]) if active else pal["fg"],
                activebackground=pal["hover"], activeforeground=pal["fg"],
                relief="flat", bd=0, padx=16, pady=7, cursor="hand2",
                font=("Segoe UI Semibold", 10),
            ).pack(side="left", padx=(0, 6))

        # Header, tab bar and footer stay fixed; only the tab body scrolls,
        # so a short window can still show every setting.
        shell = tk.Frame(self.win, bg=pal["bg"])
        shell.pack(fill="both", expand=True)
        self.body_canvas = tk.Canvas(shell, bg=pal["bg"],
                                     highlightthickness=0)
        self.body_canvas.pack(side="left", fill="both", expand=True)
        vbar = tk.Scrollbar(shell, orient="vertical",
                            command=self.body_canvas.yview)
        vbar.pack(side="right", fill="y")
        self.body_canvas.configure(yscrollcommand=vbar.set)
        self.body = tk.Frame(self.body_canvas, bg=pal["bg"], padx=22, pady=12)
        self._body_window = self.body_canvas.create_window(
            (0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", self._on_body_configure)
        self.body_canvas.bind("<Configure>", self._on_canvas_configure)
        self.win.bind("<MouseWheel>", self._wheel)
        self.win.bind("<Button-4>", lambda _e: self.body_canvas.yview_scroll(
            -1, "units"))
        self.win.bind("<Button-5>", lambda _e: self.body_canvas.yview_scroll(
            1, "units"))

        foot = self._foot = tk.Frame(self.win, bg=pal["bg"], padx=22, pady=14)
        foot.pack(fill="x")
        self._button(foot, "Save", self._save, accent=True).pack(side="right")
        self._button(foot, "Cancel", self.close).pack(side="right", padx=(0, 8))
        self._button(foot, "Reset to defaults", self._reset).pack(side="left")
        self._button(foot, "Check for updates", self._check_updates).pack(side="left", padx=(8, 0))
        self.update_status = tk.Label(
            foot, text="", bg=pal["bg"], fg=pal["muted"],
            font=("Segoe UI", 8), anchor="w")
        self.update_status.pack(side="left", padx=(10, 0))

        self._render_tab()
        self._fit_minsize()

    def _fit_minsize(self):
        """Never let the window shrink below its fixed rows (tabs + footer)."""
        try:
            self.win.update_idletasks()
            need = max(self._head.winfo_reqwidth(),
                       self._bar.winfo_reqwidth(),
                       self._foot.winfo_reqwidth())
            self.win.minsize(max(560, need + 8), 420)
        except Exception:
            pass

    def _render_tab(self):
        if self.preview is not None:
            self.preview.destroy()
            self.preview = None
        for child in self.body.winfo_children():
            child.destroy()
        {
            "general": self._tab_general,
            "overlay": self._tab_overlay,
            "camera": self._tab_camera,
            "gestures": self._tab_gestures,
        }[self.tab]()
        canvas = getattr(self, "body_canvas", None)
        if canvas is not None:
            canvas.yview_moveto(0)
            self._on_body_configure()

    def _switch(self, tab):
        self.tab = tab
        self._rebuild()

    def _check_updates(self):
        """Check GitHub for a newer version; offer to install it."""
        import updater
        self.update_status.configure(text="Checking...")
        self.update_status.update_idletasks()

        def done(available, remote):
            def on_ui():
                if not available:
                    self.update_status.configure(
                        text=("Up to date - %s" % updater.VERSION) if remote
                        else "Check failed - is gh logged in?")
                    return
                self.update_status.configure(text="Update available: %s" % remote)
                if messagebox.askyesno(
                        "SlightMouse update",
                        "A newer version (%s) is available.\nUpdate now? "
                        "The app will restart and your settings will be kept."
                        % remote, parent=self.win):
                    ok, msg = updater.apply()
                    self.update_status.configure(text=msg)
            try:
                self.win.after(0, on_ui)
            except Exception:
                pass
        updater.check_async(done)

    def _reset(self):
        if not messagebox.askyesno("SlightMouse", "Reset every setting to its default?",
                                   parent=self.win):
            return
        if self._recorder is not None:
            try:
                self._recorder.close()
            except Exception:
                pass
            self._recorder = None
        self.state = copy.deepcopy(cfgmod.DEFAULTS)
        self._make_vars()
        self._build()

    # ── small widgets ─────────────────────────────────────────────────────────
    def _section(self, text):
        tk.Label(self.body, text=text.upper(), bg=self.pal["bg"],
                 fg=self.pal["accent"], font=("Segoe UI Semibold", 8),
                 anchor="w").pack(fill="x", pady=(6, 4))

    def _card(self):
        pal = self.pal
        frame = tk.Frame(self.body, bg=pal["panel"], padx=14, pady=12,
                         highlightthickness=1, highlightbackground=pal["border"])
        frame.pack(fill="x", pady=(0, 4))
        return frame

    def _hint(self, parent, text):
        label = tk.Label(
            parent, text=text, bg=parent.cget("bg"), fg=self.pal["muted"],
            font=("Segoe UI", 8), anchor="w", justify="left",
            wraplength=600)
        # Re-wrap to the real width so the text never runs past the window.
        label.bind("<Configure>", lambda e: label.configure(
            wraplength=max(200, e.width - 4)))
        label.pack(fill="x", pady=(6, 0))
        return label

    def _button(self, parent, text, command, accent=False):
        pal = self.pal
        bg = pal["accent"] if accent else pal["card"]
        fg = _contrast(pal["accent"]) if accent else pal["fg"]
        return tk.Button(
            parent, text=text, command=command, bg=bg, fg=fg,
            activebackground=pal["hover"], activeforeground=pal["fg"],
            relief="flat", bd=0, padx=16, pady=7, cursor="hand2",
            font=("Segoe UI Semibold", 9),
        )

    def _check(self, parent, text, var):
        pal = self.pal
        return tk.Checkbutton(
            parent, text=text, variable=var, bg=parent.cget("bg"), fg=pal["fg"],
            selectcolor=pal["entry"], activebackground=parent.cget("bg"),
            activeforeground=pal["fg"], highlightthickness=0, bd=0,
            font=("Segoe UI", 9), anchor="w", cursor="hand2",
        )

    def _radios(self, parent, var, options):
        pal = self.pal
        holder = tk.Frame(parent, bg=parent.cget("bg"))
        for value, label in options:
            tk.Radiobutton(
                holder, text=label, value=value, variable=var,
                bg=parent.cget("bg"), fg=pal["fg"], selectcolor=pal["entry"],
                activebackground=parent.cget("bg"), activeforeground=pal["fg"],
                highlightthickness=0, bd=0, font=("Segoe UI", 9),
                anchor="w", cursor="hand2",
            ).pack(side="left", padx=(0, 18))
        return holder

    def _row(self, parent, label, widget):
        pal = self.pal
        row = tk.Frame(parent, bg=parent.cget("bg"))
        row.pack(fill="x", pady=5)
        tk.Label(row, text=label, width=22, anchor="w", bg=parent.cget("bg"),
                 fg=pal["fg"], font=("Segoe UI", 9)).pack(side="left")
        widget.pack(side="left", fill="x", expand=True)
        return row

    def _slider(self, parent, label, var, low, high, step, formatter,
                on_commit=None):
        pal = self.pal
        wrap = tk.Frame(parent, bg=parent.cget("bg"))
        wrap.pack(fill="x", pady=(8, 2))
        top = tk.Frame(wrap, bg=parent.cget("bg"))
        top.pack(fill="x")
        tk.Label(top, text=label, bg=parent.cget("bg"), fg=pal["fg"],
                 font=("Segoe UI", 9), anchor="w").pack(side="left")
        # Live readout: updates on every slider movement and is easy to spot.
        value = tk.Label(
            top, text=formatter(var.get()), bg=pal["entry"], fg=pal["accent"],
            font=("Consolas", 10, "bold"), padx=8, pady=1, anchor="e",
            highlightthickness=1, highlightbackground=pal["border"])
        value.pack(side="right")

        def _on_scale(raw):
            try:
                value.configure(text=formatter(float(raw)))
            except Exception:
                pass

        scale = tk.Scale(
            wrap, from_=low, to=high, resolution=step, orient="horizontal",
            variable=var, showvalue=False,
            bg=pal["accent"], activebackground=pal["accent"],
            troughcolor=pal.get("trough", pal["entry"]),
            fg=pal["fg"], highlightthickness=0, bd=0,
            sliderrelief="raised", sliderlength=18, width=12,
            cursor="hand2", command=_on_scale,
        )
        if on_commit is not None:
            scale.bind("<ButtonRelease-1>", lambda _e: on_commit())
        scale.pack(fill="x", pady=(4, 0))
        ends = tk.Frame(wrap, bg=parent.cget("bg"))
        ends.pack(fill="x")
        for text, side, anchor in ((formatter(low), "left", "w"),
                                   (formatter(high), "right", "e")):
            tk.Label(ends, text=text, bg=parent.cget("bg"), fg=pal["muted"],
                     font=("Segoe UI", 8), anchor=anchor).pack(side=side)
        return scale

    def _color_row(self, parent, label, var):
        pal = self.pal
        row = tk.Frame(parent, bg=parent.cget("bg"))
        row.pack(fill="x", pady=5)
        tk.Label(row, text=label, width=22, anchor="w", bg=parent.cget("bg"),
                 fg=pal["fg"], font=("Segoe UI", 9)).pack(side="left")
        btn = tk.Button(
            row, text=var.get().upper(), bg=var.get(), fg=_contrast(var.get()),
            activebackground=var.get(), relief="flat", bd=0, padx=12, pady=5,
            width=11, cursor="hand2", font=("Segoe UI Semibold", 9),
        )

        def pick():
            _rgb, value = colorchooser.askcolor(
                color=var.get(), parent=self.win, title="Pick a colour")
            if value:
                var.set(value.lower())
                btn.configure(bg=value, fg=_contrast(value),
                              activebackground=value, text=value.upper())

        btn.configure(command=pick)
        btn.pack(side="left")
        return btn

    # ── tabs ──────────────────────────────────────────────────────────────────
    def _tab_general(self):
        self._section("Live camera preview")
        card = self._card()
        self.preview = preview_widget.LivePreview(
            card, width=560, height=315, palette=self.pal,
            quality_getter=lambda: self.v["quality"].get())
        self.preview.frame.pack(fill="x")
        self._hint(card, "Exactly the image SlightMouse analyses — no second "
                         "camera is opened. Change capture quality on the "
                         "Camera tab and come back to see the new feed.")

        self._section("Controls")
        card = self._card()
        self._row(card, "Primary hand", self._radios(
            card, self.v["hand"],
            [("right", "Right (default)"), ("left", "Left")]))
        self._hint(card, "The primary hand moves the cursor and clicks. The other "
                         "hand keeps volume, scroll and the ring shortcuts. "
                         "SlightMouse always follows the Windows light/dark theme.")

        self._section("Startup")
        card = self._card()
        signin = self._check(card, "Start SlightMouse when I sign in",
                             self.v["autostart"])
        signin.configure(command=self._toggle_startup)
        signin.pack(fill="x", pady=(0, 4))
        desktop = self._check(card, "Put a SlightMouse shortcut on the desktop",
                              self.v["desktop_icon"])
        desktop.configure(command=self._toggle_desktop)
        desktop.pack(fill="x", pady=(0, 4))
        self._hint(card, "These create small launcher files in your login and "
                          "desktop folders — no admin rights and no background "
                          "service. On Windows, \"sign in\" means the Startup "
                          "folder; macOS uses a LaunchAgent and Linux a "
                          ".desktop entry. The app still runs quietly in the "
                          "tray either way.")

        self._section("Sleep timer")
        card = self._card()
        self._check(card, "Sleep after no hand is seen (default: 3 sec)",
                    self.v["sleep_on"]).pack(fill="x", pady=(0, 4))
        row = tk.Frame(card, bg=card.cget("bg"))
        row.pack(fill="x", pady=4)
        tk.Label(row, text="Sleep after", width=22, anchor="w",
                 bg=card.cget("bg"), fg=self.pal["fg"],
                 font=("Segoe UI", 9)).pack(side="left")
        tk.Entry(row, textvariable=self.v["sleep_text"], bg=self.pal["entry"],
                 fg=self.pal["fg"], insertbackground=self.pal["fg"],
                 relief="flat", width=18, highlightthickness=1,
                 highlightbackground=self.pal["border"],
                 highlightcolor=self.pal["accent"],
                 font=("Segoe UI", 9)).pack(side="left")
        self._hint(card, "Type a delay: 45 sec, 2 min, 1 min 30 sec, 90s or "
                         "1:30. Untick the box (or type off/0) to never sleep. "
                         "Sleep is skipped while the gesture recorder is open "
                         "so recording always runs at full rate. A hand "
                         "re-entering the frame wakes the app immediately.")

        # Sleep-time probe rate: how many frames per second MediaPipe checks
        # while asleep. Max is this camera's own reported FPS.
        self._slider(card, "Check frames per second (while asleep)",
                     self.v["sleep_probe_fps"], 1.0,
                     max(1.0, self._caps["fps"]), 1.0,
                     lambda value: "%g fps" % value)
        self._hint(card, "While asleep, the app checks frames for a hand coming "
                         "back at the rate above. Higher wakes faster but uses "
                         "more CPU. This camera reports up to %g fps."
                   % self._caps["fps"])

        self._section("Performance")
        card = self._card()
        self._check(card, "Use the GPU for hand tracking (falls back to CPU)",
                    self.v["gpu_on"]).pack(fill="x", pady=(0, 4))
        self._hint(card, "Runs the MediaPipe model on the graphics card when the "
                         "driver supports it, which is much faster than the CPU. "
                         "If the GPU cannot be used the app quietly falls back "
                         "to the CPU. Takes effect when you save.")
        cores = os.cpu_count() or 1
        self._slider(
            card, "MediaPipe CPU threads", self.v["mp_threads"],
            0, cores, 1,
            lambda value: ("Auto" if int(round(value)) == 0
                           else "%d of %d" % (int(round(value)), cores)))
        self._hint(card, "How many CPU cores MediaPipe may use. Auto lets "
                         "MediaPipe decide; a lower number leaves more CPU for "
                         "games and other apps (slightly slower tracking). This "
                         "PC has %d logical processors." % cores)

        self._section("Clap sensitivity")
        card = self._card()
        self._row(card, "Detection", self._radios(
            card, self.v["clap_sensitivity"],
            [("strict", "Strict"), ("normal", "Normal"),
             ("loose", "Loose (default)")]))
        self._hint(card, "Loose makes a single clap easiest to trigger: hands "
                         "only need to come reasonably close. Strict needs a "
                         "fuller hand overlap.")

    def _tab_overlay(self):
        self._section("Hand skeleton")
        card = self._card()
        self._slider(card, "Size", self.v["scale"], 0.5, 2.0, 0.05,
                     lambda value: "%d%%" % round(value * 100))
        self._color_row(card, "Colour", self.v["skel_color"])

        self._section("Camera indicator")
        card = self._card()
        self._check(card, "Show the camera indicator dot", self.v["ci_on"]).pack(
            fill="x", pady=(0, 4))
        self._color_row(card, "Colour", self.v["ci_color"])
        self._hint(card, "The small dot hanging from the top edge of every monitor "
                         "when another app is using the camera. Default on.")

        self._section("Status dot")
        card = self._card()
        self._check(card, "Always show a status dot while SlightMouse runs",
                    self.v["dot_on"]).pack(fill="x", pady=(0, 4))
        self._color_row(card, "Colour", self.v["dot_color"])
        self._hint(card, "Same size as the camera indicator, always visible while "
                         "the app is running. Default off.")

    def _quality_text(self, value):
        caps = self._caps
        return "%.2f×  (%d×%d)" % (
            value, int(caps["width"] * value), int(caps["height"] * value))

    def _fps_text(self, value):
        if value >= self._caps["fps"] - 0.1:
            return "MAX  (%g fps)" % self._caps["fps"]
        return "%g fps" % value

    def _live_quality(self):
        """Apply the quality slider immediately, without waiting for Save."""
        if self._closed:
            return
        self._sync()
        if self.on_live is not None:
            self.on_live(cfgmod.normalize(self.state))

    def _tab_camera(self):
        self._section("Hand detection")
        card = self._card()
        self._slider(card, "Detection strength", self.v["det"], 0.30, 0.90, 0.01,
                     lambda value: "%.2f" % value)
        self._hint(card, "Higher is stricter: fewer false hands, but a hand has to "
                         "be clearer to be picked up. Default 0.60.")

        self._section("Camera capture quality")
        card = self._card()
        low = camera_caps.min_quality(self._caps["width"])
        self._slider(card, "Quality", self.v["quality"], low, 1.00, 0.01,
                     self._quality_text, on_commit=self._live_quality)
        self._hint(card, "1.00× uses the whole %d×%d camera frame; the lowest "
                         "setting keeps about %d px of width, which is where "
                         "MediaPipe can still spot a hand. The preview shows "
                         "the exact image being analysed. Higher values keep "
                         "more detail but cost more CPU. Applies when you "
                         "release the slider."
                   % (self._caps["width"], self._caps["height"],
                      camera_caps.MIN_ANALYSIS_WIDTH))

        self._section("Frame rate")
        card = self._card()
        self._slider(card, "Capture FPS", self.v["fps"], 1,
                     max(1, int(self._caps["fps"])), 1,
                     self._fps_text, on_commit=self._live_quality)
        self._hint(card, "MAX runs the camera at its own limit (%g fps reported). "
                         "Lower values pace the capture loop, which is handy "
                         "on slower machines or battery. Minimum is 1 fps."
                   % self._caps["fps"])

    def _tab_gestures(self):
        self._section("Built-in gestures")
        card = self._card()
        grid = tk.Frame(card, bg=card.cget("bg"))
        grid.pack(fill="x")
        # Labels are written for the default right-handed setup; swap the hand
        # names when the cursor hand is the left one.
        swap = self.state.get("primary_hand", "right") == "left"
        for index, (key, label) in enumerate(cfgmod.BUILTIN_GESTURES):
            if swap:
                label = (label.replace("Right", "\x00")
                              .replace("Left", "Right")
                              .replace("\x00", "Left"))
            self._check(grid, label, self.v["builtin"][key]).grid(
                row=index // 2, column=index % 2, sticky="w",
                padx=(0, 14), pady=2)
        self._hint(card, "Uncheck to turn a built-in gesture off. Cursor movement "
                         "(open palm) is always on.")

        self._section("Custom gestures")
        card = self._card()
        self.custom_list = tk.Listbox(
            card, height=6, bg=self.pal["entry"], fg=self.pal["fg"],
            selectbackground=self.pal["accent"],
            selectforeground=_contrast(self.pal["accent"]),
            bd=0, highlightthickness=1, highlightbackground=self.pal["border"],
            font=("Segoe UI", 9), activestyle="none",
        )
        self.custom_list.pack(fill="x")
        self._refresh_custom_list()

        row = tk.Frame(card, bg=card.cget("bg"))
        row.pack(fill="x", pady=(8, 0))
        self._button(row, "+  Record new gesture", self._open_recorder,
                     accent=True).pack(side="left")
        self._button(row, "Remove selected", self._remove_custom).pack(
            side="left", padx=(8, 0))
        self._hint(card, "The recorder shows the live camera and learns either a "
                         "held hand shape or a movement (a swipe, circle, stroke). "
                         "Movements work anywhere in the frame. Two-hand gestures "
                         "are supported; use the countdown or hands-free mode.")

    # ── custom gesture list ───────────────────────────────────────────────────
    def _refresh_custom_list(self):
        if not hasattr(self, "custom_list"):
            return
        self.custom_list.delete(0, "end")
        for item in self.state["gestures"]["custom"]:
            action = item.get("action", {})
            atype = ACTION_LABELS.get(action.get("type"), action.get("type"))
            target = action.get("value", "")
            kind = item.get("kind")
            if kind in ("pose", "motion"):
                hands = item.get("hands") or []
                who = ("Both hands" if len(hands) == 2 else
                       "Right" if hands and hands[0] == "right" else "Left")
                self.custom_list.insert(
                    "end", "%s · %s · %s  →  %s: %s" % (
                        item.get("name", "Gesture"), who, kind, atype, target))
            else:
                self.custom_list.insert(
                    "end", "%s · %s  →  %s: %s" % (
                        item["hand"].title(),
                        PATTERN_LABELS.get(item["gesture"], item["gesture"]),
                        atype, target))

    def _open_recorder(self):
        if self._closed:
            return
        if self._recorder is not None:
            try:
                self._recorder.win.lift()
                self._recorder.win.focus_force()
            except Exception:
                self._recorder = None
            return
        try:
            import recorder_ui
            self._recorder = recorder_ui.open_recorder(
                self.win, self.state, self._refresh_custom_list,
                self._recorder_closed)
        except Exception:
            self._recorder = None

    def _recorder_closed(self):
        self._recorder = None
        self._refresh_custom_list()

    def _remove_custom(self):
        selected = list(self.custom_list.curselection())
        if not selected:
            return
        for index in reversed(selected):
            del self.state["gestures"]["custom"][index]
        self._refresh_custom_list()

    # ── save / close ──────────────────────────────────────────────────────────
    def _save(self):
        self._sync()
        try:
            self.on_save(cfgmod.normalize(self.state))
        except Exception:
            pass
        self.close()

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self.preview is not None:
            self.preview.destroy()
            self.preview = None
        if self._recorder is not None:
            try:
                self._recorder.close()
            except Exception:
                pass
            self._recorder = None
        try:
            import gesture_recorder
            import overlay
            gesture_recorder.set_active(False)
            overlay.set_force_cursor(False)
        except Exception:
            pass
        try:
            self.win.destroy()
        finally:
            try:
                self.on_closed()
            except Exception:
                pass


def open_window(parent, cfg, on_save, on_closed, on_live=None):
    """Create and show the settings window.  Returns the Toplevel."""
    win = tk.Toplevel(parent)
    SettingsWindow(win, cfg, on_save, on_closed, on_live)
    return win
