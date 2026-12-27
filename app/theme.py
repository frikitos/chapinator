"""'Chapamp' skin: a 2000s media-player look (dark glossy chrome, green LCD, VU meters).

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
BG = "#12151c"          # window chrome
PANEL = "#1b1f29"       # group boxes, wizard body
EDGE = "#2f3645"        # panel borders
FIELD = "#080a0f"       # entry / combobox fields
TEXT = "#dfe6f2"
DIM = "#8d97aa"
ACCENT = "#43b8ff"      # aqua blue
LIME = "#8cff4f"
GOOD = "#6dff8a"
BAD = "#ff6b6b"
WARN = "#ffc94a"
INFO = "#5cc8ff"
TICKER_BG = "#2a2109"
TICKER_FG = "#ffd257"
LCD_BG = "#030b05"
LCD_ON = "#59ff6e"
LCD_DIM = "#1f5a2a"
LCD_OFF = "#0b2410"
STATE_COLORS = {"green": "#59ff6e", "orange": "#ffb02e", "red": "#ff5252", "blue": "#4fc3ff",
                "gray": "#7d8796", "yellow": "#ffe04a"}

if sys.platform == "win32":
    UI, LOGO, MONO = "Tahoma", "Trebuchet MS", "Lucida Console"
else:
    UI, LOGO, MONO = "DejaVu Sans", "DejaVu Sans", "DejaVu Sans Mono"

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
    if "chapamp" in style.theme_names():
        style.theme_use("chapamp")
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

    style.theme_create("chapamp", parent="clam")
    style.theme_use("chapamp")

    # ---- generated images
    btn = {
        "normal": _raster(px(28), px(24), px(5), _gloss("#5a6478", "#3a4252", "#262b36", "#343c4c"), "#0a0c11", PANEL),
        "active": _raster(px(28), px(24), px(5), _gloss("#6fb6ff", "#3f7fc8", "#1f4f8f", "#3a86d8"), "#08162b", PANEL),
        "pressed": _raster(px(28), px(24), px(5), _gloss("#1a3d6e", "#25528f", "#2b62a8", "#4b8fe0"), "#06101f", PANEL),
        "disabled": _raster(px(28), px(24), px(5), [(0, "#262a33"), (1, "#20242c")], "#14171d", PANEL),
    }
    play = {
        "normal": _raster(px(32), px(30), px(7), _gloss("#d6ff9c", "#86e04c", "#4aa81f", "#7fe34a"), "#173d06", PANEL),
        "active": _raster(px(32), px(30), px(7), _gloss("#ecffc8", "#a2f466", "#5cc02a", "#9af766"), "#1d4a08", PANEL),
        "pressed": _raster(px(32), px(30), px(7), _gloss("#3f8f17", "#56ad27", "#69c636", "#a2f56e"), "#123004", PANEL),
        "disabled": _raster(px(32), px(30), px(7), [(0, "#33402d"), (1, "#283224")], "#161c13", PANEL),
    }
    stop = {
        "normal": _raster(px(32), px(30), px(7), _gloss("#ffc59c", "#ff8a4c", "#d4521c", "#ff8a4a"), "#4a1704", PANEL),
        "active": _raster(px(32), px(30), px(7), _gloss("#ffdcc2", "#ffa46c", "#e6662c", "#ffa466"), "#561c06", PANEL),
        "pressed": _raster(px(32), px(30), px(7), _gloss("#a83c10", "#c4501c", "#dc6630", "#ffa46c"), "#3a1203", PANEL),
        "disabled": play["disabled"],
    }
    tab = {
        "normal": _raster(px(30), px(26), px(6), _gloss("#4a5366", "#2f3644", "#1d2129", "#262b35"), "#07090c", BG, square_bottom=True),
        "active": _raster(px(30), px(26), px(6), _gloss("#5c6880", "#3a4458", "#252b37", "#303848"), "#07090c", BG, square_bottom=True),
        "selected": _raster(px(30), px(26), px(6), _gloss("#8fd6ff", "#3f9ff0", "#1a6cc9", "#3d9cf0"), "#061a33", BG, square_bottom=True),
    }
    trough = _raster(px(16), px(8), px(4), [(0, "#020305"), (0.4, "#0b0e14"), (1, "#1a1f2a")], "#000000", PANEL)
    orb = _raster(px(17), px(17), 0, [(0, "#c9ecff"), (0.5, "#3c9ff0"), (1, "#1559b0")], "#041327", PANEL,
                  circle=True, highlight=0.75)
    orb_hot = _raster(px(17), px(17), 0, [(0, "#e8f7ff"), (0.5, "#64b8ff"), (1, "#2472d0")], "#041327", PANEL,
                      circle=True, highlight=0.85)
    bar = _raster(px(16), px(12), px(3), _gloss("#e2ffb8", "#8ef052", "#4fb024", "#7fe04a"), "#163a06", FIELD)
    bar_trough = _raster(px(16), px(12), px(3), [(0, "#020305"), (1, "#141821")], "#000000", PANEL)
    vthumb = _raster(px(10), px(30), px(5), _gloss("#6d788e", "#454e60", "#2c323e", "#3d4555"), "#06080b", FIELD,
                     vertical=False)
    vthumb_hot = _raster(px(10), px(30), px(5), _gloss("#8fd0ff", "#4590dc", "#22609f", "#3d8ad6"), "#06080b", FIELD,
                         vertical=False)
    vtrough = _raster(px(10), px(30), px(5), [(0, "#030407"), (1, "#0d1016")], None, FIELD, vertical=False)
    led_off = _raster(px(14), px(14), px(3), [(0, "#050608"), (1, "#20252f")], "#3a4252", PANEL)
    led_on = _raster(px(14), px(14), px(3), _gloss("#e4ffcc", "#8cff4f", "#3fbf1a", "#7cff44"), "#1d5a08", PANEL)
    led_hot = _raster(px(14), px(14), px(3), [(0, "#0a0d12"), (1, "#2a3240")], ACCENT, PANEL)
    radio_off = _raster(px(14), px(14), 0, [(0, "#040507"), (1, "#222834")], "#3a4252", PANEL, circle=True)
    radio_on = _raster(px(14), px(14), 0, [(0, "#d6f1ff"), (0.5, "#43b8ff"), (1, "#1563c4")], "#06213f", PANEL,
                       circle=True, highlight=0.6)
    radio_hot = _raster(px(14), px(14), 0, [(0, "#0a0d12"), (1, "#2a3240")], ACCENT, PANEL, circle=True)

    b = px(6)
    style.element_create("Button.button", "image", btn["normal"], ("disabled", btn["disabled"]),
                         ("pressed", btn["pressed"]), ("active", btn["active"]), border=b, sticky="nsew")
    style.element_create("Play.button", "image", play["normal"], ("disabled", play["disabled"]),
                         ("pressed", play["pressed"]), ("active", play["active"]), border=px(8), sticky="nsew")
    style.element_create("Stop.button", "image", stop["normal"], ("disabled", stop["disabled"]),
                         ("pressed", stop["pressed"]), ("active", stop["active"]), border=px(8), sticky="nsew")
    style.element_create("Notebook.tab", "image", tab["normal"], ("selected", tab["selected"]),
                         ("active", tab["active"]), border=(px(7), px(7), px(7), px(4)), sticky="nsew")
    style.element_create("Horizontal.Scale.trough", "image", trough, border=px(4), sticky="ew")
    style.element_create("Horizontal.Scale.slider", "image", orb, ("pressed", orb_hot), ("active", orb_hot),
                         sticky="")
    style.element_create("Horizontal.Progressbar.trough", "image", bar_trough, border=px(4), sticky="nsew")
    style.element_create("Horizontal.Progressbar.pbar", "image", bar, border=px(4), sticky="nsew")
    style.element_create("Vertical.Scrollbar.trough", "image", vtrough, border=px(4), sticky="ns")
    style.element_create("Vertical.Scrollbar.thumb", "image", vthumb, ("pressed", vthumb_hot),
                         ("active", vthumb_hot), border=px(4), sticky="nsew")
    style.element_create("Checkbutton.indicator", "image", led_off, ("selected", led_on),
                         ("active", led_hot), width=px(14), sticky="w", padding=(0, 0, px(6), 0))
    style.element_create("Radiobutton.indicator", "image", radio_off, ("selected", radio_on),
                         ("active", radio_hot), width=px(14), sticky="w", padding=(0, 0, px(6), 0))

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

    # ---- colours and fonts
    style.configure(".", background=PANEL, foreground=TEXT, font=(UI, 9), bordercolor=EDGE, lightcolor=EDGE,
                    darkcolor=EDGE, troughcolor=FIELD, fieldbackground=FIELD, selectbackground="#1f5fae",
                    selectforeground="#ffffff", insertcolor=TEXT, focuscolor=ACCENT, arrowcolor=ACCENT)
    style.map(".", foreground=[("disabled", "#5a6272")])
    style.configure("Window.TFrame", background=BG)
    style.configure("TLabelframe", background=PANEL, bordercolor=EDGE, lightcolor=PANEL, darkcolor=PANEL,
                    relief="solid", borderwidth=1)
    style.configure("TLabelframe.Label", background=PANEL, foreground=ACCENT, font=(UI, 9, "bold"))
    style.configure("TButton", foreground=TEXT, padding=(px(10), px(4)), font=(UI, 9, "bold"), anchor="center")
    style.map("TButton", foreground=[("disabled", "#5a6272"), ("active", "#ffffff")])
    style.configure("Play.TButton", foreground="#0d2600", padding=(px(16), px(7)), font=(UI, 11, "bold"))
    style.map("Play.TButton", foreground=[("disabled", "#5f6b58")])
    style.configure("Stop.TButton", foreground="#2b0b00", padding=(px(16), px(7)), font=(UI, 11, "bold"))
    style.configure("Big.TButton", padding=(px(16), px(7)), font=(UI, 11, "bold"))
    style.configure("TNotebook", background=BG, borderwidth=0, tabmargins=(px(2), px(4), px(2), 0))
    style.configure("TNotebook.Tab", foreground="#b9c3d6", padding=(px(14), px(5)), font=(UI, 9, "bold"),
                    background=BG)
    style.map("TNotebook.Tab", foreground=[("selected", "#ffffff"), ("active", "#ffffff")],
              expand=[("selected", (0, px(2), 0, 0))])
    style.configure("TCheckbutton", background=PANEL, foreground=TEXT, padding=(0, px(2)))
    style.map("TCheckbutton", background=[("active", PANEL)], foreground=[("active", "#ffffff")])
    style.configure("TRadiobutton", background=PANEL, foreground=TEXT, padding=(0, px(2)))
    style.map("TRadiobutton", background=[("active", PANEL)], foreground=[("active", "#ffffff")])
    field = dict(fieldbackground=FIELD, foreground=TEXT, bordercolor="#3a4354", lightcolor=FIELD, darkcolor=FIELD,
                 insertcolor=LIME, padding=(px(4), px(3)))
    style.configure("TEntry", **field)
    style.map("TEntry", bordercolor=[("focus", ACCENT)], lightcolor=[("focus", FIELD)])
    style.configure("TCombobox", background="#2b313e", arrowcolor=ACCENT, selectbackground=FIELD,
                    selectforeground=TEXT, **field)
    style.map("TCombobox", fieldbackground=[("readonly", FIELD), ("disabled", "#14171d")],
              foreground=[("disabled", "#5a6272")], background=[("active", "#3a4a66"), ("pressed", "#1f5fae")],
              bordercolor=[("focus", ACCENT)], selectbackground=[("readonly", FIELD)],
              selectforeground=[("readonly", LIME)])
    style.configure("TSpinbox", background="#2b313e", arrowcolor=ACCENT, **field)
    style.map("TSpinbox", bordercolor=[("focus", ACCENT)], background=[("active", "#3a4a66")])
    style.configure("Horizontal.TScale", background=PANEL)
    style.configure("Horizontal.TProgressbar", thickness=px(12))
    style.configure("TSeparator", background=EDGE)
    style.configure("WizHeader.TLabel", background=BG, foreground="#ffffff", font=(LOGO, 15, "bold italic"))
    style.configure("WizStep.TLabel", background=BG, foreground=ACCENT, font=(UI, 9, "bold"))
    style.configure("Dim.TLabel", foreground=DIM)

    root.option_add("*TCombobox*Listbox.background", FIELD)
    root.option_add("*TCombobox*Listbox.foreground", LCD_ON)
    root.option_add("*TCombobox*Listbox.selectBackground", "#1f5fae")
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*TCombobox*Listbox.font", (MONO, 9))
    root.option_add("*Menu.background", PANEL)
    root.option_add("*Menu.foreground", TEXT)
    root.option_add("*Menu.activeBackground", "#1f5fae")
    root.option_add("*Menu.activeForeground", "#ffffff")
    root.option_add("*Toplevel.background", BG)
    try:
        root.configure(bg=BG)
    except tk.TclError:
        pass
    return style


def dark_titlebar(window: tk.Misc) -> None:
    """Windows 10/11: make the native title bar dark to match the skin. Harmless elsewhere."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        value = ctypes.c_int(1)
        for attr in (20, 19):   # DWMWA_USE_IMMERSIVE_DARK_MODE (new id, then pre-20H1 id)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value)) == 0:
                break
    except Exception:
        pass


