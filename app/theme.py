"""'Aero' skin: Frutiger Aero look (sky gradients, glossy aqua glass, green, bubbles).

Everything is drawn with plain Tk: the glossy buttons, tabs, sliders and LEDs are small
images generated at start-up, so no image files or extra libraries are needed.
"""
from __future__ import annotations

import math
import random
import sys
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

# ------------------------------------------------------------------ palette
BG = "#e3f1fb"          # window: pale sky
PANEL = "#ffffff"       # cards, wizard body
EDGE = "#bcd8ec"        # card borders
FIELD = "#ffffff"
TEXT = "#14324d"
DIM = "#5f7c96"
ACCENT = "#1683d4"      # aqua blue
GOOD = "#23913a"
BAD = "#cf3b3b"
WARN = "#b87400"
INFO = "#1683d4"
TICKER_BG = "#fff7d9"
TICKER_FG = "#6b4d00"
LCD_BG = "#f1f9ff"      # glass status boxes
STATE_COLORS = {"green": "#22a447", "orange": "#e8890c", "red": "#d93a3a", "blue": "#1683d4",
                "gray": "#7f93a6", "yellow": "#d1a200"}

if sys.platform == "win32":
    UI, LOGO, SEMI, MONO = "Segoe UI", "Segoe UI Light", "Segoe UI Semibold", "Consolas"
else:
    UI, LOGO, SEMI, MONO = "DejaVu Sans", "DejaVu Sans", "DejaVu Sans", "DejaVu Sans Mono"

_IMAGES: list[tk.PhotoImage] = []    # keep generated images alive


# ------------------------------------------------------------ pixel helpers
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


def _raster(w: int, h: int, radius: float, stops, border: str | None, under: str,
            vertical: bool = True, square_bottom: bool = False, circle: bool = False,
            highlight: float = 0.0) -> tk.PhotoImage:
    """Anti-aliased rounded rectangle (or circle) with a glossy gradient fill."""
    img = tk.PhotoImage(width=w, height=h)
    under_c = _rgb(under)
    edge_c = _rgb(border) if border else None
    rows, clear = [], []
    cx, cy = w / 2, h / 2
    for y in range(h):
        row = []
        for x in range(w):
            px, py = x + 0.5, y + 0.5
            if circle:
                d = math.hypot(px - cx, py - cy) - min(w, h) / 2
            else:
                r = 0.0 if (square_bottom and py > cy) else radius
                qx = abs(px - cx) - (w / 2 - r)
                qy = abs(py - cy) - (h / 2 - r)
                d = math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - r
            cover = max(0.0, min(1.0, 0.5 - d))
            if cover <= 0.02:
                row.append(under)
                clear.append((x, y))
                continue
            t = (py / h) if vertical else (px / w)
            col = _ramp(stops, t)
            if highlight and circle:
                hd = math.hypot((px - cx) / (w * 0.32), (py - h * 0.32) / (h * 0.2))
                col = _mix(col, (255, 255, 255), highlight * max(0.0, 1 - hd))
            if edge_c is not None:
                col = _mix(col, edge_c, max(0.0, min(1.0, d + 1.5)))
            row.append(_hex(*_mix(under_c, col, cover)))
        rows.append("{" + " ".join(row) + "}")
    img.put(" ".join(rows))
    for x, y in clear:
        img.transparency_set(x, y, True)
    _IMAGES.append(img)
    return img


def _gloss(top: str, mid_hi: str, mid_lo: str, bottom: str):
    """The classic 'aqua' gloss: bright upper half, hard step, glowing bottom."""
    return [(0.0, top), (0.48, mid_hi), (0.52, mid_lo), (1.0, bottom)]


