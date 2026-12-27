"""'Liquid Aero' skin: liquid-glass cards and capsules over a soft Frutiger Aero backdrop.

Everything is drawn with plain Tk and numpy: the blurred wallpaper, frosted cards, capsule
buttons, toggle switches and sliders are generated at start-up, so no image files are needed.
Tk has no real transparency, so the glass is faked: every glass canvas shows its own slice of
one shared wallpaper image, and frosted shapes are tinted from the wallpaper behind them.
"""
from __future__ import annotations

import math
import random
import sys
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

import numpy as np

# ------------------------------------------------------------------ palette
BG = "#dcefff"          # flat colour behind glass where there is no wallpaper (wizard)
PANEL = "#f9fcff"       # frosted card surface
EDGE = "#c9dced"
FIELD = "#ffffff"
TEXT = "#10263d"
DIM = "#5d7690"
ACCENT = "#0a84ff"
GOOD = "#1f9d48"
BAD = "#d93636"
WARN = "#b56f00"
INFO = "#0a74e0"
LCD_BG = "#eef6fd"      # inset status boxes inside cards
STATE_COLORS = {"green": "#2fbf5b", "orange": "#ff9f0a", "red": "#ff3b30", "blue": "#0a84ff",
                "gray": "#8e9bab", "yellow": "#e6b800"}
SHADOW = "#6f9cc6"

if sys.platform == "win32":
    UI, LOGO, SEMI, MONO = "Segoe UI", "Segoe UI Light", "Segoe UI Semibold", "Consolas"
else:
    UI, LOGO, SEMI, MONO = "DejaVu Sans", "DejaVu Sans", "DejaVu Sans", "DejaVu Sans Mono"

_IMAGES: list[tk.PhotoImage] = []    # keep generated images alive
_BACKDROP = None


# ------------------------------------------------------------ colour helpers
def _rgb(c: str) -> tuple[float, float, float]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _hex(r: float, g: float, b: float) -> str:
    return "#%02x%02x%02x" % (max(0, min(255, round(r))), max(0, min(255, round(g))), max(0, min(255, round(b))))


def _mix(a, b, t: float):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


def _ramp(stops: list[tuple[float, str]], t: float):
    t = max(0.0, min(1.0, t))
    for (p0, c0), (p1, c1) in zip(stops, stops[1:]):
        if t <= p1:
            return _mix(_rgb(c0), _rgb(c1), 0 if p1 == p0 else (t - p0) / (p1 - p0))
    return _rgb(stops[-1][1])


def _round_points(x0, y0, x1, y1, r):
    return [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
            x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]


# ------------------------------------------------------- anti-aliased images
# Image elements are 9-sliced: each border must be < half the image size, or Tk ends up tiling
# a zero-pixel strip and loops forever.


def _ppm(rgb: np.ndarray) -> bytes:
    h, w = rgb.shape[:2]
    return b"P6 %d %d 255 " % (w, h) + np.clip(np.rint(rgb), 0, 255).astype(np.uint8).tobytes()


def _photo(rgb: np.ndarray, alpha: np.ndarray) -> tk.PhotoImage:
    """(h, w, 3) image + coverage mask -> PhotoImage; uncovered pixels are transparent."""
    h, w = alpha.shape
    img = tk.PhotoImage(width=w, height=h)
    img.put(_ppm(rgb))
    ys, xs = np.nonzero(alpha <= 0.02)
    for x, y in zip(xs.tolist(), ys.tolist()):
        img.transparency_set(x, y, True)
    _IMAGES.append(img)
    return img


def _grid(w: int, h: int):
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float64)
    return xs + 0.5, ys + 0.5


def _sd_round(xs, ys, x0, y0, x1, y1, r):
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    qx = np.abs(xs - cx) - ((x1 - x0) / 2 - r)
    qy = np.abs(ys - cy) - ((y1 - y0) / 2 - r)
    return np.hypot(np.maximum(qx, 0), np.maximum(qy, 0)) + np.minimum(np.maximum(qx, qy), 0) - r


def _cov(d):
    return np.clip(0.5 - d, 0.0, 1.0)


def _vgrad(h: int, w: int, stops) -> np.ndarray:
    col = np.array([_ramp(stops, (y + 0.5) / h) for y in range(h)], dtype=np.float64)
    return np.repeat(col[:, None, :], w, axis=1)


def _over(base, color, a):
    a = a[..., None]
    return base * (1 - a) + np.asarray(color, dtype=np.float64) * a


def capsule(w: int, h: int, stops, rim: str, under: str, radius: float | None = None,
            shadow: float = 0.0, highlight: float = 0.5) -> tk.PhotoImage:
    """Glass capsule: gradient body, bright top sheen, thin rim, optional soft drop shadow."""
    xs, ys = _grid(w, h)
    pad = 1.5 if shadow else 0.5
    r = (h - 2.4 * pad) / 2 if radius is None else radius
    d = _sd_round(xs, ys, pad, pad * 0.6, w - pad, h - pad * 1.4, r)
    rgb = np.empty((h, w, 3))
    rgb[:] = _rgb(under)
    alpha = np.zeros((h, w))
    if shadow:
        ds = _sd_round(xs, ys, pad - 0.5, pad + 0.6, w - pad + 0.5, h - pad + 0.8, r + 0.5)
        sa = np.clip(0.5 - ds / 1.6, 0, 1) * shadow
        rgb = _over(rgb, _rgb("#5f86a8"), sa)
        alpha = np.maximum(alpha, sa)
    body = _vgrad(h, w, stops)
    sheen = np.clip(1 - (ys - pad) / (h * 0.5), 0, 1) ** 1.6 * highlight
    body = body * (1 - sheen[..., None]) + 255 * sheen[..., None]
    body = _over(body, _rgb(rim), np.clip(1.4 - np.abs(d + 0.9), 0, 1) * 0.9)
    c = _cov(d)
    rgb = rgb * (1 - c[..., None]) + body * c[..., None]
    return _photo(rgb, np.maximum(alpha, c))


