"""The parts that all pages use: cards, buttons, tables, the object list and the progress panel."""

import os
import queue
import subprocess
import sys
import time
import tkinter as tk
from tkinter import ttk

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageTk

from ..core import job as jobs
from ..core.util import readable_seconds
from . import theme as T
from .icons import icon


# ── Texts and buttons ────────────────────────────────────────────────────────

class Text(ctk.CTkLabel):
    """
    A label that wraps its text to the space it gets. It never asks for more width itself: a text that asks for
    width, gets it and wraps again could go round in circles forever.
    """

    def __init__(self, parent, text="", size=14, bold=False, color=T.TEXT_2, wrap=True, **options):
        self.wrap, self._last = wrap, 0
        super().__init__(parent, text=text, font=T.font(size, bold), text_color=color, anchor="w", justify="left", height=0, width=10 if wrap else 0, **options)
        if wrap:
            self.grid_propagate(False)
            self._own_height()
            tk.Misc.bind(self, "<Configure>", self._fit, add="+")  # the outer frame, not the text inside it

    def _own_height(self):
        high = round(self._label.winfo_reqheight() / T.scale(self))
        if high != self.cget("height"):
            super().configure(height=high)

    def _fit(self, event):
        width = int(event.width / T.scale(self))
        if width != self._last and width > 20:
            self._last = width
            super().configure(wraplength=width - 2)
            self._own_height()

    def configure(self, **options):
        super().configure(**options)
        if getattr(self, "wrap", False) and "text" in options:
            self._own_height()


BUTTONS = {
    "primary": {"fg_color": T.ACCENT, "hover_color": T.ACCENT_PRESS, "text_color": "#ffffff", "border_width": 0},
    "normal": {"fg_color": T.CARD_ALT, "hover_color": T.BORDER_HI, "text_color": T.TEXT, "border_width": 1, "border_color": T.CONTROL},
    "danger": {"fg_color": ("#c81e1e", "#c81e1e"), "hover_color": ("#a11717", "#a11717"), "text_color": "#ffffff", "border_width": 0},
    "link": {"fg_color": "transparent", "hover_color": T.CARD_ALT, "text_color": T.LINK, "border_width": 0},
}


class Button(ctk.CTkButton):
    def __init__(self, parent, text, command=None, kind="normal", small=False, picture=None, **options):
        look = BUTTONS[kind]
        if picture:
            options["image"] = icon(picture, look["text_color"], 15 if small else 17)
        super().__init__(parent, text=text, command=command, font=T.font(13 if small else 14, True), height=32 if small else 40, corner_radius=8,
                         width=options.pop("width", 60), text_color_disabled=T.TEXT_3, **{**look, **options})

    def enable(self, on):
        self.configure(state="normal" if on else "disabled")


def entry(parent, variable=None, hint="", mono=False, **options):
    return ctk.CTkEntry(parent, textvariable=variable, placeholder_text=hint if variable is None else None, font=T.font(14, mono=mono), height=options.pop("height", 40), corner_radius=8,
                        border_width=1, border_color=T.CONTROL, fg_color=T.INPUT, text_color=T.TEXT, placeholder_text_color=T.TEXT_3, **options)


def empty(box):
    """Clear a field. Its grey example text comes back too."""
    box.delete(0, "end")
    if box.focus_get() is not box._entry:
        box._activate_placeholder()


class Search(ctk.CTkFrame):
    """A text field with a magnifier. Calls `changed(text)` a moment after the last key."""

    def __init__(self, parent, hint, changed, wait=150):
        super().__init__(parent, fg_color=T.INPUT, border_width=1, border_color=T.CONTROL, corner_radius=8)
        self.changed, self.wait, self._timer = changed, wait, None
        self.columnconfigure(1, weight=1)
        ctk.CTkLabel(self, text="", image=icon("search", T.TEXT_3, 16), width=20).grid(row=0, column=0, padx=(12, 6))
        self.box = ctk.CTkEntry(self, placeholder_text=hint, placeholder_text_color=T.TEXT_3, font=T.font(14), height=36, border_width=0, fg_color=T.INPUT, text_color=T.TEXT)
        self.box.grid(row=0, column=1, sticky="ew", padx=(0, 6), pady=2)
        self.box.bind("<KeyRelease>", self._later)
        self.box.bind("<Escape>", lambda e: self.clear())

    def _later(self, event=None):
        if self._timer:
            self.after_cancel(self._timer)
        self._timer = self.after(self.wait, self._now)

    def _now(self):
        self._timer = None
        self.changed(self.get())

    def get(self):
        return self.box.get().strip().lower()

    def clear(self):
        empty(self.box)
        self._now()

    def enable(self, on):
        self.box.configure(state="normal" if on else "disabled")