# --------------------------------------------------------------------- apply
def apply(root: tk.Misc) -> ttk.Style:
    style = ttk.Style(root)
    if "chap-aero" in style.theme_names():
        style.theme_use("chap-aero")
        return style
    s = max(1.0, root.winfo_fpixels("1i") / 96.0)

    def px(n: float) -> int:
        return max(1, round(n * s))

    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
        try:
            tkfont.nametofont(name).configure(family=UI, size=9)
        except tk.TclError:
            pass
    try:
        tkfont.nametofont("TkFixedFont").configure(family=MONO, size=9)
    except tk.TclError:
        pass

    style.theme_create("chap-aero", parent="clam")
    style.theme_use("chap-aero")

    def gloss_btn(w, h, r, stops, edge, under=PANEL):
        return _raster(px(w), px(h), px(r), stops, edge, under)

    btn = {
        "normal": gloss_btn(28, 24, 6, _gloss("#ffffff", "#eef7fd", "#d9eefb", "#c6e6fa"), "#7eb3da"),
        "active": gloss_btn(28, 24, 6, _gloss("#f5fcff", "#d4f0ff", "#a6dcf8", "#cdf0ff"), "#3c9be0"),
        "pressed": gloss_btn(28, 24, 6, _gloss("#a5d6f4", "#bde2f8", "#cdebfb", "#e2f5ff"), "#2a7fc0"),
        "disabled": gloss_btn(28, 24, 6, [(0, "#f4f7fa"), (1, "#e9eff4")], "#c9d6e0"),
    }
    play = {
        "normal": gloss_btn(34, 32, 15, _gloss("#e2ffcf", "#9de978", "#52c22f", "#8ae563"), "#2f8a17"),
        "active": gloss_btn(34, 32, 15, _gloss("#f0ffe6", "#b2f293", "#62d03c", "#a2f27c"), "#2f8a17"),
        "pressed": gloss_btn(34, 32, 15, _gloss("#4fb02c", "#62c23c", "#74d44c", "#b0f28e"), "#256d12"),
        "disabled": gloss_btn(34, 32, 15, [(0, "#eef3ec"), (1, "#e1e9de")], "#bccab7"),
    }
    stop = {
        "normal": gloss_btn(34, 32, 15, _gloss("#fff0e0", "#ffc08a", "#ff8f45", "#ffb878"), "#c0560f"),
        "active": gloss_btn(34, 32, 15, _gloss("#fff7ee", "#ffd1a6", "#ffa060", "#ffc994"), "#c0560f"),
        "pressed": gloss_btn(34, 32, 15, _gloss("#f07a30", "#ff8f45", "#ffa060", "#ffd0a0"), "#9c440a"),
        "disabled": play["disabled"],
    }
    tab = {
        "normal": _raster(px(30), px(28), px(8), _gloss("#ffffff", "#f3f9fe", "#e2f1fb", "#eef7fd"), "#a9cce6", BG,
                          square_bottom=True),
        "active": _raster(px(30), px(28), px(8), _gloss("#ffffff", "#e6f6ff", "#c6e9fc", "#e0f4ff"), "#5aaee6", BG,
                          square_bottom=True),
        "selected": _raster(px(30), px(28), px(8), _gloss("#9ee0ff", "#48b4f5", "#1c8fe3", "#46b0f4"), "#0f6db8", BG,
                            square_bottom=True),
    }
    trough = _raster(px(16), px(8), px(4), [(0, "#bcd6e8"), (0.5, "#d8e9f4"), (1, "#f2f8fc")], "#9fbfd6", PANEL)
    orb = _raster(px(18), px(18), 0, [(0, "#eaf8ff"), (0.5, "#4cbcff"), (1, "#167fd0")], "#0f5f9e", PANEL,
                  circle=True, highlight=0.8)
    orb_hot = _raster(px(18), px(18), 0, [(0, "#f5fcff"), (0.5, "#74ceff"), (1, "#2a93e0")], "#0f5f9e", PANEL,
                      circle=True, highlight=0.9)
    bar = _raster(px(16), px(12), px(6), _gloss("#e6ffd6", "#8ee26a", "#46bb2c", "#7cdc5a"), "#2f8a17", "#e7f2f9")
    bar_trough = _raster(px(16), px(12), px(6), [(0, "#cfe2ef"), (1, "#f2f8fc")], "#a9c6da", PANEL)
    vthumb = _raster(px(10), px(30), px(5), _gloss("#ffffff", "#e8f4fc", "#cfe6f6", "#dcedf8"), "#8fbbdb", "#f3f9fd",
                     vertical=False)
    vthumb_hot = _raster(px(10), px(30), px(5), _gloss("#f2fbff", "#bfe6fb", "#7fcaf4", "#a9dcf8"), "#3c9be0",
                         "#f3f9fd", vertical=False)
    vtrough = _raster(px(10), px(30), px(5), [(0, "#e7f1f8"), (1, "#f6fafd")], None, PANEL, vertical=False)
    chk_off = _raster(px(15), px(15), px(4), _gloss("#ffffff", "#f4f9fd", "#e4f0f8", "#f0f7fc"), "#86aecb", PANEL)
    chk_on = _raster(px(15), px(15), px(4), _gloss("#e8ffd9", "#9be774", "#4cbf2c", "#86e05e"), "#2f8a17", PANEL)
    chk_hot = _raster(px(15), px(15), px(4), _gloss("#ffffff", "#eef8ff", "#d7eefc", "#e8f6ff"), "#3c9be0", PANEL)
    rad_off = _raster(px(15), px(15), 0, [(0, "#ffffff"), (1, "#dcebf6")], "#86aecb", PANEL, circle=True,
                      highlight=0.3)
    rad_on = _raster(px(15), px(15), 0, [(0, "#e2f6ff"), (0.5, "#45b6fa"), (1, "#1477cc")], "#0f5f9e", PANEL,
                     circle=True, highlight=0.7)
    rad_hot = _raster(px(15), px(15), 0, [(0, "#ffffff"), (1, "#d7eefc")], "#3c9be0", PANEL, circle=True,
                      highlight=0.3)

    style.element_create("Button.button", "image", btn["normal"], ("disabled", btn["disabled"]),
                         ("pressed", btn["pressed"]), ("active", btn["active"]), border=px(7), sticky="nsew")
    style.element_create("Play.button", "image", play["normal"], ("disabled", play["disabled"]),
                         ("pressed", play["pressed"]), ("active", play["active"]), border=px(15), sticky="nsew")
    style.element_create("Stop.button", "image", stop["normal"], ("disabled", stop["disabled"]),
                         ("pressed", stop["pressed"]), ("active", stop["active"]), border=px(15), sticky="nsew")
    style.element_create("Notebook.tab", "image", tab["normal"], ("selected", tab["selected"]),
                         ("active", tab["active"]), border=(px(9), px(9), px(9), px(4)), sticky="nsew")
    style.element_create("Horizontal.Scale.trough", "image", trough, border=px(4), sticky="ew")
    style.element_create("Horizontal.Scale.slider", "image", orb, ("pressed", orb_hot), ("active", orb_hot),
                         sticky="")
    style.element_create("Horizontal.Progressbar.trough", "image", bar_trough, border=px(6), sticky="nsew")
    style.element_create("Horizontal.Progressbar.pbar", "image", bar, border=px(6), sticky="nsew")
    style.element_create("Vertical.Scrollbar.trough", "image", vtrough, border=px(4), sticky="ns")
    style.element_create("Vertical.Scrollbar.thumb", "image", vthumb, ("pressed", vthumb_hot),
                         ("active", vthumb_hot), border=px(4), sticky="nsew")
    style.element_create("Checkbutton.indicator", "image", chk_off, ("selected", chk_on),
                         ("active", chk_hot), width=px(15), sticky="w", padding=(0, 0, px(6), 0))
    style.element_create("Radiobutton.indicator", "image", rad_off, ("selected", rad_on),
                         ("active", rad_hot), width=px(15), sticky="w", padding=(0, 0, px(6), 0))

    for name, elem in (("TButton", "Button.button"), ("Play.TButton", "Play.button"), ("Stop.TButton", "Stop.button")):
        style.layout(name, [(elem, {"sticky": "nsew", "children": [
            ("Button.padding", {"sticky": "nsew", "children": [("Button.label", {"sticky": "nsew"})]})]})])
    style.layout("Vertical.TScrollbar", [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
        ("Vertical.Scrollbar.thumb", {"expand": True, "sticky": "nsew"})]})])
    style.layout("TCheckbutton", [("Checkbutton.padding", {"sticky": "nsew", "children": [
        ("Checkbutton.indicator", {"side": "left", "sticky": ""}),
        ("Checkbutton.label", {"side": "left", "sticky": "nsew"})]})])
    style.layout("TRadiobutton", [("Radiobutton.padding", {"sticky": "nsew", "children": [
        ("Radiobutton.indicator", {"side": "left", "sticky": ""}),
        ("Radiobutton.label", {"side": "left", "sticky": "nsew"})]})])

    style.configure(".", background=PANEL, foreground=TEXT, font=(UI, 9), bordercolor=EDGE, lightcolor=EDGE,
                    darkcolor=EDGE, troughcolor="#e7f2f9", fieldbackground=FIELD, selectbackground="#3aa0e8",
                    selectforeground="#ffffff", insertcolor=TEXT, focuscolor=ACCENT, arrowcolor=ACCENT)
    style.map(".", foreground=[("disabled", "#9aabba")])
    style.configure("Window.TFrame", background=BG)
    style.configure("TLabelframe", background=PANEL, bordercolor=EDGE, lightcolor=PANEL, darkcolor=PANEL,
                    relief="solid", borderwidth=1)
    style.configure("TLabelframe.Label", background=PANEL, foreground=ACCENT, font=(SEMI, 10))
    style.configure("TButton", foreground="#123a5a", padding=(px(12), px(4)), font=(UI, 9), anchor="center")
    style.map("TButton", foreground=[("disabled", "#9aabba")])
    style.configure("Play.TButton", foreground="#0f3d05", padding=(px(18), px(7)), font=(SEMI, 11))
    style.map("Play.TButton", foreground=[("disabled", "#8fa08a")])
    style.configure("Stop.TButton", foreground="#4a1500", padding=(px(18), px(7)), font=(SEMI, 11))
    style.configure("Big.TButton", padding=(px(18), px(7)), font=(SEMI, 11))
    style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(px(2), px(4), px(2), 0))
    style.configure("TNotebook.Tab", foreground="#2a5578", padding=(px(16), px(5)), font=(SEMI, 9), background=BG)
    style.map("TNotebook.Tab", foreground=[("selected", "#ffffff")], expand=[("selected", (0, px(2), 0, 0))])
    style.configure("TCheckbutton", background=PANEL, foreground=TEXT, padding=(0, px(2)))
    style.map("TCheckbutton", background=[("active", PANEL)], foreground=[("active", ACCENT)])
    style.configure("TRadiobutton", background=PANEL, foreground=TEXT, padding=(0, px(2)))
    style.map("TRadiobutton", background=[("active", PANEL)], foreground=[("active", ACCENT)])
    field = dict(fieldbackground=FIELD, foreground=TEXT, bordercolor="#a9c9e2", lightcolor=FIELD, darkcolor=FIELD,
                 insertcolor=ACCENT, padding=(px(5), px(3)))
    style.configure("TEntry", **field)
    style.map("TEntry", bordercolor=[("focus", "#3c9be0")], lightcolor=[("focus", "#d6ecfb")])
    style.configure("TCombobox", background="#e4f3fc", arrowcolor=ACCENT, selectbackground=FIELD,
                    selectforeground=TEXT, **field)
    style.map("TCombobox", fieldbackground=[("readonly", FIELD), ("disabled", "#f1f5f8")],
              foreground=[("disabled", "#9aabba")], background=[("active", "#cdeafc"), ("pressed", "#a6dcf8")],
              bordercolor=[("focus", "#3c9be0")], selectbackground=[("readonly", FIELD)],
              selectforeground=[("readonly", TEXT)])
    style.configure("TSpinbox", background="#e4f3fc", arrowcolor=ACCENT, **field)
    style.map("TSpinbox", bordercolor=[("focus", "#3c9be0")], background=[("active", "#cdeafc")])
    style.configure("Horizontal.TScale", background=PANEL)
    style.configure("Horizontal.TProgressbar", thickness=px(12))
    style.configure("TSeparator", background=EDGE)
    style.configure("WizHeader.TLabel", background=BG, foreground="#0f4a7a", font=(LOGO, 18))
    style.configure("WizStep.TLabel", background=BG, foreground=ACCENT, font=(SEMI, 9))
    style.configure("Dim.TLabel", foreground=DIM)

    root.option_add("*TCombobox*Listbox.background", "#ffffff")
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", "#3aa0e8")
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*TCombobox*Listbox.font", (UI, 9))
    root.option_add("*Toplevel.background", BG)
    try:
        root.configure(bg=BG)
    except tk.TclError:
        pass
    return style