def _circle_img(size: int, fill_stops, rim: str, under: str, dot: str | None = None, dot_r: float = 0.0,
                shadow: float = 0.0) -> tk.PhotoImage:
    xs, ys = _grid(size, size)
    c0 = size / 2
    rad = size / 2 - (1.6 if shadow else 0.8)
    rgb = np.empty((size, size, 3))
    rgb[:] = _rgb(under)
    alpha = np.zeros((size, size))
    if shadow:
        ds = np.hypot(xs - c0, ys - c0 - 1.0) - rad - 0.4
        sa = np.clip(0.5 - ds / 1.5, 0, 1) * shadow
        rgb = _over(rgb, _rgb("#5f86a8"), sa)
        alpha = np.maximum(alpha, sa)
    d = np.hypot(xs - c0, ys - c0 - (0.5 if shadow else 0)) - rad
    body = _vgrad(size, size, fill_stops)
    body = _over(body, _rgb(rim), np.clip(1.3 - np.abs(d + 0.8), 0, 1) * 0.9)
    if dot:
        body = _over(body, _rgb(dot), _cov(np.hypot(xs - c0, ys - c0) - dot_r))
    c = _cov(d)
    rgb = rgb * (1 - c[..., None]) + body * c[..., None]
    return _photo(rgb, np.maximum(alpha, c))


def _switch(w: int, h: int, on: bool, hot: bool, under: str) -> tk.PhotoImage:
    """iOS-style toggle for check boxes."""
    xs, ys = _grid(w, h)
    rgb = np.empty((h, w, 3))
    rgb[:] = _rgb(under)
    d = _sd_round(xs, ys, 0.5, 0.5, w - 0.5, h - 0.5, (h - 1) / 2)
    track = _vgrad(h, w, [(0, "#2ac55a"), (1, "#34c759")] if on else [(0, "#cfd8e1"), (1, "#dde4eb")])
    if hot:
        track = _over(track, _rgb(ACCENT), np.clip(1.4 - np.abs(d + 0.8), 0, 1))
    c = _cov(d)
    rgb = rgb * (1 - c[..., None]) + track * c[..., None]
    kr = h / 2 - 2.0
    kx = w - h / 2 if on else h / 2
    ds = np.hypot(xs - kx, ys - h / 2 - 0.8) - kr
    rgb = _over(rgb, _rgb("#4d6b85"), np.clip(0.5 - ds / 1.4, 0, 1) * 0.35 * c)
    kc = _cov(np.hypot(xs - kx, ys - h / 2) - kr)
    rgb = rgb * (1 - kc[..., None]) + _vgrad(h, w, [(0, "#ffffff"), (1, "#f1f4f7")]) * kc[..., None]
    return _photo(rgb, c)


def _chevron(w: int, h: int, color: str, under: str, up: bool = False) -> tk.PhotoImage:
    xs, ys = _grid(w, h)
    cx, cy, a = w / 2, h / 2, min(w, h) * 0.22
    pts = [(cx - a * 1.3, cy - a * 0.55), (cx, cy + a * 0.65), (cx + a * 1.3, cy - a * 0.55)]
    if up:
        pts = [(x, h - y) for x, y in pts]

    def seg(p, q):
        px_, py_ = xs - p[0], ys - p[1]
        dx, dy = q[0] - p[0], q[1] - p[1]
        t = np.clip((px_ * dx + py_ * dy) / (dx * dx + dy * dy), 0, 1)
        return np.hypot(px_ - t * dx, py_ - t * dy)

    d = np.minimum(seg(pts[0], pts[1]), seg(pts[1], pts[2])) - 0.9
    rgb = np.empty((h, w, 3))
    rgb[:] = _rgb(under)
    return _photo(_over(rgb, _rgb(color), _cov(d)), np.ones((h, w)))


# ------------------------------------------------------------------ backdrop
class Backdrop:
    """One soft Aero wallpaper for the whole window, shown through every glass canvas."""

    BLOBS = [  # (x, y) as fractions of the window, radius as a fraction of its larger side, colour
        (0.05, 0.02, 0.42, "#1f8ff0"), (0.80, 0.00, 0.36, "#45c9f2"), (1.00, 0.42, 0.34, "#8f86ff"),
        (0.00, 0.55, 0.36, "#4fd18a"), (0.50, 0.50, 0.30, "#5fb6ff"), (0.30, 1.00, 0.40, "#2fa8ea"),
        (0.95, 0.95, 0.36, "#6fe3b0"), (0.70, 0.78, 0.24, "#a3a0ff"),
    ]

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.photo = tk.PhotoImage(width=1, height=1)
        self.array = np.zeros((1, 1, 3), np.float32)
        self.size = (0, 0)
        self.canvases: list[tk.Canvas] = []
        self._job = None
        self._render(860, 780)
        root.bind("<Configure>", self._on_root_configure, add="+")

    def _render(self, w: int, h: int) -> None:
        w, h = int(w), int(h)
        ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
        img = np.empty((h, w, 3), np.float32)
        img[:] = np.array(_rgb("#a9d6ff"), np.float32)
        top = np.clip(1 - ys / h, 0, 1)[..., None] * 0.3
        img = img * (1 - top) + np.array(_rgb("#7cc2ff"), np.float32) * top
        scale = float(max(w, h))
        for fx, fy, fr, col in self.BLOBS:
            d2 = ((xs - fx * w) ** 2 + (ys - fy * h) ** 2) / (fr * scale) ** 2
            a = (np.exp(-d2 * 2.4) * 0.9)[..., None]
            img = img * (1 - a) + np.array(_rgb(col), np.float32) * a
        self.array = img
        self.photo.configure(width=w, height=h)
        self.photo.put(_ppm(img))
        self.size = (w, h)

    def _on_root_configure(self, event) -> None:
        if event.widget is not self.root:
            return
        w, h = event.width, event.height
        if (w, h) == self.size:
            return
        if self._job is not None:
            self.root.after_cancel(self._job)
        self._job = self.root.after(200, lambda: self._regen(w, h))

    def _regen(self, w: int, h: int) -> None:
        self._job = None
        self._render(max(w, 400), max(h, 300))
        for c in list(self.canvases):
            try:
                if c.winfo_exists():
                    c.event_generate("<<BackdropChanged>>")
            except tk.TclError:
                pass

    def sample(self, x0: float, y0: float, x1: float, y1: float) -> tuple[float, float, float]:
        h, w = self.array.shape[:2]
        x0, x1 = int(max(0, min(w - 1, x0))), int(max(1, min(w, x1)))
        y0, y1 = int(max(0, min(h - 1, y0))), int(max(1, min(h, y1)))
        if x1 <= x0 or y1 <= y0:
            return _rgb("#cfe8ff")
        return tuple(float(v) for v in self.array[y0:y1:3, x0:x1:3].reshape(-1, 3).mean(axis=0))

    def offset(self, canvas: tk.Misc) -> tuple[int, int]:
        try:
            return (canvas.winfo_rootx() - self.root.winfo_rootx(), canvas.winfo_rooty() - self.root.winfo_rooty())
        except tk.TclError:
            return 0, 0

    def attach(self, canvas: tk.Canvas) -> None:
        """Show the wallpaper slice under this canvas, kept aligned as the window changes."""
        self.canvases.append(canvas)
        canvas.create_image(0, 0, anchor="nw", image=self.photo, tags=("backdrop",))

        def align(_e=None):
            try:
                ox, oy = self.offset(canvas)
                canvas.coords("backdrop", -ox, -oy)
                canvas.tag_lower("backdrop")
            except tk.TclError:
                pass

        for seq in ("<Configure>", "<Map>", "<<BackdropChanged>>"):
            canvas.bind(seq, align, add="+")
        canvas.after_idle(align)