class Select(ctk.CTkOptionMenu):
    """A list to choose one value from. options: texts, or (value, text)."""

    def __init__(self, parent, options, changed=None, value=None, width=180):
        self.changed = changed
        super().__init__(parent, values=[""], command=self._picked, font=T.font(14), dropdown_font=T.font(14), height=38, width=width, corner_radius=8, fg_color=T.CARD_ALT, button_color=T.CARD_ALT,
                         button_hover_color=T.BORDER_HI, text_color=T.TEXT, dropdown_fg_color=T.CARD, dropdown_text_color=T.TEXT, dropdown_hover_color=T.PICKED, dynamic_resizing=False, anchor="w")
        self.fill(options, value)

    def fill(self, options, value=None):
        self.options = [o if isinstance(o, tuple) else (o, o) for o in options]
        self.configure(values=[text for _, text in self.options])
        self.choose(value if any(v == value for v, _ in self.options) else self.options[0][0] if self.options else "")

    def choose(self, value):
        self.value = value
        self.set(next((text for v, text in self.options if v == value), ""))

    def _picked(self, text):
        self.value = next(v for v, t in self.options if t == text)
        if self.changed:
            self.changed(self.value)

    def enable(self, on):
        self.configure(state="normal" if on else "disabled")


class Tabs(ctk.CTkFrame):
    """Round buttons in a line, one is chosen. options: (value, text)"""

    def __init__(self, parent, options, changed, value=None):
        super().__init__(parent, fg_color="transparent")
        self.changed, self.buttons = changed, {}
        self.value = value if value is not None else options[0][0]
        for v, text in options:
            b = ctk.CTkButton(self, text=text, font=T.font(13, True), height=32, width=30, corner_radius=16, border_width=1, command=lambda v=v: self.choose(v, True))
            b.grid(row=0, column=len(self.buttons), padx=(0, 6), pady=2)
            self.buttons[v] = b
        self.tight = False
        parent.bind("<Configure>", self._fit, add="+")
        self._paint()

    def _fit(self, event):
        """Less round and closer together where the space is small."""
        need = sum(b.winfo_reqwidth() for b in self.buttons.values()) + 6 * len(self.buttons) * T.scale(self)
        if not self.tight and need > event.width > 1:
            self.tight = True
            for b in self.buttons.values():
                b.configure(corner_radius=8)
                b.grid_configure(padx=(0, 4))

    def _paint(self):
        for v, b in self.buttons.items():
            on = v == self.value
            b.configure(fg_color=T.ACCENT_DIM if on else T.CARD, border_color=T.LINK if on else T.CONTROL, text_color=T.ON_DIM if on else T.TEXT_2, hover_color=T.ACCENT_DIM if on else T.CARD_ALT)

    def choose(self, value, tell=False):
        self.value = value
        self._paint()
        if tell:
            self.changed(value)

    def name(self, value, text):
        self.buttons[value].configure(text=text)

    def enable(self, on):
        for b in self.buttons.values():
            b.configure(state="normal" if on else "disabled")


class Check(ctk.CTkFrame):
    """A box to tick, with a line that explains it."""

    def __init__(self, parent, title, text="", value=False, changed=None):
        super().__init__(parent, fg_color="transparent")
        self.columnconfigure(0, weight=1)
        self.var = tk.BooleanVar(self, value)
        self.box = ctk.CTkCheckBox(self, text=title, variable=self.var, command=lambda: changed and changed(self.var.get()), font=T.font(14, True), text_color=T.TEXT, checkbox_width=20, checkbox_height=20,
                                   corner_radius=4, border_width=2, border_color=T.CONTROL, fg_color=T.ACCENT, hover_color=T.ACCENT_PRESS, text_color_disabled=T.TEXT_3)
        self.box.grid(row=0, column=0, sticky="w")
        if text:
            Text(self, text, 13, color=T.TEXT_3).grid(row=1, column=0, sticky="ew", padx=(30, 0), pady=(1, 0))

    def get(self):
        return self.var.get()

    def set(self, value):
        self.var.set(value)

    def enable(self, on):
        self.box.configure(state="normal" if on else "disabled")


class Choice(ctk.CTkFrame):
    """One of several, each with a title and an explanation. options: (value, title, text)"""

    def __init__(self, parent, label, options, value=None, changed=None):
        super().__init__(parent, fg_color="transparent")
        self.columnconfigure(0, weight=1)
        self.var, self.changed, self.lines = tk.StringVar(self, value or options[0][0]), changed, {}
        if label:
            Text(self, label, 13, True, T.TEXT, wrap=False).grid(row=0, column=0, sticky="w", pady=(0, 6))
        for i, (v, title, text) in enumerate(options, 1):
            box = ctk.CTkFrame(self, corner_radius=8, border_width=1)
            box.grid(row=i, column=0, sticky="ew", pady=(0, 6))
            box.columnconfigure(0, weight=1)
            radio = ctk.CTkRadioButton(box, text=title, value=v, variable=self.var, command=self._picked, font=T.font(14, True), text_color=T.TEXT, radiobutton_width=18, radiobutton_height=18, border_width_checked=5,
                                       border_width_unchecked=2, border_color=T.CONTROL, fg_color=T.ACCENT, hover_color=T.ACCENT, text_color_disabled=T.TEXT_3)
            radio.grid(row=0, column=0, sticky="w", padx=12, pady=(8, 2 if text else 8))
            parts = [box]
            if text:
                note = Text(box, text, 13, color=T.TEXT_3)
                note.grid(row=1, column=0, sticky="ew", padx=(42, 12), pady=(0, 8))
                parts.append(note)
            for p in parts:
                p.bind("<Button-1>", lambda e, v=v: self._click(v), add="+")
            self.lines[v] = (box, radio)
        self._paint()

    def _click(self, value):
        if self.lines[value][1].cget("state") != "disabled":
            self.var.set(value)
            self._picked()

    def _picked(self):
        self._paint()
        if self.changed:
            self.changed(self.get())

    def _paint(self):
        for v, (box, _) in self.lines.items():
            on = v == self.var.get()
            box.configure(fg_color=T.PICKED if on else T.CARD, border_color=T.LINK if on else T.BORDER_HI)

    def get(self):
        return self.var.get()

    def show(self, value, on):
        """Hide a choice that makes no sense now."""
        box = self.lines[value][0]
        box.grid() if on else box.grid_remove()
        if not on and self.get() == value:
            self._click(next(v for v, (b, _) in self.lines.items() if v != value and b.winfo_manager()))

    def enable(self, on):
        for _, radio in self.lines.values():
            radio.configure(state="normal" if on else "disabled")


