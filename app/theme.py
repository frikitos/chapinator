"""'Liquid Aero' skin: mint liquid-glass cards over a Vista-style aurora sky (Frutiger Aero).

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
BG = "#cfe8ef"          # flat colour behind glass where there is no wallpaper (wizard)
PANEL = "#e9f6f4"       # frosted card surface
EDGE = "#b6d8d3"
FIELD = "#fbfefd"
TEXT = "#123139"
DIM = "#557479"
ACCENT = "#1592d6"
GOOD = "#1f9d48"
BAD = "#d93636"
WARN = "#b56f00"
INFO = "#0f7cc4"
LCD_BG = "#d8eeea"      # inset status boxes inside cards
STATE_COLORS = {"green": "#2fbf5b", "orange": "#ff9f0a", "red": "#ff3b30", "blue": "#0a84ff",
                "gray": "#8e9bab", "yellow": "#e6b800"}
SHADOW = "#3f7fae"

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

    # Vista-style aurora: luminous ribbons over a deep-to-pale sky, a few soft clouds up top and
    # a green "meadow" glow along the bottom (Frutiger Aero).
    RIBBONS = [  # (centre y as a fraction, amplitude, waves across the window, phase, width px, strength)
        (0.40, 0.16, 0.9, 0.6, 46, 0.55), (0.52, 0.12, 1.2, 2.4, 22, 0.75), (0.63, 0.18, 0.7, 4.0, 60, 0.4),
        (0.30, 0.08, 1.6, 1.2, 12, 0.6),
    ]
    CLOUDS = [(0.62, 0.14), (0.82, 0.12), (0.97, 0.16)]   # beside the tab pills, clear of the logo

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
        t = ys / max(1, h - 1)
        sky = np.stack([np.interp(t, [0, 0.45, 1], [c0, c1, c2]) for c0, c1, c2 in
                        zip(_rgb("#1c6fd1"), _rgb("#3aa2e8"), _rgb("#9fdcf3"))], axis=-1).astype(np.float32)
        img = sky
        white = np.array((255, 255, 255), np.float32)
        rng = np.random.default_rng(3)
        for fx, fy in self.CLOUDS:            # soft cumulus: clusters of blurred puffs
            for _ in range(7):
                cx = (fx + rng.uniform(-0.06, 0.06)) * w
                cy = (fy + rng.uniform(-0.02, 0.05)) * h
                rad = rng.uniform(0.035, 0.07) * max(w, h)
                a = (np.exp(-(((xs - cx) / (rad * 1.6)) ** 2 + ((ys - cy) / rad) ** 2)) * 0.55)[..., None]
                img = img * (1 - a) + white * a
        for cy, amp, waves, phase, width, strength in self.RIBBONS:
            centre = (cy + amp * np.sin(xs / w * waves * 2 * np.pi + phase)) * h
            d = np.abs(ys - centre)
            glow = np.exp(-(d / (width * 2.2)) ** 2) * 0.35 + np.exp(-(d / max(2.0, width * 0.18)) ** 2) * 0.6
            fade = np.clip(np.sin(xs / w * np.pi) * 1.3, 0, 1)
            a = (glow * fade * strength)[..., None]
            img = img * (1 - a) + np.array(_rgb("#dff8ff"), np.float32) * a
        meadow = np.clip((t - 0.78) / 0.22, 0, 1) ** 1.4
        hill = 0.5 + 0.5 * np.sin(xs / w * 2.3 * np.pi + 0.7)
        a = (meadow * (0.55 + 0.25 * hill))[..., None]
        img = img * (1 - a) + np.array(_rgb("#5fcf6a"), np.float32) * a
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

    glass = [(0, "#f4fcfa"), (0.5, "#d9f0eb"), (1, "#c3e6df")]
    btn = {
        "normal": capsule(px(44), px(28), glass, "#7fbdb3", PANEL, shadow=0.45, highlight=0.55),
        "active": capsule(px(44), px(28), [(0, "#f2fbff"), (0.5, "#cdebf8"), (1, "#a9dcf2")], "#4aa6d6", PANEL,
                          shadow=0.5, highlight=0.55),
        "pressed": capsule(px(44), px(28), [(0, "#b5dcd5"), (1, "#d2ece7")], "#5f9f96", PANEL, shadow=0.2,
                           highlight=0.15),
        "disabled": capsule(px(44), px(28), [(0, "#e6f0ee"), (1, "#dde9e6")], "#c5d8d4", PANEL, highlight=0.1),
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
    field_img = capsule(px(30), px(28), white, "#a9cfc9", PANEL, radius=px(9), highlight=0.0)
    field_focus = capsule(px(30), px(28), white, "#2ea3dc", PANEL, radius=px(9), highlight=0.0)
    field_off = capsule(px(30), px(28), [(0, "#f3f6f9"), (1, "#f3f6f9")], "#dbe3ea", PANEL, radius=px(9),
                        highlight=0.0)
    trough = capsule(px(20), px(6), [(0, "#b7d6d1"), (1, "#cfe6e2")], "#a9cbc5", PANEL, highlight=0.0)
    knob = _circle_img(px(22), [(0, "#e9f8ff"), (0.5, "#5cc2f2"), (1, "#1a86c9")], "#0f5f93", PANEL, shadow=0.55)
    knob_hot = _circle_img(px(22), [(0, "#f5fcff"), (0.5, "#7fd2f7"), (1, "#2696d6")], "#0f5f93", PANEL, shadow=0.6)
    bar_trough = capsule(px(20), px(10), [(0, "#c3dfda"), (1, "#d6ebe7")], "#afd0ca", PANEL, highlight=0.0)
    bar = capsule(px(20), px(10), [(0, "#4fb4ff"), (1, "#0a84ff")], "#0a6fd6", "#dde7ef", highlight=0.35)
    vthumb = capsule(px(8), px(30), [(0, "#a9cdc7"), (1, "#a9cdc7")], "#98c0b9", PANEL, radius=px(3.5),
                     highlight=0.0)
    vthumb_hot = capsule(px(8), px(30), [(0, "#7fb2aa"), (1, "#7fb2aa")], "#6fa49c", PANEL, radius=px(3.5),
                         highlight=0.0)
    vtrough = capsule(px(8), px(30), [(0, PANEL), (1, PANEL)], PANEL, PANEL, radius=px(3.5), highlight=0.0)
    sw = {(on, hot): _switch(px(34), px(20), on, hot, PANEL) for on in (False, True) for hot in (False, True)}
    rad_off = _circle_img(px(17), [(0, "#ffffff"), (1, "#e6f3f0")], "#8fbab3", PANEL)
    rad_hot = _circle_img(px(17), [(0, "#ffffff"), (1, "#eaf4fe")], ACCENT, PANEL)
    rad_on = _circle_img(px(17), [(0, "#6fd0ff"), (1, "#1584cf")], "#0f5f93", PANEL, dot="#ffffff", dot_r=px(3))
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
    style.configure("TButton", foreground="#0f3f47", padding=(px(14), px(4)), font=(UI, 9), anchor="center")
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
    style.configure("WizHeader.TLabel", background=BG, foreground="#0e3b4a", font=(LOGO, 19))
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


# ------------------------------------------------------------ canvas glass helpers
def _gloss_round(canvas: tk.Canvas, x0, y0, x1, y1, r, top: str, bottom: str, rim: str, tags=(),
                 sheen: float = 0.55) -> None:
    """Glossy rounded shape on a canvas: vertical gradient lines, bright upper sheen, rim."""
    h = int(y1 - y0)
    for i in range(h):
        y = y0 + i + 0.5
        dy = max(0.0, max(y0 + r - y, y - (y1 - r)))
        dx = r - math.sqrt(max(0.0, r * r - dy * dy)) if dy > 0 else 0.0
        t = i / max(1, h - 1)
        col = _mix(_rgb(top), _rgb(bottom), t)
        if t < 0.48:
            col = _mix(col, (255, 255, 255), sheen * (1 - t / 0.48) ** 1.2 * 0.8 + 0.12 * sheen)
        canvas.create_line(x0 + dx, y, x1 - dx, y, fill=_hex(*col), tags=tags)
    canvas.create_polygon(_round_points(x0, y0, x1, y1, r), smooth=True, fill="", outline=rim, width=1.2, tags=tags)


def _gloss_circle(canvas: tk.Canvas, cx, cy, r, top: str, bottom: str, rim: str, tags=()) -> None:
    for i in range(int(2 * r)):
        y = cy - r + i + 0.5
        dx = math.sqrt(max(0.0, r * r - (y - cy) ** 2))
        t = i / max(1, 2 * r - 1)
        col = _mix(_rgb(top), _rgb(bottom), t)
        if t < 0.5:
            col = _mix(col, (255, 255, 255), 0.55 * (1 - t / 0.5) ** 1.3)
        canvas.create_line(cx - dx, y, cx + dx, y, fill=_hex(*col), tags=tags)
    canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=rim, width=1.3, tags=tags)
    canvas.create_oval(cx - r * 0.62, cy - r * 0.88, cx + r * 0.62, cy - r * 0.12, outline="", fill="",
                       tags=tags)


def leaf(canvas: tk.Canvas, bx, by, length, angle_deg, tags=(), flip=False) -> None:
    """A glossy Aero leaf: two-tone halves, a light sheen and a vein."""
    a = math.radians(angle_deg)
    ux, uy = math.cos(a), math.sin(a)
    nx, ny = -uy, ux
    width = length * 0.36

    def pt(t, side):
        w = width * math.sin(math.pi * t) ** 0.85 * side
        cx, cy = bx + ux * length * t, by + uy * length * t
        return cx + nx * w, cy + ny * w

    ts = [i / 14 for i in range(15)]
    left = [c for t in ts for c in pt(t, 1)]
    right = [c for t in ts for c in pt(t, -1)]
    spine = [c for t in ts for c in pt(t, 0)]
    dark, light = ("#2f9a3a", "#7fdc5a") if not flip else ("#7fdc5a", "#2f9a3a")
    canvas.create_polygon(left + spine[::-1], smooth=True, fill=dark, outline="", tags=tags)
    canvas.create_polygon(right + spine[::-1], smooth=True, fill=light, outline="", tags=tags)
    sheen = [c for t in ts[2:12] for c in pt(t, -0.55)] + [c for t in ts[2:12][::-1] for c in pt(t, -0.15)]
    canvas.create_polygon(sheen, smooth=True, fill="#c9f7a8", outline="", tags=tags)
    canvas.create_line(*spine, fill="#e6ffd0", width=1.2, smooth=True, tags=tags)
    canvas.create_polygon(left + right[::-1], smooth=True, fill="", outline="#1f6e2a", width=1, tags=tags)


# ------------------------------------------------------------ glass tab bar
class GlassTabs(tk.Canvas):
    """Privacy notice capsule plus separate glossy pill tabs that drive a tab-less ttk.Notebook."""

    HEIGHT = 78

    def __init__(self, parent: tk.Misc, notebook: ttk.Notebook, labels: list[str], notice: str) -> None:
        super().__init__(parent, height=self.HEIGHT, highlightthickness=0, bd=0, bg=BG)
        self.nb = notebook
        self.labels = labels
        self.notice = notice
        self._font = tkfont.Font(family=SEMI, size=9)
        self._nfont = tkfont.Font(family=UI, size=9)
        self._sel = 0
        self._pills: list[tuple[float, float, float, float]] = []
        self._update: tuple[str, object] | None = None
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
            self._draw_pills()

    def _draw(self) -> None:
        self.delete("glass")
        w = max(self.winfo_width(), 400)
        tw = self._nfont.measure(self.notice)
        nx0, ny0, nx1, ny1 = 12, 6, min(w - 12, 12 + tw + 46), 32
        tint = self._tint(nx0, ny0, nx1, ny1)
        self.create_polygon(_round_points(nx0, ny0 + 2, nx1, ny1 + 2, 13), smooth=True,
                            fill=_hex(*_mix(tint, (10, 40, 70), 0.25)), outline="", tags=("glass",))
        self.create_polygon(_round_points(nx0, ny0, nx1, ny1, 13), smooth=True,
                            fill=_hex(*_mix(tint, (255, 249, 228), 0.86)), outline="#ffffff", width=1.5,
                            tags=("glass",))
        cy = (ny0 + ny1) / 2
        self.create_oval(nx0 + 14, cy - 4, nx0 + 22, cy + 4, fill="#ff9f0a", outline="#c46f00", tags=("glass",))
        self.create_text(nx0 + 31, cy, anchor="w", text=self.notice, fill="#5a4100", font=self._nfont,
                         tags=("glass",))
        self._pills = []
        x = 12
        for label in self.labels:
            wd = self._font.measure(label) + 32
            self._pills.append((x, 42, x + wd, 70))
            x += wd + 8
        self._draw_pills()
        self._draw_update()
        self.tag_lower("backdrop")

    def set_update(self, text: str | None, on_click) -> None:
        """Show (or hide, text=None) a glossy green 'Update to x.y' capsule at the right of the tabs."""
        self._update = (text, on_click) if text else None
        self._draw_update()

    def _draw_update(self) -> None:
        self.delete("update")
        if not self._update or not self._pills:
            return
        text, cb = self._update
        w = max(self.winfo_width(), 400)
        tw = self._font.measure(text) + 34
        x1 = w - 12
        x0 = max(self._pills[-1][2] + 12, x1 - tw)
        y0, y1 = 42, 70
        self.create_polygon(_round_points(x0 + 1, y0 + 2.5, x1 - 1, y1 + 2.5, 14), smooth=True, fill="#2f6f3a",
                            outline="", tags=("glass", "update"))
        _gloss_round(self, x0, y0, x1, y1, 14, "#8fe86a", "#2f9e2a", "#1f6e1c", tags=("glass", "update"))
        self.create_text((x0 + x1) / 2, (y0 + y1) / 2 + 0.5, text=text, font=self._font, fill="#ffffff",
                         tags=("glass", "update"))
        if cb is not None:
            self.tag_bind("update", "<Button-1>", lambda _e: cb())
            self.tag_bind("update", "<Enter>", lambda _e: self.configure(cursor="hand2"))
            self.tag_bind("update", "<Leave>", lambda _e: self.configure(cursor=""))
        else:
            self.tag_unbind("update", "<Button-1>")

    def _draw_pills(self) -> None:
        self.delete("pill")
        for i, ((x0, y0, x1, y1), label) in enumerate(zip(self._pills, self.labels)):
            tag = f"pill{i}"
            sel = i == self._sel
            self.create_polygon(_round_points(x0 + 1, y0 + 2.5, x1 - 1, y1 + 2.5, 14), smooth=True,
                                fill="#2f6f93", outline="", tags=("glass", "pill", tag))
            if sel:
                _gloss_round(self, x0, y0, x1, y1, 14, "#5fd0c2", "#178f86", "#0d6a63", tags=("glass", "pill", tag))
            else:
                _gloss_round(self, x0, y0, x1, y1, 14, "#e9f7f4", "#b5ded7", "#ffffff", tags=("glass", "pill", tag),
                             sheen=0.6)
            self.create_text((x0 + x1) / 2, (y0 + y1) / 2 + 0.5, text=label, font=self._font,
                             fill="#ffffff" if sel else "#174a52", tags=("glass", "pill", tag))
            self.tag_bind(tag, "<Button-1>", lambda _e, i=i: self._click(i))
            self.tag_bind(tag, "<Enter>", lambda _e: self.configure(cursor="hand2"))
            self.tag_bind(tag, "<Leave>", lambda _e: self.configure(cursor=""))

    def _click(self, i: int) -> None:
        try:
            self.nb.select(i)
        except tk.TclError:
            pass


# ------------------------------------------------------------- header: media-player widget
class PlayerHeader(tk.Canvas):
    """Aurora strip with drifting bubbles, leaves and the logo, plus a glossy media-player style
    widget: round orb buttons (listen / say it now) and a blue LCD with big listening-time digits,
    a scrolling status line, level meters and an equalizer. Meters and equalizer only move with
    real audio levels (and while the phrase plays)."""

    HEIGHT = 92
    LOGO_W = 236
    BARS = 12
    BUBBLES = 10
    LCD_TEXT = "#e4f7ff"
    LCD_DIM = "#9fd3f5"

    def __init__(self, parent: tk.Misc, version: str, on_listen=None, on_say=None) -> None:
        super().__init__(parent, height=self.HEIGHT, highlightthickness=0, bd=0, bg="#3aa2e8")
        self.version = version
        self.on_listen = on_listen
        self.on_say = on_say
        self._status_font = tkfont.Font(family=UI, size=9)
        self._small = tkfont.Font(family=SEMI, size=7)
        self._digits = tkfont.Font(family=LOGO, size=21)
        self._status = "Starting..."
        self._state = "gray"
        self._tags = ""
        self._clock: float | None = None
        self._listening = False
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
    def set_status(self, text: str, state: str, tags: str, clock: float | None = None,
                   listening: bool = False) -> None:
        if text != self._status:
            self._scroll = 0
        changed = listening != self._listening
        self._status, self._state, self._tags, self._clock = text, state, tags, clock
        self._listening = listening
        if changed and self._items:
            self._draw_orb_glyph()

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
    @staticmethod
    def _level_color(frac: float) -> str:
        if frac > 0.92:
            return "#ffb340"
        return _hex(*_ramp([(0, "#7dff9a"), (0.55, "#7fe9ff"), (1, "#ffffff")], frac))

    def _spawn(self, b: dict, anywhere: bool) -> None:
        w = max(self._width, 400)
        b["r"] = self._rng.uniform(3, 11)
        b["x"] = self._rng.uniform(0, w)
        b["y"] = self._rng.uniform(0, self.HEIGHT) if anywhere else self.HEIGHT + b["r"] + self._rng.uniform(0, 30)
        b["v"] = self._rng.uniform(0.2, 0.6)
        b["phase"] = self._rng.uniform(0, math.tau)

    def _draw_bubble(self, b: dict) -> None:
        x, y, r = b["x"], b["y"], b["r"]
        self.coords(b["ring"], x - r, y - r, x + r, y + r)
        self.coords(b["shine"], x - r * 0.65, y - r * 0.65, x + r * 0.1, y + r * 0.1)
        self.coords(b["glint"], x + r * 0.25, y + r * 0.2, x + r * 0.5, y + r * 0.45)

    def _orb_click(self, which: str) -> None:
        cb = self.on_listen if which == "listen" else self.on_say
        if cb is not None:
            cb()

    def _draw_orb_glyph(self) -> None:
        self.delete("orbglyph")
        cx, cy, r = self._orb
        if self._listening:
            self.create_rectangle(cx - r * 0.3, cy - r * 0.3, cx + r * 0.3, cy + r * 0.3, fill="#ffffff",
                                  outline="#0b4f86", tags=("scene", "orbglyph", "orb_listen"))
        else:
            self.create_polygon(cx - r * 0.24, cy - r * 0.38, cx - r * 0.24, cy + r * 0.38, cx + r * 0.42, cy,
                                fill="#ffffff", outline="#0b4f86", tags=("scene", "orbglyph", "orb_listen"))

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
            b["ring"] = self.create_oval(0, 0, 1, 1, outline="#f2fbff", width=1, tags=("scene",))
            b["shine"] = self.create_arc(0, 0, 1, 1, start=100, extent=80, style="arc", outline="#ffffff", width=2,
                                         tags=("scene",))
            b["glint"] = self.create_oval(0, 0, 1, 1, outline="", fill="#e8f8ff", tags=("scene",))
            self._draw_bubble(b)
            self._bubbles.append(b)
        sh = "#14528a"
        for dx, col in ((1, sh), (0, "#ffffff")):
            self.create_text(18 + dx, 17 + dx, anchor="w", text="I  S U P P O S E", fill=col, font=(SEMI, 8),
                             tags=("scene",))
            self.create_text(16 + dx, 44 + dx, anchor="w", text="Chapinator", fill=col, font=(LOGO, 25),
                             tags=("scene",))
            self.create_text(18 + dx, 70 + dx, anchor="w", text=f"version {self.version}", fill=col, font=(UI, 8),
                             tags=("scene",))
        # widget body: glossy silver-blue capsule
        x0, y0, x1, y1 = self.LOGO_W, 8, w - 12, h - 9
        r = 26
        self.create_polygon(_round_points(x0 + 2, y0 + 5, x1 - 2, y1 + 5, r), smooth=True, fill="#1b5c95",
                            outline="", tags=("scene",))
        _gloss_round(self, x0, y0, x1, y1, r, "#f4f9fd", "#bcd3e6", "#ffffff", tags=("scene",), sheen=0.5)
        self.create_polygon(_round_points(x0 + 1, y0 + 1, x1 - 1, y1 - 1, r - 1), smooth=True, fill="",
                            outline="#8fb0cc", width=1, tags=("scene",))
        leaf(self, x0 + 14, y1 + 6, 34, -150, tags=("scene",))           # leaves peeking from the corners
        leaf(self, x0 + 18, y1 + 7, 24, -112, tags=("scene",), flip=True)
        leaf(self, x1 - 22, y1 + 6, 30, -28, tags=("scene",), flip=True)
        # orb buttons
        ocx, ocy, orr = x0 + 36, (y0 + y1) / 2, 24
        self._orb = (ocx, ocy, orr)
        self.create_oval(ocx - orr - 3, ocy - orr - 2, ocx + orr + 3, ocy + orr + 4, fill="#8fb0cc", outline="",
                         tags=("scene",))
        _gloss_circle(self, ocx, ocy, orr, "#7fcbff", "#0d5fb0", "#0b4f86", tags=("scene", "orb_listen"))
        self._draw_orb_glyph()
        scx, scy, sr = x0 + 80, ocy + 9, 13
        _gloss_circle(self, scx, scy, sr, "#e6f3fb", "#8fb5d2", "#5f86a8", tags=("scene", "orb_say"))
        self.create_text(scx, scy, text="\u266a", fill="#0e4f86", font=(SEMI, 10), tags=("scene", "orb_say"))
        self.create_text(scx, scy - sr - 7, text="SAY IT", fill="#476b8a", font=self._small, tags=("scene",))
        for tag, which in (("orb_listen", "listen"), ("orb_say", "say")):
            self.tag_bind(tag, "<Button-1>", lambda _e, wh=which: self._orb_click(wh))
            self.tag_bind(tag, "<Enter>", lambda _e: self.configure(cursor="hand2"))
            self.tag_bind(tag, "<Leave>", lambda _e: self.configure(cursor=""))
        # blue LCD
        lx0, ly0, lx1, ly1 = x0 + 104, y0 + 9, x1 - 16, y1 - 9
        self.create_polygon(_round_points(lx0 - 2, ly0 - 2, lx1 + 2, ly1 + 2, 14), smooth=True, fill="#6f93b3",
                            outline="", tags=("scene",))
        _gloss_round(self, lx0, ly0, lx1, ly1, 12, "#2a86d8", "#0b3f86", "#0a3266", tags=("scene",), sheen=0.32)
        eq_w = self.BARS * 7 + 6
        ex0 = lx1 - eq_w - 10
        self._vis_box = (ex0, ly0 + 9, lx1 - 10, ly1 - 8)
        digits_w = self._digits.measure("00:00:00") + 6
        tx0 = lx0 + 12
        self._items = {
            "tags": self.create_text(tx0, ly0 + 10, anchor="w", text="", fill=self.LCD_DIM, font=self._small,
                                     tags=("scene",)),
            "clock": self.create_text(tx0, ly0 + 31, anchor="w", text="--:--:--", fill=self.LCD_TEXT,
                                      font=self._digits, tags=("scene",)),
            "glyph": self.create_oval(tx0 + digits_w + 4, ly0 + 21, tx0 + digits_w + 12, ly0 + 29,
                                      fill=STATE_COLORS["gray"], outline="", tags=("scene",)),
            "status": self.create_text(tx0 + digits_w + 18, ly0 + 25, anchor="w", text="", fill=self.LCD_TEXT,
                                       font=self._status_font, tags=("scene",)),
        }
        self._text_box = (tx0 + digits_w + 18, ex0 - 12)
        mx0, mx1 = tx0 + digits_w + 18, ex0 - 14
        self._meters = {}
        for i, (key, label) in enumerate((("mic", "MIC"), ("discord", "DSC"))):
            y = ly1 - 17 + i * 10
            self.create_text(mx0, y, anchor="w", text=label, fill=self.LCD_DIM, font=self._small, tags=("scene",))
            a, b = mx0 + 28, mx1
            self.create_line(a, y, b, y, width=4, capstyle="round", fill="#2a5f9a", tags=("scene",))
            fill = self.create_line(a, y, a + 0.1, y, width=4, capstyle="round", fill=self._level_color(0),
                                    state="hidden", tags=("scene",))
            self._meters[key] = (fill, a, b, y)
        bx0, by0, bx1, by1 = self._vis_box
        self._bar_items = []
        for b in range(self.BARS):
            x = bx0 + 4 + b * 7
            self._bar_items.append(self.create_line(x, by1, x, by1 - 0.1, width=4, capstyle="round",
                                                    fill="#2a5f9a", tags=("scene",)))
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
        x_text, x_end = self._text_box
        self.itemconfigure(self._items["status"], text=self._fit(self._status, x_end - x_text))
        self.itemconfigure(self._items["glyph"], fill=STATE_COLORS.get(self._state, ACCENT))
        self.itemconfigure(self._items["tags"], text=self._tags)
        if self._clock is None:
            clock = "--:--:--"
        else:
            s = int(self._clock)
            clock = f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"
        self.itemconfigure(self._items["clock"], text=clock)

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
        for key, (item, a, b, y) in self._meters.items():
            target = self._levels.get(key, 0.0)
            cur = self._meter[key]
            cur += (target - cur) * (0.6 if target > cur else 0.18)
            self._meter[key] = cur
            if cur < 0.02:
                self.itemconfigure(item, state="hidden")
            else:
                self.coords(item, a, y, a + (b - a) * min(1.0, cur), y)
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
            self.itemconfigure(item, fill=self._level_color(min(cur, 0.9)) if cur > 0.03 else "#2a5f9a")