def backdrop():
    return _BACKDROP


# --------------------------------------------------------------- glass panes
def pane(frame: tk.Misc, flat: str | None = None) -> tk.Canvas:
    """A canvas behind a container's children showing the wallpaper (or a flat colour) and glass cards."""
    existing = getattr(frame, "_glass_canvas", None)
    if existing is not None:
        return existing
    canvas = tk.Canvas(frame, highlightthickness=0, bd=0, bg=flat or BG)
    canvas.place(x=0, y=0, relwidth=1, relheight=1, bordermode="outside")   # cover the frame's padding too
    canvas.tk.call("lower", canvas._w)      # below the frame's other children (Canvas.lower is tag_lower)
    if flat is None and _BACKDROP is not None:
        _BACKDROP.attach(canvas)
    frame._glass_canvas = canvas
    return canvas


def card(widget: tk.Misc, radius: int = 18, margin: int = 7) -> None:
    """Draw a frosted glass card behind `widget` (a frame) on its parent's pane."""
    canvas = pane(widget.master)
    tag = f"card{id(widget)}"

    def draw(_e=None):
        try:
            if not widget.winfo_ismapped():
                canvas.delete(tag)
                return
            ox, oy = canvas.winfo_x(), canvas.winfo_y()          # both are relative to the same parent
            x0 = widget.winfo_x() - ox - margin
            y0 = widget.winfo_y() - oy - margin
            x1 = widget.winfo_x() - ox + widget.winfo_width() + margin
            y1 = widget.winfo_y() - oy + widget.winfo_height() + margin
        except tk.TclError:
            return
        canvas.delete(tag)
        canvas.create_polygon(_round_points(x0 + 2, y0 + 5, x1 - 2, y1 + 5, radius), smooth=True,
                              fill=SHADOW, outline="", tags=(tag,))
        canvas.create_polygon(_round_points(x0, y0 + 1.5, x1, y1 + 1.5, radius), smooth=True,
                              fill="#9bbfdf", outline="", tags=(tag,))
        canvas.create_polygon(_round_points(x0, y0, x1, y1, radius), smooth=True, fill=PANEL,
                              outline="#ffffff", width=2, tags=(tag,))
        canvas.create_line(x0 + radius, y0 + 1.5, x1 - radius, y0 + 1.5, fill="#ffffff", width=1.5, tags=(tag,))
        canvas.tag_raise(tag)

    widget.bind("<Configure>", draw, add="+")
    widget.bind("<Map>", draw, add="+")
    widget.bind("<Unmap>", lambda _e: canvas.delete(tag), add="+")
    widget.after_idle(draw)


# --------------------------------------------------------------------- apply
def _pick_fonts(root: tk.Misc) -> None:
    """Prefer Windows 11's Segoe UI Variable when it is installed."""
    global UI, LOGO, SEMI
    try:
        fam = set(tkfont.families(root))
    except tk.TclError:
        return

    def first(*names):
        return next((n for n in names if n in fam), None)

    UI = first("Segoe UI Variable Text", "Segoe UI") or UI
    SEMI = first("Segoe UI Variable Text Semibold", "Segoe UI Variable Display Semib", "Segoe UI Semibold") or SEMI
    LOGO = first("Segoe UI Variable Display Light", "Segoe UI Light") or LOGO