# ── Boxes ────────────────────────────────────────────────────────────────────

class Card(ctk.CTkFrame):
    """A box with a title. Put your parts into `.body` with add()."""

    def __init__(self, parent, title="", note="", grow=False):
        super().__init__(parent, fg_color=T.CARD, corner_radius=12, border_width=1, border_color=T.BORDER)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        self.head = ctk.CTkFrame(self, fg_color="transparent")
        self.head.columnconfigure(0, weight=1)
        self.title = Text(self.head, title, 17, True, T.TEXT)
        self.title.grid(row=0, column=0, sticky="ew")
        self.actions = ctk.CTkFrame(self.head, fg_color="transparent", width=1, height=1)
        self.actions.grid(row=0, column=1, sticky="e")
        if title:
            self.head.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 0))
        self.note = Text(self, note, 13, color=T.TEXT_2)
        if note:
            self.note.grid(row=1, column=0, sticky="ew", padx=20, pady=(4, 0))
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.grid(row=2, column=0, sticky="nsew", padx=20, pady=(12, 18))
        self.body.columnconfigure(0, weight=1)
        self.rows = 0

    def add(self, widget, grow=False, gap=10):
        """The next part, below the others."""
        widget.grid(row=self.rows, column=0, sticky="nsew" if grow else "ew", pady=(0 if not self.rows else gap, 0))
        if grow:
            self.body.rowconfigure(self.rows, weight=1)
        self.rows += 1
        return widget

    def action(self, widget):
        """A button at the right of the title."""
        widget.grid(row=0, column=len(self.actions.grid_slaves()), padx=(8, 0))
        return widget

    def tell(self, text):
        self.note.configure(text=text)
        self.note.grid(row=1, column=0, sticky="ew", padx=20, pady=(4, 0)) if text else self.note.grid_remove()


def collapse(frame):
    """An empty frame keeps its old size in Tk, until it is told to be small."""
    frame.tk.call(frame._w, "configure", "-height", 1)


def row(parent, *makers, gap=8):
    """Parts beside each other. Each maker gets the row as its parent."""
    line = ctk.CTkFrame(parent, fg_color="transparent")
    line.parts = []
    for i, make in enumerate(makers):
        part = make(line)
        part.grid(row=0, column=i, padx=(0, gap), sticky="w")
        line.parts.append(part)
    return line


def field(parent, label, make):
    """A label above a part. The part is in .part"""
    box = ctk.CTkFrame(parent, fg_color="transparent")
    box.columnconfigure(0, weight=1)
    Text(box, label, 13, True, T.TEXT, wrap=False).grid(row=0, column=0, sticky="w", pady=(0, 4))
    box.part = make(box)
    box.part.grid(row=1, column=0, sticky="ew")
    return box


class Note(ctk.CTkFrame):
    """A colored message. tone: info, good, warn or bad"""

    def __init__(self, parent, text, tone="info", title="", button=None):
        line, color, behind = T.TONES[tone]
        super().__init__(parent, fg_color=behind, corner_radius=8, border_width=1, border_color=line)
        self.columnconfigure(1, weight=1)
        ctk.CTkLabel(self, text="", image=icon({"good": "check", "info": "info"}.get(tone, "warn"), color, 18), width=20).grid(row=0, column=0, rowspan=2, sticky="n", padx=(14, 10), pady=12)
        if title:
            Text(self, title, 14, True, color).grid(row=0, column=1, sticky="ew", padx=(0, 14), pady=(10, 0 if text else 10))
        self.text = Text(self, text, 13, color=T.TEXT if tone != "info" else T.TEXT_2)
        if text:
            self.text.grid(row=1, column=1, sticky="ew", padx=(0, 14), pady=(2 if title else 11, 11))
        if button:
            Button(self, button[0], button[1], small=True).grid(row=0, column=2, rowspan=2, padx=(0, 12), pady=8)


class Empty(ctk.CTkFrame):
    def __init__(self, parent, title, text=""):
        super().__init__(parent, fg_color="transparent")
        self.columnconfigure(0, weight=1)
        self.title = ctk.CTkLabel(self, text=title, font=T.font(15, True), text_color=T.TEXT_2)
        self.title.grid(row=0, column=0, pady=(24, 2))
        ctk.CTkLabel(self, text=text, font=T.font(13), text_color=T.TEXT_3).grid(row=1, column=0, pady=(0, 24))