def titlebar(window: tk.Misc) -> None:
    """Windows 11: tint the native title bar sky blue with white text. Harmless elsewhere."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        for attr, rgb in ((35, (0x2e, 0x9f, 0xe6)), (36, (0xff, 0xff, 0xff))):   # caption, caption text
            value = ctypes.c_int(rgb[0] | (rgb[1] << 8) | (rgb[2] << 16))   # COLORREF 0x00BBGGRR
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:
        pass


dark_titlebar = titlebar   # older name


def ticker(parent: tk.Misc, text: str, wraplength: int = 780) -> tk.Label:
    """Soft info bar for the privacy heads-up."""
    return tk.Label(parent, text=text, anchor="w", justify="left", bg=TICKER_BG, fg=TICKER_FG,
                    padx=10, pady=5, wraplength=wraplength, font=(UI, 9),
                    highlightthickness=1, highlightbackground="#ecd58e")


def style_playlist(text: tk.Text) -> None:
    """Clean, light transcript."""
    text.configure(bg="#fbfdff", fg=TEXT, insertbackground=ACCENT, selectbackground="#3aa0e8",
                   selectforeground="#ffffff", font=(MONO, 9), relief="flat", borderwidth=0,
                   highlightthickness=1, highlightbackground="#cfe3f2", highlightcolor="#3c9be0", padx=8, pady=6,
                   spacing1=1)
    text.tag_configure("played", foreground="#11621f", background="#e2f7d9", font=(MONO, 9, "bold"))
    text.tag_configure("skip", foreground=WARN)
    text.tag_configure("quiet", foreground="#8aa0b4")
    text.tag_configure("info", foreground=INFO)
    text.tag_configure("error", foreground=BAD)


# ------------------------------------------------------------- header + glass pod
class PlayerHeader(tk.Canvas):
    """Sky banner with grassy hills and rising bubbles, plus a glass status pod with level
    meters and a little equalizer. The meters and equalizer only move with real audio levels
    (and while the phrase plays)."""

    HEIGHT = 88
    LOGO_W = 236
    BARS = 16
    BAR_SEGS = 10
    METER_SEGS = 40
    BUBBLES = 10
    SKY = [(0.0, "#2e9fe6"), (0.55, "#7fcdf7"), (1.0, "#d9f3ff")]

    def __init__(self, parent: tk.Misc, version: str) -> None:
        super().__init__(parent, height=self.HEIGHT, highlightthickness=0, bd=0, bg=BG)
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
        self._peaks = [0.0] * self.BARS
        self._meter = {"mic": 0.0, "discord": 0.0}
        self._items: dict = {}
        self._bubbles: list[dict] = []
        self._width = 0
        self._tick_count = 0
        self._rng = random.Random(7)
        self.bind("<Configure>", self._on_resize)
        self._job = self.after(60, self._animate)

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

    # ---- drawing helpers
    def _round_rect(self, x0, y0, x1, y1, r, **kw):
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
               x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return self.create_polygon(pts, smooth=True, **kw)

    def _gradient_round(self, x0, y0, x1, y1, r, stops) -> None:
        h = y1 - y0
        for i in range(int(h)):
            y = y0 + i + 0.5
            dy = max(0.0, max(y0 + r - y, y - (y1 - r)))
            dx = r - math.sqrt(max(0.0, r * r - dy * dy)) if dy > 0 else 0.0
            self.create_line(x0 + dx, y, x1 - dx, y, fill=_hex(*_ramp(stops, i / max(1, h - 1))))

    @staticmethod
    def _ramp_color(frac: float) -> str:
        if frac > 0.92:
            return "#ff8a3d"
        return _hex(*_ramp([(0, "#5fd35a"), (0.6, "#2fc0d8"), (1, "#1a8fe0")], frac))

    def _spawn(self, b: dict, anywhere: bool) -> None:
        w = max(self._width, 400)
        b["r"] = self._rng.uniform(3, 11)
        b["x"] = self._rng.uniform(0, w)
        b["y"] = self._rng.uniform(0, self.HEIGHT) if anywhere else self.HEIGHT + b["r"] + self._rng.uniform(0, 30)
        b["v"] = self._rng.uniform(0.25, 0.7)
        b["phase"] = self._rng.uniform(0, math.tau)

    def _draw_bubble(self, b: dict) -> None:
        x, y, r = b["x"], b["y"], b["r"]
        self.coords(b["ring"], x - r, y - r, x + r, y + r)
        self.coords(b["shine"], x - r * 0.7, y - r * 0.7, x + r * 0.15, y + r * 0.15)

    # ---- static scene
    def _on_resize(self, event) -> None:
        if event.width != self._width:
            self._width = event.width
            self._draw_static()

    def _draw_static(self) -> None:
        self.delete("all")
        w, h = max(self._width, 400), self.HEIGHT
        for y in range(h):
            self.create_line(0, y, w, y, fill=_hex(*_ramp(self.SKY, y / (h - 1))))
        # sun glow, top left
        for i, rr in enumerate((70, 52, 36, 22)):
            col = _hex(*_mix(_rgb("#7fcdf7"), (255, 255, 255), 0.18 + i * 0.16))
            self.create_oval(205 - rr, -38 - rr, 205 + rr, -38 + rr, fill=col, outline="")
        # rolling hills
        back = [0, h]
        front = [0, h]
        for i in range(0, 41):
            x = w * i / 40
            back += [x, h - 11 - 5 * math.sin(i / 40 * math.pi * 2.2 + 0.8)]
            front += [x, h - 5 - 3.5 * math.sin(i / 40 * math.pi * 3.1 + 2.1)]
        back += [w, h]
        front += [w, h]
        self.create_polygon(back, fill="#9fe27a", outline="", smooth=True)
        self.create_polygon(front, fill="#5cc53c", outline="", smooth=True)
        self.create_line(0, h - 1, w, h - 1, fill="#3f9e26")
        # bubbles (behind the logo and pod)
        self._bubbles = []
        for _ in range(self.BUBBLES):
            b: dict = {}
            self._spawn(b, anywhere=True)
            b["ring"] = self.create_oval(0, 0, 1, 1, outline="#f4fcff", width=1)
            b["shine"] = self.create_arc(0, 0, 1, 1, start=100, extent=80, style="arc", outline="#ffffff", width=2)
            self._draw_bubble(b)
            self._bubbles.append(b)
        # logo
        shadow = "#1f78bb"
        self.create_text(19, 17, anchor="w", text="I  S U P P O S E", fill=shadow, font=(SEMI, 8))
        self.create_text(18, 16, anchor="w", text="I  S U P P O S E", fill="#ffffff", font=(SEMI, 8))
        self.create_text(17, 42, anchor="w", text="Chapinator", fill=shadow, font=(LOGO, 25))
        self.create_text(16, 41, anchor="w", text="Chapinator", fill="#ffffff", font=(LOGO, 25))
        self.create_text(19, 66, anchor="w", text=f"version {self.version}", fill=shadow, font=(UI, 8))
        self.create_text(18, 65, anchor="w", text=f"version {self.version}", fill="#ffffff", font=(UI, 8))
        # glass pod
        x0, y0, x1, y1 = self.LOGO_W, 9, w - 12, h - 10
        self._round_rect(x0 - 1, y0 + 2, x1 + 1, y1 + 3, 14, fill="#3f8fc4", outline="")  # soft drop shadow
        self._gradient_round(x0, y0, x1, y1, 13, [(0, "#ffffff"), (0.46, "#f2faff"), (0.5, "#ddf0fc"),
                                                   (1, "#eef8ff")])
        self._round_rect(x0, y0, x1, y1, 13, fill="", outline="#8fc8ec")
        self.create_line(x0 + 14, y0 + 1.5, x1 - 14, y0 + 1.5, fill="#ffffff")
        vw = self.BARS * 7 + 6
        vx0 = x1 - vw - 12
        self._vis_box = (vx0, y0 + 10, x1 - 12, y1 - 10)
        self.create_line(vx0 - 10, y0 + 10, vx0 - 10, y1 - 10, fill="#cfe6f5")
        self._text_box = (x0 + 16, vx0 - 18)
        self._items = {
            "glyph": self.create_text(x0 + 16, y0 + 17, anchor="w", text="\u25cf",
                                      fill=STATE_COLORS["gray"], font=(UI, 11)),
            "status": self.create_text(x0 + 34, y0 + 17, anchor="w", text="", fill="#0f3a5c",
                                       font=self._status_font),
            "tags": self.create_text(x0 + 16, y0 + 36, anchor="w", text="", fill="#4f7597", font=self._small),
        }
        # level meters: pill tracks filled with a green-to-aqua glow
        avail = (vx0 - 18) - (x0 + 16)
        half = (avail - 18) // 2
        self._meter_items = {}
        for i, (key, label) in enumerate((("mic", "Mic"), ("discord", "Discord"))):
            mx = x0 + 16 + i * (half + 18)
            self.create_text(mx, y1 - 13, anchor="w", text=label, fill="#4f7597", font=self._small)
            tx0, tx1 = mx + 46, mx + half
            self._round_rect(tx0, y1 - 18, tx1, y1 - 8, 5, fill="#d3e9f7", outline="#b6d6ec")
            seg_w = (tx1 - tx0 - 4) / self.METER_SEGS
            segs = []
            for sgi in range(self.METER_SEGS):
                sx = tx0 + 2 + sgi * seg_w
                segs.append(self.create_rectangle(sx, y1 - 16, sx + seg_w + 0.6, y1 - 10, outline="",
                                                  fill="#d3e9f7"))
            self._meter_items[key] = segs
        # equalizer
        bx0, by0, bx1, by1 = self._vis_box
        seg_h = (by1 - by0) / self.BAR_SEGS
        self._bar_items, self._peak_items = [], []
        for b in range(self.BARS):
            x = bx0 + 3 + b * 7
            col = []
            for sgi in range(self.BAR_SEGS):
                y = by1 - (sgi + 1) * seg_h
                col.append(self.create_rectangle(x, y + 1, x + 5, y + seg_h, outline="", fill="#e1f1fb"))
            self._bar_items.append(col)
            self._peak_items.append(self.create_rectangle(x, by1 - 2, x + 5, by1 - 1, outline="", fill="#b9dcf2"))
        self._lit = [[-1, -1] for _ in range(self.BARS)]
        self._meter_lit = {"mic": -1, "discord": -1}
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
        glyph = {"blue": "\u25ba", "red": "\u25a0", "gray": "\u25cb"}.get(self._state, "\u25cf")
        self.itemconfigure(self._items["glyph"], text=glyph, fill=STATE_COLORS.get(self._state, ACCENT))
        self.itemconfigure(self._items["tags"], text=self._tags)

    def _animate(self) -> None:
        self._job = None
        try:
            self._tick_count += 1
            if self._tick_count % 3 == 0:
                self._scroll += 1
            if self._items:
                self._render_text()
                self._animate_bubbles()
                self._animate_meters()
        except tk.TclError:
            return
        self._job = self.after(60, self._animate)

    def _animate_bubbles(self) -> None:
        t = self._tick_count * 0.06
        for b in self._bubbles:
            b["y"] -= b["v"]
            b["x"] += 0.25 * math.sin(t + b["phase"])
            if b["y"] + b["r"] < 0:
                self._spawn(b, anywhere=False)
            self._draw_bubble(b)

    def _animate_meters(self) -> None:
        for key in ("mic", "discord"):
            target = self._levels.get(key, 0.0)
            cur = self._meter[key]
            cur = target if target > cur else cur * 0.82 + target * 0.18
            self._meter[key] = cur
            lit = int(round(cur * self.METER_SEGS))
            if lit != self._meter_lit[key]:
                self._meter_lit[key] = lit
                for sgi, item in enumerate(self._meter_items[key]):
                    frac = (sgi + 1) / self.METER_SEGS
                    self.itemconfigure(item, fill=self._ramp_color(frac) if sgi < lit else "#d3e9f7")
        energy = max(self._levels.values()) if self._levels else 0.0
        if self._playing:
            energy = max(energy, 0.55 + 0.35 * random.random())
        bx0, by0, bx1, by1 = self._vis_box
        seg_h = (by1 - by0) / self.BAR_SEGS
        for b in range(self.BARS):
            shape = 0.55 + 0.45 * math.sin((b + 1) / (self.BARS + 1) * math.pi) ** 0.6
            target = energy * shape * (0.45 + 0.75 * random.random()) if energy > 0.03 else 0.0
            cur = self._bars[b]
            cur = target if target > cur else max(0.0, cur - 0.07)
            self._bars[b] = cur
            peak = self._peaks[b]
            peak = cur if cur >= peak else max(0.0, peak - 0.025)
            self._peaks[b] = peak
            lit = min(self.BAR_SEGS, int(round(cur * self.BAR_SEGS)))
            plit = min(self.BAR_SEGS - 1, int(peak * self.BAR_SEGS))
            if [lit, plit] != self._lit[b]:
                self._lit[b] = [lit, plit]
                for sgi, item in enumerate(self._bar_items[b]):
                    frac = (sgi + 1) / self.BAR_SEGS
                    self.itemconfigure(item, fill=self._ramp_color(min(frac, 0.9)) if sgi < lit else "#e1f1fb")
                py = by1 - (plit + 1) * seg_h + 1
                x = self.coords(self._peak_items[b])[0]
                self.coords(self._peak_items[b], x, py, x + 5, py + 2)
                self.itemconfigure(self._peak_items[b], fill=ACCENT if peak > 0.04 else "#b9dcf2")