def apply(root: tk.Misc) -> ttk.Style:
    global _BACKDROP
    style = ttk.Style(root)
    if "liquid-aero" in style.theme_names():
        style.theme_use("liquid-aero")
        return style
    s = max(1.0, root.winfo_fpixels("1i") / 96.0)

    def px(n: float) -> int:
        return max(1, round(n * s))

    _pick_fonts(root)
    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            tkfont.nametofont(name).configure(family=UI, size=9)
        except tk.TclError:
            pass
    try:
        tkfont.nametofont("TkFixedFont").configure(family=MONO, size=9)
    except tk.TclError:
        pass
    if _BACKDROP is None and isinstance(root, tk.Tk):
        _BACKDROP = Backdrop(root)

    style.theme_create("liquid-aero", parent="clam")
    style.theme_use("liquid-aero")

    glass = [(0, "#ffffff"), (0.5, "#f7fbfe"), (1, "#e9f2f9")]
    btn = {
        "normal": capsule(px(44), px(28), glass, "#c4d7e8", PANEL, shadow=0.45),
        "active": capsule(px(44), px(28), [(0, "#ffffff"), (0.5, "#eef7ff"), (1, "#dcedfb")], "#78b9f0", PANEL,
                          shadow=0.5),
        "pressed": capsule(px(44), px(28), [(0, "#dcebf7"), (1, "#e9f3fb")], "#5aa5e6", PANEL, shadow=0.2,
                           highlight=0.15),
        "disabled": capsule(px(44), px(28), [(0, "#f3f6f9"), (1, "#edf1f5")], "#dbe3ea", PANEL, highlight=0.1),
    }
    play = {
        "normal": capsule(px(48), px(36), [(0, "#5ad77c"), (0.5, "#34c759"), (1, "#2bb04e")], "#1f9a43", PANEL,
                          shadow=0.55, highlight=0.45),
        "active": capsule(px(48), px(36), [(0, "#6ee38e"), (0.5, "#3fd264"), (1, "#33bd57")], "#1f9a43", PANEL,
                          shadow=0.6, highlight=0.5),
        "pressed": capsule(px(48), px(36), [(0, "#2aa84b"), (1, "#36bd58")], "#187e36", PANEL, shadow=0.2,
                           highlight=0.15),
        "disabled": capsule(px(48), px(36), [(0, "#dfe9e2"), (1, "#d5e2d9")], "#c6d6cb", PANEL, highlight=0.1),
    }
    stop = {
        "normal": capsule(px(48), px(36), [(0, "#ff7a70"), (0.5, "#ff453a"), (1, "#e8382e")], "#c4281f", PANEL,
                          shadow=0.55, highlight=0.45),
        "active": capsule(px(48), px(36), [(0, "#ff8f86"), (0.5, "#ff5a50"), (1, "#f04438")], "#c4281f", PANEL,
                          shadow=0.6, highlight=0.5),
        "pressed": capsule(px(48), px(36), [(0, "#d8342a"), (1, "#f04438")], "#a8221a", PANEL, shadow=0.2,
                           highlight=0.15),
        "disabled": play["disabled"],
    }
    white = [(0, "#ffffff"), (1, "#ffffff")]
    field_img = capsule(px(30), px(28), white, "#c9d9e6", PANEL, radius=px(9), highlight=0.0)
    field_focus = capsule(px(30), px(28), white, "#3d9cf5", PANEL, radius=px(9), highlight=0.0)
    field_off = capsule(px(30), px(28), [(0, "#f3f6f9"), (1, "#f3f6f9")], "#dbe3ea", PANEL, radius=px(9),
                        highlight=0.0)
    trough = capsule(px(20), px(6), [(0, "#cdd9e4"), (1, "#dbe4ec")], "#c3d1dd", PANEL, highlight=0.0)
    knob = _circle_img(px(22), [(0, "#ffffff"), (1, "#eef2f6")], "#b9c9d7", PANEL, shadow=0.55)
    knob_hot = _circle_img(px(22), [(0, "#ffffff"), (1, "#e8f2fc")], "#5aa5e6", PANEL, shadow=0.6)
    bar_trough = capsule(px(20), px(10), [(0, "#d6e1ea"), (1, "#e3eaf1")], "#cbd8e3", PANEL, highlight=0.0)
    bar = capsule(px(20), px(10), [(0, "#4fb4ff"), (1, "#0a84ff")], "#0a6fd6", "#dde7ef", highlight=0.35)
    vthumb = capsule(px(8), px(30), [(0, "#c3d0dc"), (1, "#c3d0dc")], "#b3c3d1", PANEL, radius=px(3.5),
                     highlight=0.0)
    vthumb_hot = capsule(px(8), px(30), [(0, "#9fb3c5"), (1, "#9fb3c5")], "#8ea4b8", PANEL, radius=px(3.5),
                         highlight=0.0)
    vtrough = capsule(px(8), px(30), [(0, PANEL), (1, PANEL)], PANEL, PANEL, radius=px(3.5), highlight=0.0)
    sw = {(on, hot): _switch(px(34), px(20), on, hot, PANEL) for on in (False, True) for hot in (False, True)}
    rad_off = _circle_img(px(17), [(0, "#ffffff"), (1, "#f1f5f9")], "#a9bccc", PANEL)
    rad_hot = _circle_img(px(17), [(0, "#ffffff"), (1, "#eaf4fe")], ACCENT, PANEL)
    rad_on = _circle_img(px(17), [(0, "#3d9cff"), (1, "#0a7aef")], "#0a6fd6", PANEL, dot="#ffffff", dot_r=px(3))
    chev = _chevron(px(18), px(16), ACCENT, FIELD)
    chev_up = _chevron(px(14), px(10), ACCENT, FIELD, up=True)
    chev_dn = _chevron(px(14), px(10), ACCENT, FIELD)

    style.element_create("Button.button", "image", btn["normal"], ("disabled", btn["disabled"]),
                         ("pressed", btn["pressed"]), ("active", btn["active"]), border=(px(15), px(9)),
                         padding=(px(6), px(3)), sticky="nsew")
    style.element_create("Play.button", "image", play["normal"], ("disabled", play["disabled"]),
                         ("pressed", play["pressed"]), ("active", play["active"]), border=(px(18), px(12)),
                         padding=(px(6), px(4)), sticky="nsew")
    style.element_create("Stop.button", "image", stop["normal"], ("disabled", stop["disabled"]),
                         ("pressed", stop["pressed"]), ("active", stop["active"]), border=(px(18), px(12)),
                         padding=(px(6), px(4)), sticky="nsew")
    for kind in ("Entry", "Combobox", "Spinbox"):
        style.element_create(f"{kind}.field", "image", field_img, ("disabled", field_off), ("focus", field_focus),
                             border=(px(10), px(9)), padding=(px(9), px(4)), sticky="nsew")
    style.element_create("Combobox.downarrow", "image", chev, width=px(18), sticky="e")
    style.element_create("Spinbox.uparrow", "image", chev_up, width=px(14), sticky="e")
    style.element_create("Spinbox.downarrow", "image", chev_dn, width=px(14), sticky="e")
    style.element_create("Horizontal.Scale.trough", "image", trough, border=(px(4), px(2)), sticky="ew")
    style.element_create("Horizontal.Scale.slider", "image", knob, ("pressed", knob_hot), ("active", knob_hot),
                         sticky="")
    style.element_create("Horizontal.Progressbar.trough", "image", bar_trough, border=(px(6), px(4)), sticky="nsew")
    style.element_create("Horizontal.Progressbar.pbar", "image", bar, border=(px(6), px(4)), sticky="nsew")
    style.element_create("Vertical.Scrollbar.trough", "image", vtrough, border=(px(3), px(6)), sticky="ns")
    style.element_create("Vertical.Scrollbar.thumb", "image", vthumb, ("pressed", vthumb_hot),
                         ("active", vthumb_hot), border=(px(3), px(6)), sticky="nsew")
    style.element_create("Checkbutton.indicator", "image", sw[(False, False)], ("active selected", sw[(True, True)]),
                         ("selected", sw[(True, False)]), ("active", sw[(False, True)]), width=px(34), sticky="w",
                         padding=(0, 0, px(8), 0))
    style.element_create("Radiobutton.indicator", "image", rad_off, ("selected", rad_on), ("active", rad_hot),
                         width=px(17), sticky="w", padding=(0, 0, px(6), 0))

    for name, elem in (("TButton", "Button.button"), ("Play.TButton", "Play.button"), ("Stop.TButton", "Stop.button")):
        style.layout(name, [(elem, {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})]})])
    style.layout("TCombobox", [("Combobox.field", {"sticky": "nsew", "children": [
        ("Combobox.downarrow", {"side": "right", "sticky": "ns"}),
        ("Combobox.padding", {"expand": "1", "sticky": "nsew", "children": [
            ("Combobox.textarea", {"sticky": "nsew"})]})]})])
    style.layout("TSpinbox", [("Spinbox.field", {"sticky": "nsew", "children": [
        ("null", {"side": "right", "sticky": "", "children": [
            ("Spinbox.uparrow", {"side": "top", "sticky": "e"}),
            ("Spinbox.downarrow", {"side": "bottom", "sticky": "e"})]}),
        ("Spinbox.padding", {"sticky": "nsew", "children": [("Spinbox.textarea", {"sticky": "nsew"})]})]})])
    style.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
        ("Vertical.Scrollbar.thumb", {"expand": True, "sticky": "nsew"})]})])
    style.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nsew", "children": [
        ("Checkbutton.indicator", {"side": "left", "sticky": ""}),
        ("Checkbutton.label", {"side": "left", "sticky": "nsew"})]})])
    style.layout("TRadiobutton", [("Radiobutton.padding", {"sticky": "nsew", "children": [
        ("Radiobutton.indicator", {"side": "left", "sticky": ""}),
        ("Radiobutton.label", {"side": "left", "sticky": "nsew"})]})])
    style.layout("TNotebook.Tab", [])                       # the glass tab bar replaces the tabs
    style.layout("TNotebook", [("Notebook.client", {"sticky": "nsew"})])

    style.configure(".", background=PANEL, foreground=TEXT, font=(UI, 9), bordercolor=EDGE, lightcolor=PANEL,
                    darkcolor=PANEL, troughcolor="#e3eaf1", fieldbackground=FIELD, selectbackground="#cfe6ff",
                    selectforeground=TEXT, insertcolor=ACCENT, focuscolor=ACCENT, arrowcolor=ACCENT)
    style.map(".", foreground=[("disabled", "#a3b1be")])
    style.configure("Window.TFrame", background=BG)
    style.configure("TLabelframe", background=PANEL, borderwidth=0, relief="flat", bordercolor=PANEL,
                    lightcolor=PANEL, darkcolor=PANEL)
    style.configure("TLabelframe.Label", background=PANEL, foreground=TEXT, font=(SEMI, 10))
    style.configure("TButton", foreground="#0a3d6e", padding=(px(14), px(4)), font=(UI, 9), anchor="center")
    style.map("TButton", foreground=[("disabled", "#a3b1be")])
    style.configure("Play.TButton", foreground="#ffffff", padding=(px(20), px(7)), font=(SEMI, 11))
    style.map("Play.TButton", foreground=[("disabled", "#8fa597")])
    style.configure("Stop.TButton", foreground="#ffffff", padding=(px(20), px(7)), font=(SEMI, 11))
    style.configure("Big.TButton", padding=(px(20), px(7)), font=(SEMI, 11))
    style.configure("TNotebook", background=BG, borderwidth=0, padding=0)
    style.configure("TCheckbutton", background=PANEL, foreground=TEXT, padding=(0, px(3)))
    style.map("TCheckbutton", background=[("active", PANEL)])
    style.configure("TRadiobutton", background=PANEL, foreground=TEXT, padding=(0, px(2)))
    style.map("TRadiobutton", background=[("active", PANEL)])
    style.configure("TEntry", foreground=TEXT, insertcolor=ACCENT)
    style.configure("TCombobox", foreground=TEXT, selectbackground=FIELD, selectforeground=TEXT)
    style.map("TCombobox", fieldbackground=[("readonly", FIELD), ("disabled", "#f3f6f9")],
              selectbackground=[("readonly", FIELD)], selectforeground=[("readonly", TEXT)],
              foreground=[("disabled", "#a3b1be")])
    style.configure("TSpinbox", foreground=TEXT, insertcolor=ACCENT)
    style.configure("Horizontal.TScale", background=PANEL)
    style.configure("Horizontal.TProgressbar", thickness=px(10))
    style.configure("TSeparator", background=EDGE)
    style.configure("WizHeader.TLabel", background=BG, foreground="#0b2a4a", font=(LOGO, 19))
    style.configure("WizStep.TLabel", background=BG, foreground=ACCENT, font=(SEMI, 9))
    style.configure("Dim.TLabel", foreground=DIM)

    root.option_add("*TCombobox*Listbox.background", "#ffffff")
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*TCombobox*Listbox.font", (UI, 9))
    root.option_add("*Toplevel.background", BG)
    try:
        root.configure(bg=BG)
    except tk.TclError:
        pass
    return style