class Scroll(ctk.CTkScrollableFrame):
    """A page that scrolls. The bar can only be seen when there is something to scroll."""

    def __init__(self, parent, color="transparent", **options):
        super().__init__(parent, fg_color=color, scrollbar_button_color=T.BORDER_HI, scrollbar_button_hover_color=T.CONTROL, **{"corner_radius": 0, **options})
        self._scrollbar.configure(height=10)  # without this no scrolling page could be lower than 200
        self._parent_canvas.configure(yscrollcommand=quiet_bar(self._scrollbar, T.PAGE if color == "transparent" else color))


def into_view(widget):
    """Scroll the page until the end of this part can be seen."""
    page = widget
    while page is not None and not isinstance(page, Scroll):
        page = page.master
    if page is None:
        return
    page.update_idletasks()
    canvas, inside = page._parent_canvas, page.winfo_height()
    top = widget.winfo_rooty() - page.winfo_rooty()
    seen, high = canvas.winfo_height(), widget.winfo_height()
    now = canvas.canvasy(0)
    if top + high > now + seen or top < now:
        canvas.yview_moveto(max(0, min(top - 8, top + high - seen + 8) if high < seen else top - 8) / max(1, inside))


def quiet_bar(bar, behind):
    """The place of the bar stays, so the page does not jump when the bar appears."""
    state = [None]

    def moved(first, last):
        needed = float(first) > 0 or float(last) < 1
        if needed != state[0]:
            state[0] = needed
            bar.configure(button_color=T.BORDER_HI if needed else behind, button_hover_color=T.CONTROL if needed else behind)
        bar.set(first, last)
    return moved


# ── Tables ───────────────────────────────────────────────────────────────────

_pictures = {}


