"""Reusable live camera preview for SlightMouse's Tk windows.

Shows the exact frame the controller analyses (already downscaled to at most
640 px wide) with the detected hand skeletons drawn on it, plus a status line
with the real analysis resolution and the current capture-quality request.

Frames come from ``gesture_recorder.get_preview()`` — no second camera handle.
Polling only runs while the owning window exists and has requested preview.
"""

import tkinter as tk

import config as cfgmod
import custom_gestures as cg
import gesture_recorder as rec

try:
    from PIL import Image, ImageTk
except Exception:                      # Pillow missing: status still works
    Image = ImageTk = None

CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 4),
    (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12),
    (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20),
    (0, 17),
)


class LivePreview:
    """A canvas plus status label.  Call ``destroy()`` before removing it."""

    def __init__(self, parent, width=560, height=315, palette=None,
                 quality_getter=None):
        self.width = width
        self.height = height
        self._aspect = (height / float(width)) if width else 0.5625
        self.pal = palette or {}
        self._quality_getter = quality_getter
        self._dead = False
        self._after = None
        self._photo = None
        self._seq = -1
        self._items = []
        self._last_status = None

        bg = self.pal.get("bg", parent.cget("bg"))
        self.frame = tk.Frame(parent, bg=bg)
        self.canvas = tk.Canvas(
            self.frame, width=width, height=height, bg="#000000",
            highlightthickness=1,
            highlightbackground=self.pal.get("border", "#333333"), bd=0)
        self.canvas.pack(fill="x")
        self.canvas.bind("<Configure>", self._on_resize)
        self._image_item = self.canvas.create_image(0, 0, anchor="nw")
        self._placeholder = self.canvas.create_text(
            width // 2, height // 2, text="Waiting for the camera…",
            fill=self.pal.get("muted", "#888888"), font=("Segoe UI", 10))
        self.status = tk.Label(
            self.frame, text="Waiting for the camera…", bg=bg,
            fg=self.pal.get("muted", "#888888"), font=("Segoe UI", 8),
            anchor="w", justify="left")
        self.status.pack(fill="x", pady=(4, 0))
        rec.set_preview_requested(True)
        self._poll()

    def _on_resize(self, event):
        """Follow the window width, keeping the camera's 16:9 shape."""
        width = max(160, event.width - 2)      # 1 px highlight on each side
        height = max(90, int(round(width * self._aspect)))
        if width == self.width and height == self.height:
            return
        self.width, self.height = width, height
        try:
            self.canvas.configure(height=height)
        except Exception:
            pass

    def _poll(self):
        if self._dead:
            return
        data = rec.get_preview()
        if data:
            frame, hands, seq = data
            if seq != self._seq:
                self._seq = seq
                self._draw_frame(frame)
                self._draw_hands(hands)
                self._update_status(frame, hands)
        if not self._dead:
            self._after = self.canvas.after(66, self._poll)

    def _draw_frame(self, frame):
        if Image is None:
            return
        try:
            rgb = frame[:, :, ::-1].copy()
            image = Image.fromarray(rgb).resize(
                (self.width, self.height), Image.BILINEAR)
            self._photo = ImageTk.PhotoImage(image)
            self.canvas.itemconfigure(self._image_item, image=self._photo)
            self.canvas.itemconfigure(self._placeholder, state="hidden")
        except Exception:
            pass

    def _draw_hands(self, hands):
        for item in self._items:
            self.canvas.delete(item)
        self._items = []
        accent = self.pal.get("accent", "#00e6ff")
        for role, points, bent, _pinch, facing in hands:
            if len(points) < 21:
                continue
            colour = accent if role == "Right" else "#ffd60a"
            xy = [(x * self.width, y * self.height) for x, y in points]
            for a, b in CONNECTIONS:
                self._items.append(self.canvas.create_line(
                    xy[a][0], xy[a][1], xy[b][0], xy[b][1],
                    fill=colour, width=2))
            for x, y in xy:
                self._items.append(self.canvas.create_oval(
                    x - 2, y - 2, x + 2, y + 2, fill=colour, outline=""))
            label = "%s · %d bent%s" % (
                "R" if role == "Right" else "L", len(bent),
                "" if facing else " · back")
            self._items.append(self.canvas.create_text(
                xy[0][0], xy[0][1] + 12, text=label,
                fill=colour, font=("Segoe UI", 8)))

    def _update_status(self, frame, hands):
        try:
            h, w = frame.shape[:2]
            if self._quality_getter is not None:
                quality = float(self._quality_getter())
            else:
                quality = float(cfgmod.get().get("camera_quality", 0.30))
            count = sum(1 for hand in hands if hand[4])
            text = ("Analysed frame: %d×%d px  ·  quality %.2f×  ·  "
                    "%d hand%s in view" % (
                        w, h, quality, count, "" if count == 1 else "s"))
        except Exception:
            return
        if text != self._last_status:
            self._last_status = text
            try:
                self.status.configure(text=text)
            except Exception:
                pass

    def destroy(self):
        self._dead = True
        if self._after is not None:
            try:
                self.canvas.after_cancel(self._after)
            except Exception:
                pass
            self._after = None
        try:
            self.frame.destroy()
        except Exception:
            pass
        rec.set_preview_requested(False)