def titlebar(window: tk.Misc) -> None:
    """Windows 11: rounded corners and a sky-blue title bar with white text. Harmless elsewhere."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())

        def colorref(hexcolor: str) -> int:
            r, g, b = _rgb(hexcolor)
            return r | (g << 8) | (b << 16)

        for attr, value in ((33, 2), (35, colorref("#2e9cf5")), (36, colorref("#ffffff")),
                            (34, colorref("#6fb8f7"))):
            v = ctypes.c_int(value)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))
    except Exception:
        pass


dark_titlebar = titlebar   # older name


def ticker(parent: tk.Misc, text: str, wraplength: int = 780) -> tk.Label:
    """Soft amber notice (used inside cards, e.g. the wizard)."""
    return tk.Label(parent, text="\u25cf  " + text, anchor="w", justify="left", bg="#fff6df", fg="#6a4a00",
                    padx=12, pady=6, wraplength=wraplength, font=(UI, 9),
                    highlightthickness=1, highlightbackground="#f3dc9c")


def style_playlist(text: tk.Text) -> None:
    """Transcript that blends into its glass card."""
    text.configure(bg=PANEL, fg=TEXT, insertbackground=ACCENT, selectbackground="#cfe6ff",
                   selectforeground=TEXT, font=(MONO, 9), relief="flat", borderwidth=0,
                   highlightthickness=0, padx=4, pady=2, spacing1=1)
    text.tag_configure("played", foreground="#0d6b2c", background="#e2f6e7", font=(MONO, 9, "bold"))
    text.tag_configure("skip", foreground=WARN)
    text.tag_configure("quiet", foreground="#91a3b5")
    text.tag_configure("info", foreground=INFO)
    text.tag_configure("error", foreground=BAD)


# ------------------------------------------------------------ glass tab bar
class GlassTabs(tk.Canvas):
    """Privacy notice capsule plus a segmented glass control that drives a tab-less ttk.Notebook."""

    HEIGHT = 80

    def __init__(self, parent: tk.Misc, notebook: ttk.Notebook, labels: list[str], notice: str) -> None:
        super().__init__(parent, height=self.HEIGHT, highlightthickness=0, bd=0, bg=BG)
        self.nb = notebook
        self.labels = labels
        self.notice = notice
        self._font = tkfont.Font(family=SEMI, size=9)
        self._nfont = tkfont.Font(family=UI, size=9)
        self._sel = 0
        self._pos = 0.0
        self._segs: list[tuple[float, float]] = []
        self._texts: list[int] = []
        self._anim = None
        if _BACKDROP is not None:
            _BACKDROP.attach(self)
        for seq in ("<Configure>", "<Map>", "<<BackdropChanged>>"):
            self.bind(seq, lambda _e: self._draw(), add="+")
        notebook.bind("<<NotebookTabChanged>>", lambda _e: self._sync(), add="+")

    def _tint(self, x0, y0, x1, y1):
        bd = _BACKDROP
        if bd is None:
            return _rgb(BG)
        ox, oy = bd.offset(self)
        return bd.sample(x0 + ox, y0 + oy, x1 + ox, y1 + oy)

    def _sync(self) -> None:
        try:
            idx = self.nb.index(self.nb.select())
        except tk.TclError:
            return
        if idx != self._sel:
            self._sel = idx
            self._animate()

    def _draw(self) -> None:
        self.delete("glass")
        w = max(self.winfo_width(), 400)
        tw = self._nfont.measure(self.notice)
        nx0, ny0, nx1, ny1 = 12, 6, min(w - 12, 12 + tw + 46), 33
        tint = self._tint(nx0, ny0, nx1, ny1)
        self.create_polygon(_round_points(nx0, ny0 + 2, nx1, ny1 + 2, 13), smooth=True,
                            fill=_hex(*_mix(tint, (40, 80, 120), 0.2)), outline="", tags=("glass",))
        self.create_polygon(_round_points(nx0, ny0, nx1, ny1, 13), smooth=True,
                            fill=_hex(*_mix(tint, (255, 249, 230), 0.84)), outline="#ffffff", width=1.5,
                            tags=("glass",))
        cy = (ny0 + ny1) / 2
        self.create_oval(nx0 + 14, cy - 4, nx0 + 22, cy + 4, fill="#ff9f0a", outline="", tags=("glass",))
        self.create_text(nx0 + 31, cy, anchor="w", text=self.notice, fill="#5a4100", font=self._nfont,
                         tags=("glass",))
        widths = [self._font.measure(t) + 36 for t in self.labels]
        total = sum(widths) + 8
        x0, y0, y1 = 12, 42, 74
        tint = self._tint(x0, y0, x0 + total, y1)
        self.create_polygon(_round_points(x0, y0 + 2, x0 + total, y1 + 2, 16), smooth=True,
                            fill=_hex(*_mix(tint, (40, 80, 120), 0.22)), outline="", tags=("glass",))
        self.create_polygon(_round_points(x0, y0, x0 + total, y1, 16), smooth=True,
                            fill=_hex(*_mix(tint, (255, 255, 255), 0.55)), outline="#ffffff", width=1.5,
                            tags=("glass",))
        self._segs = []
        x = x0 + 4
        for wd in widths:
            self._segs.append((x, x + wd))
            x += wd
        self._y = (y0 + 4, y1 - 4)
        self._pill_shadow = self.create_polygon(0, 0, 1, 1, 0, 1, smooth=True,
                                                fill=_hex(*_mix(tint, (40, 80, 120), 0.3)), outline="",
                                                tags=("glass",))
        self._pill = self.create_polygon(0, 0, 1, 1, 0, 1, smooth=True, fill="#ffffff", outline="#ffffff",
                                         tags=("glass",))
        self._texts = []
        for i, ((a, b), label) in enumerate(zip(self._segs, self.labels)):
            self._texts.append(self.create_text((a + b) / 2, (y0 + y1) / 2, text=label, font=self._font,
                                                tags=("glass", f"seg{i}")))
            self.create_rectangle(a, y0, b, y1, outline="", fill="", tags=("glass", f"seg{i}"))
            self.tag_bind(f"seg{i}", "<Button-1>", lambda _e, i=i: self._click(i))
            self.tag_bind(f"seg{i}", "<Enter>", lambda _e: self.configure(cursor="hand2"))
            self.tag_bind(f"seg{i}", "<Leave>", lambda _e: self.configure(cursor=""))
        self._pos = self._segs[self._sel][0]
        self._place_pill(self._pos)
        self.tag_lower("backdrop")

    def _place_pill(self, x: float) -> None:
        if not self._segs:
            return
        a, b = self._segs[self._sel]
        wd = b - a
        y0, y1 = self._y
        self.coords(self._pill_shadow, *_round_points(x + 1, y0 + 2, x + wd - 1, y1 + 2, 12))
        self.coords(self._pill, *_round_points(x, y0, x + wd, y1, 12))
        for i, t in enumerate(self._texts):
            self.itemconfigure(t, fill=TEXT if i == self._sel else "#33516c")

    def _animate(self) -> None:
        if not self._segs:
            return
        target = self._segs[self._sel][0]
        if self._anim is not None:
            self.after_cancel(self._anim)

        def step():
            self._anim = None
            cur = self._pos + (target - self._pos) * 0.35
            if abs(target - cur) < 0.8:
                cur = target
            self._pos = cur
            self._place_pill(cur)
            if cur != target:
                self._anim = self.after(16, step)

        step()

    def _click(self, i: int) -> None:
        try:
            self.nb.select(i)
        except tk.TclError:
            pass


# ------------------------------------------------------------- header + glass pod
class PlayerHeader(tk.Canvas):
    """Wallpaper strip with drifting glass droplets, the logo, and a frosted status capsule with
    level meters and a small equalizer. Meters and equalizer only move with real audio levels
    (and while the phrase plays)."""

    HEIGHT = 88
    LOGO_W = 236
    BARS = 14
    BUBBLES = 9

    def __init__(self, parent: tk.Misc, version: str) -> None:
        super().__init__(parent, height=self.HEIGHT, highlightthickness=0, bd=0, bg="#7fc4f5")
        self.version = version
        self._status_font = tkfont.Font(family=SEMI, size=11)
        self._small = tkfont.Font(family=UI, size=8)
        self._status = "Starting..."
        self._state = "gray"
        self._tags = ""
        self._scroll = 0
        self._levels = {"mic": 0.0, "discord": 0.0}
        self._playing = False
        self._bars = [0.0] * self.BARS
        self._meter = {"mic": 0.0, "discord": 0.0}
        self._items: dict = {}
        self._meters: dict = {}
        self._bar_items: list[int] = []
        self._bubbles: list[dict] = []
        self._width = 0
        self._tick_count = 0
        self._rng = random.Random(7)
        if _BACKDROP is not None:
            _BACKDROP.attach(self)
        self.bind("<Configure>", self._on_resize, add="+")
        self.bind("<<BackdropChanged>>", lambda _e: self._draw_static(), add="+")
        self._job = self.after(50, self._animate)

    # ---- public
    def set_status(self, text: str, state: str, tags: str) -> None:
        if text != self._status:
            self._scroll = 0
        self._status, self._state, self._tags = text, state, tags

    def set_levels(self, mic: float, discord: float, playing: bool) -> None:
        self._levels = {"mic": mic, "discord": discord}
        self._playing = playing

    def destroy(self) -> None:
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
            self._job = None
        super().destroy()

    # ---- helpers
    def _poly(self, x0, y0, x1, y1, r, **kw):
        return self.create_polygon(_round_points(x0, y0, x1, y1, r), smooth=True, **kw)

    def _frost(self, x0, y0, x1, y1, r) -> None:
        """Frosted glass: the wallpaper behind, blurred to its row average and washed with white."""
        bd = _BACKDROP
        h = int(y1 - y0)
        for i in range(h):
            y = y0 + i + 0.5
            dy = max(0.0, max(y0 + r - y, y - (y1 - r)))
            dx = r - math.sqrt(max(0.0, r * r - dy * dy)) if dy > 0 else 0.0
            base = bd.sample(x0, y, x1, y + 1) if bd else _rgb(BG)
            t = i / max(1, h - 1)
            wash = min(0.97, 0.74 + (0.17 if t < 0.45 else 0.03) * (1 - t))
            self.create_line(x0 + dx, y, x1 - dx, y, fill=_hex(*_mix(base, (255, 255, 255), wash)),
                             tags=("scene",))

    @staticmethod
    def _level_color(frac: float) -> str:
        if frac > 0.92:
            return "#ff9f0a"
        return _hex(*_ramp([(0, "#30d158"), (0.55, "#36c5e8"), (1, "#0a84ff")], frac))

    def _spawn(self, b: dict, anywhere: bool) -> None:
        w = max(self._width, 400)
        b["r"] = self._rng.uniform(3, 10)
        b["x"] = self._rng.uniform(0, w)
        b["y"] = self._rng.uniform(0, self.HEIGHT) if anywhere else self.HEIGHT + b["r"] + self._rng.uniform(0, 30)
        b["v"] = self._rng.uniform(0.2, 0.6)
        b["phase"] = self._rng.uniform(0, math.tau)

    def _draw_bubble(self, b: dict) -> None:
        x, y, r = b["x"], b["y"], b["r"]
        self.coords(b["ring"], x - r, y - r, x + r, y + r)
        self.coords(b["shine"], x - r * 0.65, y - r * 0.65, x + r * 0.1, y + r * 0.1)

    # ---- static scene
    def _on_resize(self, event) -> None:
        if event.width != self._width:
            self._width = event.width
            self._draw_static()

    def _draw_static(self) -> None:
        self.delete("scene")
        w, h = max(self._width, 400), self.HEIGHT
        self._bubbles = []
        for _ in range(self.BUBBLES):
            b: dict = {}
            self._spawn(b, anywhere=True)
            b["ring"] = self.create_oval(0, 0, 1, 1, outline="#f6fcff", width=1, tags=("scene",))
            b["shine"] = self.create_arc(0, 0, 1, 1, start=100, extent=80, style="arc", outline="#ffffff", width=2,
                                         tags=("scene",))
            self._draw_bubble(b)
            self._bubbles.append(b)
        sh = "#2a77b8"
        for dx, col in ((1, sh), (0, "#ffffff")):
            self.create_text(18 + dx, 16 + dx, anchor="w", text="I  S U P P O S E", fill=col, font=(SEMI, 8),
                             tags=("scene",))
            self.create_text(16 + dx, 42 + dx, anchor="w", text="Chapinator", fill=col, font=(LOGO, 25),
                             tags=("scene",))
            self.create_text(18 + dx, 66 + dx, anchor="w", text=f"version {self.version}", fill=col, font=(UI, 8),
                             tags=("scene",))
        # frosted status capsule
        x0, y0, x1, y1 = self.LOGO_W, 9, w - 12, h - 9
        r = 22
        self._poly(x0 + 2, y0 + 5, x1 - 2, y1 + 5, r, fill="#76a6d0", outline="", tags=("scene",))
        self._poly(x0, y0 + 1.5, x1, y1 + 1.5, r, fill="#a3c7e6", outline="", tags=("scene",))
        self._frost(x0, y0, x1, y1, r)
        self._poly(x0, y0, x1, y1, r, fill="", outline="#ffffff", width=1.5, tags=("scene",))
        self.create_line(x0 + r, y0 + 2, x1 - r, y0 + 2, fill="#ffffff", width=2, tags=("scene",))
        vw = self.BARS * 8 + 4
        vx0 = x1 - vw - 18
        self._vis_box = (vx0, y0 + 14, x1 - 18, y1 - 14)
        self.create_line(vx0 - 12, y0 + 14, vx0 - 12, y1 - 14, fill="#d5e6f4", tags=("scene",))
        self._text_box = (x0 + 20, vx0 - 22)
        self._items = {
            "glyph": self.create_oval(x0 + 20, y0 + 13, x0 + 30, y0 + 23, fill=STATE_COLORS["gray"], outline="",
                                      tags=("scene",)),
            "status": self.create_text(x0 + 38, y0 + 18, anchor="w", text="", fill=TEXT, font=self._status_font,
                                       tags=("scene",)),
            "tags": self.create_text(x0 + 20, y0 + 37, anchor="w", text="", fill=DIM, font=self._small,
                                     tags=("scene",)),
        }
        avail = (vx0 - 22) - (x0 + 20)
        half = (avail - 18) // 2
        self._meters = {}
        for i, (key, label) in enumerate((("mic", "Mic"), ("discord", "Discord"))):
            mx = x0 + 20 + i * (half + 18)
            y = y1 - 14
            self.create_text(mx, y, anchor="w", text=label, fill=DIM, font=self._small, tags=("scene",))
            tx0, tx1 = mx + 50, mx + half - 4
            self.create_line(tx0, y, tx1, y, width=7, capstyle="round", fill="#dbe8f3", tags=("scene",))
            fill = self.create_line(tx0, y, tx0 + 0.1, y, width=7, capstyle="round", fill=self._level_color(0),
                                    state="hidden", tags=("scene",))
            self._meters[key] = (fill, tx0, tx1, y)
        bx0, by0, bx1, by1 = self._vis_box
        self._bar_items = []
        for b in range(self.BARS):
            x = bx0 + 4 + b * 8
            self._bar_items.append(self.create_line(x, by1, x, by1 - 0.1, width=5, capstyle="round",
                                                    fill="#d9e8f4", tags=("scene",)))
        self.tag_lower("backdrop")
        self._render_text()

    # ---- live parts
    def _fit(self, text: str, width: float) -> str:
        if self._status_font.measure(text) <= width:
            return text
        loop = text + "     \u2022     "
        k = self._scroll % len(loop)
        doubled = loop + loop
        lo, hi = 1, len(loop)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self._status_font.measure(doubled[k:k + mid]) <= width:
                lo = mid
            else:
                hi = mid - 1
        return doubled[k:k + lo]

    def _render_text(self) -> None:
        if not self._items:
            return
        x_text, x_end = self._text_box[0] + 18, self._text_box[1]
        self.itemconfigure(self._items["status"], text=self._fit(self._status, x_end - x_text))
        self.itemconfigure(self._items["glyph"], fill=STATE_COLORS.get(self._state, ACCENT))
        self.itemconfigure(self._items["tags"], text=self._tags)

    def _animate(self) -> None:
        self._job = None
        try:
            self._tick_count += 1
            if self._tick_count % 4 == 0:
                self._scroll += 1
            if self._items:
                self._render_text()
                self._animate_bubbles()
                self._animate_levels()
        except tk.TclError:
            return
        self._job = self.after(50, self._animate)

    def _animate_bubbles(self) -> None:
        t = self._tick_count * 0.05
        for b in self._bubbles:
            b["y"] -= b["v"]
            b["x"] += 0.22 * math.sin(t + b["phase"])
            if b["y"] + b["r"] < 0:
                self._spawn(b, anywhere=False)
            self._draw_bubble(b)

    def _animate_levels(self) -> None:
        for key, (item, tx0, tx1, y) in self._meters.items():
            target = self._levels.get(key, 0.0)
            cur = self._meter[key]
            cur += (target - cur) * (0.6 if target > cur else 0.18)
            self._meter[key] = cur
            if cur < 0.02:
                self.itemconfigure(item, state="hidden")
            else:
                self.coords(item, tx0, y, tx0 + (tx1 - tx0) * min(1.0, cur), y)
                self.itemconfigure(item, state="normal", fill=self._level_color(cur))
        energy = max(self._levels.values()) if self._levels else 0.0
        if self._playing:
            energy = max(energy, 0.55 + 0.35 * random.random())
        bx0, by0, bx1, by1 = self._vis_box
        span = by1 - by0
        for b, item in enumerate(self._bar_items):
            shape = 0.55 + 0.45 * math.sin((b + 1) / (self.BARS + 1) * math.pi) ** 0.6
            target = energy * shape * (0.45 + 0.75 * random.random()) if energy > 0.03 else 0.0
            cur = self._bars[b]
            cur += (target - cur) * (0.65 if target > cur else 0.2)
            self._bars[b] = cur
            x = self.coords(item)[0]
            self.coords(item, x, by1, x, by1 - max(0.1, min(1.0, cur) * span))
            self.itemconfigure(item, fill=self._level_color(min(cur, 0.9)) if cur > 0.03 else "#d9e8f4")