def _drawn(widget, kind, draw, size):
    """Small pictures for the first column of a table, sharp at every Windows zoom."""
    s = T.scale(widget)
    key = (kind, ctk.get_appearance_mode(), s)
    if key not in _pictures:
        big = Image.new("RGBA", (round(size[0] * s) * 4, round(size[1] * s) * 4), (0, 0, 0, 0))
        draw(ImageDraw.Draw(big), 4 * s)
        _pictures[key] = ImageTk.PhotoImage(big.resize((big.width // 4, big.height // 4), Image.LANCZOS), master=widget.winfo_toplevel())
    return _pictures[key]


def box_picture(widget, state):
    """state: on, off or some"""
    def draw(d, s):
        on = state != "off"
        d.rounded_rectangle((2 * s, 1 * s, 18 * s, 17 * s), 4 * s, fill=T.now(T.ACCENT) if on else T.now(T.INPUT), outline=T.now(T.ACCENT if on else T.CONTROL), width=round(1.6 * s))
        if state == "on":
            d.line([(6 * s, 9.3 * s), (9 * s, 12.3 * s), (14.2 * s, 6 * s)], fill="#ffffff", width=round(2 * s), joint="curve")
        elif state == "some":
            d.line([(6 * s, 9 * s), (14 * s, 9 * s)], fill="#ffffff", width=round(2.2 * s))
    return _drawn(widget, "box-" + state, draw, (26, 18))


def switch_picture(widget, on, locked=False):
    def draw(d, s):
        color = T.now(T.TONES["good"][0]) if on else T.now(T.OFF)
        d.rounded_rectangle((2 * s, 1 * s, 38 * s, 19 * s), 9 * s, fill=color)
        x = 29 if on else 11
        d.ellipse(((x - 6.5) * s, 3.5 * s, (x + 6.5) * s, 16.5 * s), fill="#ffffff" if not locked else T.now(T.CARD_ALT))
    return _drawn(widget, f"switch-{on}-{locked}", draw, (46, 20))


class Tree(ctk.CTkFrame):
    """A list with scrollbars in the app's colors. `.view` is the real Treeview."""

    def __init__(self, parent, columns=(), show="headings", height=8, select="browse", sideways=False):
        super().__init__(parent, fg_color=T.INPUT, corner_radius=8, border_width=1, border_color=T.BORDER_HI)
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.view = ttk.Treeview(self, columns=columns, show=show, height=height, selectmode=select, style="App.Treeview")
        self.view.grid(row=0, column=0, sticky="nsew", padx=(2, 0), pady=2)
        look = {"fg_color": "transparent", "button_color": T.BORDER_HI, "button_hover_color": T.CONTROL}
        self.bar = ctk.CTkScrollbar(self, command=self.view.yview, width=14, height=40, **look)
        self.bar.grid(row=0, column=1, sticky="ns", padx=(0, 2), pady=4)
        self.near_end, self._set_bar = None, quiet_bar(self.bar, T.INPUT)
        self.view.configure(yscrollcommand=self._moved)
        if sideways:
            side = ctk.CTkScrollbar(self, command=self.view.xview, height=14, width=40, orientation="horizontal", **look)
            side.grid(row=1, column=0, sticky="ew", padx=4, pady=(0, 2))
            self.view.configure(xscrollcommand=quiet_bar(side, T.INPUT))
        for event in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.view.bind(event, self._wheel)

    def _moved(self, first, last):
        self._set_bar(first, last)
        if self.near_end and float(last) > 0.9:
            self.near_end()

    def _wheel(self, event):
        """Scroll this list, not also the page behind it."""
        if self.view.yview() == (0.0, 1.0):
            return None
        up = event.num == 4 or event.delta > 0
        steps = max(1, abs(event.delta) // 40) if event.delta else 3
        self.view.yview_scroll(-steps if up else steps, "units")
        return "break"


class Table(Tree):
    """Rows of texts. Click a title to sort, double-click a line to see all of it, Ctrl+C copies."""

    STEP = 400

    def __init__(self, parent, height=12, on_open=None):
        super().__init__(parent, height=height, select="extended", sideways=True)
        self.headers, self.rows, self.shown, self.order = [], [], 0, (None, False)
        self.near_end = self._more
        self.view.bind("<Double-1>", self._open)
        self.view.bind("<Return>", self._open)
        self.view.bind("<Control-c>", self._copy)
        self.on_open = on_open
        self.winfo_toplevel().bind("<<Theme>>", lambda e: self.winfo_exists() and self._sort(), add="+")

    @staticmethod
    def text(value):
        if value is None:
            return ""
        if isinstance(value, bool):
            return "true" if value else "false"
        return " ".join(str(value).split())[:300]

    def fill(self, headers, rows, tags=None):
        """tags: row → name of a color"""
        self.tags = tags
        if headers != self.headers:
            self.headers, self.order = list(headers), (None, False)
            ids = [str(i) for i in range(len(headers))]
            self.view.configure(columns=ids, displaycolumns=ids)
            s = T.scale(self)
            for i, h in enumerate(headers):
                self.view.heading(i, text=str(h), anchor="w", command=lambda i=i: self.sort(i))
                longest = max([str(h) + "  "] + [self.text(r[i])[:60] for r in rows[:60]], key=len)
                self.view.column(i, width=min(round(380 * s), max(round(80 * s), T.text_width(longest) + round(28 * s))), minwidth=round(50 * s), stretch=i == len(headers) - 1, anchor="w")
        self.rows = list(rows)
        self._sort()

    def sort(self, column):
        self.order = (column, not self.order[1] if self.order[0] == column else False)
        self._sort()

    def _sort(self):
        column, back = self.order
        rows = self.rows
        if column is not None:
            def key(r):
                v = r[column]
                return (2, "") if v is None or v == "" else (0, v) if isinstance(v, (int, float)) else (1, str(v).lower())
            rows = sorted(rows, key=key, reverse=back)
        for i, h in enumerate(self.headers):
            self.view.heading(i, text=f"{h}{'' if i != column else '  ▼' if back else '  ▲'}")
        self.sorted, self.shown = rows, 0
        self.view.delete(*self.view.get_children())
        for name, (_, color, _) in T.TONES.items():
            self.view.tag_configure(name, foreground=T.now(color))
        self.view.tag_configure("dim", foreground=T.now(T.TEXT_3))
        self._more()

    def _more(self):
        """Only the lines that can be seen soon are drawn, so 100,000 rows stay fast."""
        part = self.sorted[self.shown:self.shown + self.STEP]
        for i, r in enumerate(part, self.shown):
            self.view.insert("", "end", iid=str(i), values=[self.text(v) for v in r], tags=(self.tags(r),) if self.tags else ())
        self.shown += len(part)

    def chosen(self):
        return [self.sorted[int(i)] for i in self.view.selection()]

    def _open(self, event):
        if event.type == tk.EventType.ButtonPress and self.view.identify_region(event.x, event.y) != "cell":
            return
        rows = self.chosen()
        if rows:
            (self.on_open or self.details)(rows[0])

    def details(self, r):
        from .dialogs import DetailDialog
        DetailDialog(self.winfo_toplevel(), str(r[0] if r else ""), list(zip(self.headers, r)))

    def _copy(self, event=None):
        lines = ["\t".join(self.text(v) for v in r) for r in self.chosen()]
        if lines:
            self.clipboard_clear()
            self.clipboard_append("\n".join(lines))
        return "break"


# ── The list of objects ──────────────────────────────────────────────────────

COMMON = {"Account", "Contact", "Lead", "Opportunity", "Case", "Campaign", "Task", "Event", "User", "Product2", "Pricebook2", "PricebookEntry", "Quote", "QuoteLineItem", "Order", "OrderItem",
          "Contract", "Asset", "ServiceContract", "Entitlement"}


class CheckList(ctk.CTkFrame):
    """A searchable list with boxes. items: {"id", "text", "more", …}"""

    def __init__(self, parent, columns, changed, height=10):
        super().__init__(parent, fg_color="transparent")
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.changed, self.items, self.chosen, self.active, self.waiting = changed, [], set(), True, []
        self.tree = Tree(self, columns=("more",), show="tree headings", height=height)
        self.tree.grid(row=0, column=0, sticky="nsew")
        s = T.scale(self)
        self.view = self.tree.view
        self.view.heading("#0", text=columns[0], anchor="w")
        self.view.heading("more", text=columns[1], anchor="w")
        self.view.column("#0", width=round(210 * s), minwidth=round(120 * s))
        self.view.column("more", width=round(170 * s), minwidth=round(80 * s))
        self.view.bind("<ButtonRelease-1>", self._click)
        self.view.bind("<space>", self._space)
        self.tree.near_end = self._more
        self.winfo_toplevel().bind("<<Theme>>", lambda e: self.winfo_exists() and self.repaint(), add="+")

    def fill(self, items):
        self.items, self.waiting = items, list(items)
        self.view.delete(*self.view.get_children())
        self._more()

    def _more(self):
        part, self.waiting = self.waiting[:600], self.waiting[600:]
        for i in part:
            self.view.insert("", "end", iid=i["id"], text=" " + i["text"], values=(i["more"],), image=box_picture(self, "on" if i["id"] in self.chosen else "off"))

    def repaint(self):
        for i in self.view.get_children():
            self.view.item(i, image=box_picture(self, "on" if i in self.chosen else "off"))

    def _toggle(self, item):
        if item and self.active:
            self.chosen.symmetric_difference_update({item})
            self.view.item(item, image=box_picture(self, "on" if item in self.chosen else "off"))
            self.changed()

    def _click(self, event):
        if self.view.identify_region(event.x, event.y) in ("tree", "cell"):
            self._toggle(self.view.identify_row(event.y))

    def _space(self, event):
        self._toggle(self.view.focus())
        return "break"


class ObjectPicker(Card):
    """Choose one or more objects. The choice is shared: choose once, use it in every tool."""

    def __init__(self, parent, app, title="1. Choose objects", note="", changed=None):
        super().__init__(parent, title, note)
        self.app, self.changed, self.kind, self.words, self.on = app, changed, "all", "", True
        self.number = Text(self.actions, "", 13, True, T.LINK, wrap=False)
        self.number.grid(row=0, column=0)
        self.search = self.add(Search(self.body, "Search objects", self._search))
        self.tabs = self.add(Tabs(self.body, [("all", "All"), ("standard", "Standard"), ("custom", "Custom"), ("chosen", "Chosen")], self._kind))
        line = self.add(row(self.body, lambda p: Button(p, "Add common", self._common, small=True), lambda p: Button(p, "Add all shown", self._all, small=True), lambda p: Button(p, "Clear", self._clear, small=True)))
        self.buttons = line.parts
        self.list = self.add(CheckList(self.body, ("Object", "API name"), self._picked), grow=True)
        self.list.chosen = app.chosen
        self.state = Empty(self.body, "Loading the objects of your org…")
        app.watch_objects(self.refresh)
        app.watch_choice(self._others)
        self.refresh()

    @property
    def selected(self):
        """Only objects that this org really has."""
        return sorted(self.app.chosen)

    def _items(self):
        found = [o for o in self.app.objects or [] if self.kind == "all" or (self.kind == "chosen" and o["name"] in self.app.chosen) or (self.kind == "custom") == o["custom"] and self.kind != "chosen"]
        return [o for o in found if self.words in o["name"].lower() or self.words in o["label"].lower()]

    def refresh(self):
        if self.app.objects is None:
            self.list.grid_remove()
            self.state.title.configure(text=self.app.objects_error or "Loading the objects of your org…")
            self.state.grid(row=self.rows, column=0, sticky="ew")
        else:
            self.state.grid_remove()
            self.list.grid()
            self.shown = self._items()
            self.list.fill([{"id": o["name"], "text": o["label"], "more": o["name"]} for o in self.shown])
        self._count()

    def _count(self):
        n = len(self.app.chosen)
        self.number.configure(text=f"{n:,} chosen" if n else "None chosen")
        shown = len(getattr(self, "shown", []))
        self.buttons[1].configure(text=f"Add all {shown:,} shown")
        self.buttons[0].enable(self.on and bool(self.app.objects))
        self.buttons[1].enable(self.on and shown > 0)
        self.buttons[2].enable(self.on and n > 0)

    def _search(self, words):
        self.words = words
        self.refresh()

    def _kind(self, kind):
        self.kind = kind
        self.refresh()

    def _picked(self):
        self.app.choice_changed(self)
        self._count()
        if self.changed:
            self.changed()

    def _others(self, source):
        """Another page changed the choice."""
        if source is not self:
            self.refresh() if self.kind == "chosen" else self.list.repaint()
            self._count()
            if self.changed:
                self.changed()

    def _set(self, names, clear=False):
        if clear:
            self.app.chosen.clear()
        self.app.chosen.update(names)
        self.refresh() if self.kind == "chosen" else self.list.repaint()
        self._picked()

    def _common(self):
        self._set(o["name"] for o in self.app.objects if o["name"] in COMMON)

    def _all(self):
        self._set(o["name"] for o in self.shown)

    def _clear(self):
        self._set([], True)

    def enable(self, on):
        self.on = self.list.active = on
        self._count()


# ── Progress and result ──────────────────────────────────────────────────────

def open_path(path, inside=False):
    """Open a file or folder. inside: show the file in its folder."""
    try:
        if sys.platform == "win32":
            if inside and os.path.isfile(path):
                subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
            else:
                os.startfile(path)  # noqa: only on Windows
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path] if inside else ["open", path])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(path) if inside else path], stderr=subprocess.DEVNULL)
    except OSError:
        pass


