"""Colors, fonts and the look of tables. The same colors as the web version, as (light, dark)."""

import sys
from tkinter import ttk
from tkinter import font as tkfont

import customtkinter as ctk

PAGE = ("#eef2f9", "#0b1322")
BAR = ("#ffffff", "#101a2e")  # menu and top bar
CARD = ("#ffffff", "#15213a")
CARD_ALT = ("#e9eff9", "#1e2c4a")
INPUT = ("#ffffff", "#0d1628")
BORDER = ("#dbe3f0", "#25344f")
BORDER_HI = ("#c3cfe1", "#344768")
CONTROL = ("#7c8dab", "#5f77a3")
ACCENT = ("#2457db", "#2f62ea")
ACCENT_PRESS = ("#1b46b8", "#2450cc")
ACCENT_DIM = ("#dce6ff", "#24407f")  # behind the chosen menu item
ON_DIM = ("#173a96", "#ffffff")
PICKED = ("#e8efff", "#1c2f58")
LINK = ("#1f4fc9", "#93b6ff")
TEXT = ("#111b30", "#f2f6fd")
TEXT_2 = ("#38465f", "#c9d4e6")
TEXT_3 = ("#55647f", "#a0b0ca")
OFF = ("#ccd6e6", "#35456a")  # a switch that is off

TONES = {  # tone: (line, text, behind)
    "good": (("#0b8f66", "#10b981"), ("#06694a", "#6ee7b7"), ("#e2f6ee", "#123640")),
    "warn": (("#dba648", "#a26a0c"), ("#824600", "#fcd34d"), ("#fff6e3", "#2a2a33")),
    "bad": (("#cf2f36", "#ef4444"), ("#ab1f27", "#fdaaaa"), ("#fdecec", "#33233b")),
    "info": (("#7c8dab", "#5f77a3"), ("#38465f", "#c9d4e6"), ("#e9eff9", "#1e2c4a")),
}
HUES = {"Export": ("#2457db", "#7aa7ff"), "Data": ("#7038d6", "#bfa0ff"), "Automation": ("#a94e00", "#ffb066"), "Org": ("#0b6f86", "#6fd3e6")}
RED, GREEN = "#c81e1e", "#04724d"
ORG = {  # kind: (label, color, color of the top bar)
    "production": ("PRODUCTION", RED, ("#fdecec", "#2d1c2f")), "unknown": ("ORG TYPE UNKNOWN", RED, ("#fdecec", "#2d1c2f")),
    "sandbox": ("SANDBOX", GREEN, BAR), "developer": ("DEVELOPER ORG", GREEN, BAR),
}


def needs_care(login):
    """Production and "we could not check" both need extra care."""
    return login.org["kind"] not in ("sandbox", "developer")


SANS = {"win32": "Segoe UI", "darwin": "SF Pro Text"}.get(sys.platform)
MONO = {"win32": "Consolas", "darwin": "Menlo"}.get(sys.platform, "DejaVu Sans Mono")
_fonts = {}
_table = []


def font(size=14, bold=False, mono=False):
    key = (size, bold, mono)
    if key not in _fonts:
        _fonts[key] = ctk.CTkFont(family=MONO if mono else SANS, size=size, weight="bold" if bold else "normal")
    return _fonts[key]


def now(color):
    """The one value for the theme that is on."""
    return color[1 if ctk.get_appearance_mode() == "Dark" else 0] if isinstance(color, (tuple, list)) else color


def scale(widget):
    """1.25 when Windows shows everything at 125%"""
    return ctk.ScalingTracker.get_widget_scaling(widget)


def table_font(widget, bold=False, mono=False):
    """Tables are plain Tk, so they need the size in real pixels."""
    base = font(13, bold, mono)
    return tkfont.Font(root=widget, family=base.cget("family"), size=-round(13 * scale(widget)), weight="bold" if bold else "normal")


def style_tables(root):
    """Called at the start and after each change of the theme."""
    style = ttk.Style(root)
    style.theme_use("clam")
    s = scale(root)
    normal, bold = table_font(root), table_font(root, bold=True)
    _table[:] = [normal, bold]  # Tk forgets fonts that nobody holds
    style.configure("App.Treeview", background=now(INPUT), fieldbackground=now(INPUT), foreground=now(TEXT_2), font=normal, rowheight=round(32 * s), borderwidth=0, relief="flat", indent=round(20 * s))
    style.layout("App.Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    style.map("App.Treeview", background=[("selected", now(PICKED))], foreground=[("selected", now(TEXT)), ("disabled", now(TEXT_3))])
    style.configure("App.Treeview.Heading", background=now(CARD_ALT), foreground=now(TEXT), font=bold, relief="flat", borderwidth=0, padding=(round(8 * s), round(7 * s)))
    style.map("App.Treeview.Heading", background=[("active", now(BORDER_HI))])


def text_width(text):
    """How wide a text is in a table."""
    return _table[0].measure(text)