def ticker(parent: tk.Misc, text: str, wraplength: int = 780) -> tk.Label:
    """The amber heads-up strip."""
    return tk.Label(parent, text="\u25ba  " + text, anchor="w", justify="left", bg=TICKER_BG, fg=TICKER_FG,
                    padx=8, pady=4, wraplength=wraplength, font=(UI, 8, "bold"),
                    highlightthickness=1, highlightbackground="#5a4512")


def style_playlist(text: tk.Text) -> None:
    """Make the transcript look like a playlist window."""
    text.configure(bg="#020403", fg=LCD_ON, insertbackground=LCD_ON, selectbackground="#1f4f9a",
                   selectforeground="#ffffff", font=(MONO, 9), relief="flat", borderwidth=0,
                   highlightthickness=1, highlightbackground="#2a3140", highlightcolor=ACCENT, padx=6, pady=4)
    text.tag_configure("played", foreground="#ffffff", background="#123c78", font=(MONO, 9, "bold"))
    text.tag_configure("skip", foreground=WARN)
    text.tag_configure("quiet", foreground="#3f8a50")
    text.tag_configure("info", foreground=INFO)
    text.tag_configure("error", foreground=BAD)


# ------------------------------------------------------------- header + LCD
class PlayerHeader(tk.Canvas):
    """Chrome title strip with the logo, a scrolling LCD status, VU meters and a visualizer.

    The visualizer only moves with the real mic / Discord levels (and while the phrase plays).
    """

    HEIGHT = 86
    LOGO_W = 228
    BARS = 18
    BAR_SEGS = 12
    METER_SEGS = 28

    def __init__(self, parent: tk.Misc, version: str) -> None:
        super().__init__(parent, height=self.HEIGHT, highlightthickness=0, bd=0, bg=BG)
        self.version = version
        self._lcd_font = tkfont.Font(family=MONO, size=10, weight="bold")
        self._small = tkfont.Font(family=MONO, size=8)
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
        self._width = 0
        self._job = None
        self._tick_count = 0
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

    # ---- drawing
    def _on_resize(self, event) -> None:
        if event.width != self._width:
            self._width = event.width
            self._draw_static()

    def _draw_static(self) -> None:
        self.delete("all")
        w, h = max(self._width, 400), self.HEIGHT
        top, bottom = _rgb("#4a5368"), _rgb("#151922")
        for y in range(h):
            t = y / (h - 1)
            c = _mix(top, bottom, t) if t < 0.5 else _mix(_rgb("#1d212b"), _rgb("#0e1015"), (t - 0.5) * 2)
            self.create_line(0, y, w, y, fill=_hex(*c))
        self.create_line(0, 0, w, 0, fill="#7c88a0")
        self.create_line(0, h - 1, w, h - 1, fill="#05060a")
        # logo
        self.create_text(16, 18, anchor="w", text="I  S U P P O S E", fill=ACCENT, font=(UI, 8, "bold"))
        self.create_text(15, 43, anchor="w", text="Chapinator", fill="#05070b", font=(LOGO, 22, "bold italic"))
        self.create_text(13, 41, anchor="w", text="Chapinator", fill="#eef3fb", font=(LOGO, 22, "bold italic"))
        self.create_text(16, 68, anchor="w", text=f"v{self.version}  \u2022  deadpan edition", fill=DIM,
                         font=(UI, 8))
        # LCD bezel
        x0, y0, x1, y1 = self.LOGO_W, 8, w - 10, h - 9
        self._round_rect(x0 - 2, y0 - 2, x1 + 2, y1 + 2, 7, fill="#05070a", outline="#5b6578")
        self._round_rect(x0, y0, x1, y1, 6, fill=LCD_BG, outline="#000000")
        self.create_line(x0 + 6, y0 + 1, x1 - 6, y0 + 1, fill="#0a1a0d")
        # visualizer frame
        vw = self.BARS * 6 + 8
        vx0 = x1 - vw - 8
        self._vis_box = (vx0, y0 + 8, x1 - 8, y1 - 8)
        self._text_box = (x0 + 12, vx0 - 12)
        self._items = {}
        self._items["glyph"] = self.create_text(x0 + 12, y0 + 16, anchor="w", text="\u25a0",
                                                fill=STATE_COLORS["gray"], font=self._lcd_font)
        self._items["status"] = self.create_text(x0 + 30, y0 + 16, anchor="w", text="", fill=LCD_ON,
                                                 font=self._lcd_font)
        self._items["tags"] = self.create_text(x0 + 12, y0 + 34, anchor="w", text="", fill=LCD_DIM,
                                               font=self._small)
        # VU meters
        avail = (vx0 - 12) - (x0 + 12)
        half = (avail - 16) // 2
        self._meter_items = {}
        for i, (key, label) in enumerate((("mic", "MIC"), ("discord", "DSC"))):
            mx = x0 + 12 + i * (half + 16)
            self.create_text(mx, y1 - 13, anchor="w", text=label, fill=LCD_DIM, font=self._small)
            seg_x = mx + 30
            seg_w = max(2.0, (half - 30) / self.METER_SEGS)
            segs = []
            for s in range(self.METER_SEGS):
                sx = seg_x + s * seg_w
                segs.append(self.create_rectangle(sx, y1 - 18, sx + seg_w - 1.5, y1 - 8, outline="", fill=LCD_OFF))
            self._meter_items[key] = segs
        # spectrum bars
        bx0, by0, bx1, by1 = self._vis_box
        seg_h = (by1 - by0) / self.BAR_SEGS
        self._bar_items = []
        self._peak_items = []
        for b in range(self.BARS):
            x = bx0 + 4 + b * 6
            col = []
            for s in range(self.BAR_SEGS):
                y = by1 - (s + 1) * seg_h
                col.append(self.create_rectangle(x, y + 1, x + 4, y + seg_h, outline="", fill=LCD_OFF))
            self._bar_items.append(col)
            self._peak_items.append(self.create_rectangle(x, by1 - 2, x + 4, by1 - 1, outline="", fill=LCD_DIM))
        self._lit = [[-1, -1] for _ in range(self.BARS)]
        self._meter_lit = {"mic": -1, "discord": -1}
        self._render_text()

    def _round_rect(self, x0, y0, x1, y1, r, **kw):
        pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
               x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return self.create_polygon(pts, smooth=True, **kw)

    @staticmethod
    def _seg_color(frac: float) -> str:
        if frac > 0.85:
            return "#ff4a3a"
        if frac > 0.65:
            return "#ffd23a"
        return LCD_ON

    def _render_text(self) -> None:
        if not self._items:
            return
        x_text, x_end = self._text_box[0] + 18, self._text_box[1]
        cw = max(1, self._lcd_font.measure("0"))
        n = max(8, int((x_end - x_text) / cw))
        text = self._status
        if len(text) > n:
            loop = text + "   ***   "
            k = self._scroll % len(loop)
            text = (loop + loop)[k:k + n]
        self.itemconfigure(self._items["status"], text=text)
        self.coords(self._items["status"], x_text, self.coords(self._items["glyph"])[1])
        glyph = {"blue": "\u25ba", "green": "\u25cf", "orange": "\u25cf", "yellow": "\u25cf",
                 "red": "\u25a0", "gray": "\u2016"}.get(self._state, "\u25a0")
        self.itemconfigure(self._items["glyph"], text=glyph, fill=STATE_COLORS.get(self._state, LCD_ON))
        self.itemconfigure(self._items["tags"], text=self._tags)

    def _animate(self) -> None:
        self._job = None
        try:
            self._tick_count += 1
            if self._tick_count % 4 == 0:
                self._scroll += 1
            if self._items:
                self._render_text()
                self._animate_meters()
        except tk.TclError:
            return
        self._job = self.after(60, self._animate)

    def _animate_meters(self) -> None:
        for key in ("mic", "discord"):
            target = self._levels.get(key, 0.0)
            cur = self._meter[key]
            cur = target if target > cur else cur * 0.82 + target * 0.18
            self._meter[key] = cur
            lit = int(round(cur * self.METER_SEGS))
            if lit != self._meter_lit[key]:
                self._meter_lit[key] = lit
                for s, item in enumerate(self._meter_items[key]):
                    frac = (s + 1) / self.METER_SEGS
                    self.itemconfigure(item, fill=self._seg_color(frac) if s < lit else LCD_OFF)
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
                for s, item in enumerate(self._bar_items[b]):
                    frac = (s + 1) / self.BAR_SEGS
                    self.itemconfigure(item, fill=self._seg_color(frac) if s < lit else LCD_OFF)
                py = by1 - (plit + 1) * seg_h + 1
                x = self.coords(self._peak_items[b])[0]
                self.coords(self._peak_items[b], x, py, x + 4, py + 2)
                self.itemconfigure(self._peak_items[b], fill="#c8ffd0" if peak > 0.04 else LCD_DIM)