class JobPanel(ctk.CTkFrame):
    """
    Runs one task at a time and shows how it is going. The task works in the background and only sends messages;
    everything on the screen is changed here, in the window's own thread.
    """

    def __init__(self, parent, app, stop_note=""):
        super().__init__(parent, fg_color="transparent", height=0)
        self.columnconfigure(0, weight=1)
        self.app, self.stop_note, self.job, self.card, self.table, self.result = app, stop_note, None, None, None, None
        self.log_lines, self.log_open, self.slim, self.below = [], False, False, 0  # below: free space under it

    @property
    def running(self):
        return self.job is not None

    def clear(self):
        if not self.running:
            if self.card:
                self.card.destroy()
            self.card = self.table = self.result = None
            collapse(self)

    def run(self, work, done=None, show=None, failed=None, quiet=False, slim=False, title="Working"):
        """
        work(job) runs in the background. done(answer), failed(answer) and show(view) run in the window.
        quiet: a good result needs no message, because the page itself shows it.
        slim: only one line, for pages where a table needs the space.
        """
        if self.running:
            return
        self.clear()
        self.on_done, self.on_show, self.on_failed, self.quiet, self.slim = done, show, failed, quiet, slim
        self.log_lines, self.log_open = [], False
        self._make_line(title) if slim else self._make_running(title)
        self.job = jobs.start(work, self.app.client, self.app.login.title)
        self.app.job_changed(self, True)
        self.after(30, lambda: self.winfo_exists() and into_view(self))
        self.after(50, self._poll)

    def _make_line(self, title):
        self.card = ctk.CTkFrame(self, fg_color=T.CARD, corner_radius=10, border_width=1, border_color=T.BORDER_HI)
        self.card.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        self.card.columnconfigure(0, weight=1)
        self.says = Text(self.card, title + "…", 14, color=T.TEXT)
        self.says.grid(row=0, column=0, sticky="ew", padx=(16, 12))
        self.bar = ctk.CTkProgressBar(self.card, height=10, width=180, corner_radius=5, fg_color=T.CARD_ALT, progress_color=T.ACCENT)
        self.bar.grid(row=0, column=1, padx=(0, 14))
        self.bar.set(0)
        self.stop_button = Button(self.card, "Stop", self.stop, small=True, picture="stop")
        self.stop_button.grid(row=0, column=2, padx=(0, 10), pady=8)

    def tell(self, answer):
        """Show a message without a task."""
        self.clear()
        self.slim = True
        self._make_line("")
        self._show_line(answer)

    def _show_line(self, answer):
        """The result in one line: what happened, and the buttons for the file."""
        self.card.destroy()
        files = [f for f in answer["files"] if f]
        text = " ".join(answer["notes"]) or (files[0] if files else "")
        self.card = Note(self, text, answer["tone"], answer["title"])
        self.card.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        side = ctk.CTkFrame(self.card, fg_color="transparent")
        side.grid(row=0, column=2, rowspan=2, padx=(0, 12), pady=8)
        if files:
            Button(side, "Open file", lambda: open_path(files[0]), "primary", small=True).grid(row=0, column=0, padx=(0, 8))
            Button(side, "Show in folder", lambda: open_path(files[0], True), small=True).grid(row=0, column=1, padx=(0, 8))
        Button(side, "Close", self.clear, small=True).grid(row=0, column=2)

    def _make_running(self, title):
        self.card = Card(self, title)
        self.card.grid(row=0, column=0, sticky="ew", pady=(0, self.below))
        self.stop_button = self.card.action(Button(self.card.actions, "Stop", self.stop, small=True, picture="stop"))
        self.bar = self.card.add(ctk.CTkProgressBar(self.card.body, height=10, corner_radius=5, fg_color=T.CARD_ALT, progress_color=T.ACCENT))
        self.bar.set(0)
        self.says = self.card.add(Text(self.card.body, "Starting…", 13), gap=8)
        self.holder = self.card.add(ctk.CTkFrame(self.card.body, fg_color="transparent", height=0), gap=6)
        self.holder.columnconfigure(0, weight=1)
        self.log_button = self.card.add(Button(self.card.body, "Show details", self._toggle_log, "link", small=True, width=110, anchor="w"), gap=4)
        self.log_button.grid(sticky="w")
        self.log_box = ctk.CTkTextbox(self.card.body, height=170, font=T.font(12, mono=True), fg_color=T.INPUT, text_color=T.TEXT_2, border_width=1, border_color=T.BORDER_HI, corner_radius=8, wrap="word")
        for kind, (_, color, _) in T.TONES.items():
            self.log_box.tag_config(kind, foreground=T.now(color))

    def stop(self):
        if self.job:
            self.job.cancel.set()
            self.stop_button.configure(text="Stopping…", state="disabled")
            if self.stop_note:
                self.says.configure(text=self.stop_note)

    def _toggle_log(self):
        self.log_open = not self.log_open
        self.log_button.configure(text="Hide details" if self.log_open else f"Show details ({len(self.log_lines)})")
        if self.log_open:
            self.log_box.grid(row=self.card.rows, column=0, sticky="ew", pady=(4, 0))
            self._write(self.log_lines[-1500:], fresh=True)
        else:
            self.log_box.grid_remove()

    def _write(self, lines, fresh=False):
        self.log_box.configure(state="normal")
        if fresh:
            self.log_box.delete("1.0", "end")
        for when, kind, text in lines:
            self.log_box.insert("end", f"{when}  {text}\n", {"success": "good", "warn": "warn", "error": "bad"}.get(kind, ()))
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def _poll(self):
        if not self.winfo_exists() or not self.job:
            return
        progress = view = finished = None
        lines = []
        try:
            for _ in range(2000):
                kind, data = self.job.messages.get_nowait()
                if kind == "progress":
                    progress = data
                elif kind == "log":
                    lines.append((time.strftime("%H:%M:%S"), *data))
                elif kind == "show":
                    view = data
                else:
                    finished = data
        except queue.Empty:
            pass
        if lines:
            self.log_lines += lines
            if self.log_open:
                self._write(lines)
            elif not self.slim:
                self.log_button.configure(text=f"Show details ({len(self.log_lines)})")
        if progress and not (self.job.cancel.is_set() and self.stop_note):
            percent, text, share = progress
            self.bar.set(percent / 100)
            self.says.configure(text=text + self._time_left(share))
        if view is not None:
            if self.on_show:
                self.on_show(view)
            elif not self.slim and isinstance(view, dict) and "headers" in view:
                self._show_table(view)
        if finished is not None:
            self._finish(finished)
        else:
            self.after(80, self._poll)

    def _time_left(self, share):
        """Only after some seconds, when the guess is worth something."""
        spent = time.time() - self.job.started
        if not share or share >= 1 or spent < 8 or share < 0.03:
            return ""
        return f", about {readable_seconds(spent / share - spent)} left"

    def _show_table(self, view):
        if not self.table:
            self.table = Table(self.holder, height=min(10, max(3, len(view["rows"]))))
            self.table.grid(row=0, column=0, sticky="ew", pady=(4, 0))
        place = self.table.view.yview()[0]
        self.table.fill(view["headers"], view["rows"])
        self.table.view.yview_moveto(place)

    def _finish(self, answer):
        self.job = None
        self.result = answer
        self.app.job_changed(self, False)
        aborted = isinstance(answer, dict) and bool(answer.get("aborted"))
        if self.app.login.ended:
            self.app.login_ended()
        if aborted or not self.quiet:
            self._show_result(answer)
        else:
            self.card.destroy()
            self.card = self.table = None
            collapse(self)
        if self.card:
            self.after(30, lambda: self.winfo_exists() and into_view(self))
        after = self.on_failed if aborted else self.on_done
        if after:
            after(answer)

    def _show_result(self, answer):
        if self.slim:
            return self._show_line(answer)
        line, color, behind = T.TONES[answer["tone"]]
        card = self.card
        card.configure(border_color=line)
        card.title.configure(text=answer["title"], text_color=color)
        for w in card.actions.winfo_children():
            w.destroy()
        card.action(Button(card.actions, "Close", self.clear, small=True))
        self.bar.grid_remove()
        self.says.grid_remove()
        top = ctk.CTkFrame(card.body, fg_color="transparent", height=0)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(0, weight=1)
        if answer["numbers"]:
            tiles = ctk.CTkFrame(top, fg_color="transparent")
            tiles.grid(row=0, column=0, sticky="ew", pady=(0, 6))
            boxes, across = [], [0]

            def arrange(event=None):
                """Four beside each other, or two where the space is small."""
                n = 4 if not event or event.width / T.scale(self) > 480 else 2
                if n != across[0]:
                    across[0] = n
                    for c in range(4):
                        tiles.columnconfigure(c, weight=int(c < n), uniform="tile" if c < n else "")
                    for i, tile in enumerate(boxes):
                        tile.grid(row=i // n, column=i % n, sticky="ew", padx=(0, 6), pady=(0, 6))
            for name, value in answer["numbers"]:
                tile = ctk.CTkFrame(tiles, fg_color=T.CARD_ALT, corner_radius=8)
                boxes.append(tile)
                ctk.CTkLabel(tile, text=f"{value:,}" if isinstance(value, int) else str(value), font=T.font(20, True), text_color=T.TEXT, height=24).pack(anchor="w", padx=12, pady=(8, 0))
                ctk.CTkLabel(tile, text=name, font=T.font(12), text_color=T.TEXT_3, height=16).pack(anchor="w", padx=12, pady=(0, 8))
            arrange()
            tiles.bind("<Configure>", arrange)
        for i, text in enumerate(answer["notes"], 1):
            Text(top, text, 13, color=T.TEXT_2).grid(row=i, column=0, sticky="ew", pady=(0, 4))
        files = [f for f in answer["files"] if f]
        if files:
            buttons = ctk.CTkFrame(top, fg_color="transparent")
            buttons.grid(row=20, column=0, sticky="w", pady=(6, 4))
            first = files[0]
            Button(buttons, "Open file", lambda: open_path(first), "primary", small=True, picture="open").grid(row=0, column=0, padx=(0, 8))
            Button(buttons, "Show in folder", lambda: open_path(first, True), small=True, picture="folder").grid(row=0, column=1, padx=(0, 8))
            Text(top, first, 12, color=T.TEXT_3).grid(row=21, column=0, sticky="ew", pady=(2, 0))
