"""What every page has: a title, the limits of the tool, and a place for its parts."""

import customtkinter as ctk

from .. import theme as T

from ..menu import TOOLS
from ..widgets import Button, JobPanel, Scroll, Text


class Page(ctk.CTkFrame):
    """
    layout  two    a list on the left, the options on the right (they scroll)
            stack  cards below each other (they scroll)
            fill   cards below each other, the last one takes the space that is left
    """
    tool = None
    layout = "two"

    def __init__(self, parent, app):
        super().__init__(parent, fg_color=T.PAGE, corner_radius=0)
        self.app, tool = app, TOOLS[self.tool]
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=26, pady=(16, 10))
        head.columnconfigure(1, weight=1)
        ctk.CTkLabel(head, text=tool["name"], font=T.font(25, True), text_color=T.TEXT, height=34).grid(row=0, column=0, sticky="w")
        self.short = ctk.CTkLabel(head, text=tool["short"], font=T.font(14), text_color=T.TEXT_2, height=20)
        self.short.grid(row=0, column=1, sticky="w", padx=(16, 0), pady=(6, 0))
        self.wide = True
        head.bind("<Configure>", self._head_size)
        self.about = ctk.CTkFrame(head, fg_color=T.CARD_ALT, corner_radius=8)
        self.about.columnconfigure(0, weight=1)
        for line in tool["about"]:
            Text(self.about, line, 13).grid(sticky="ew", padx=14, pady=(8, 0))
        Text(self.about, "", 4).grid()
        self.about_button = Button(head, "What you get, and the limits", self._about, "link", small=True, picture="info")
        self.about_button.grid(row=0, column=2, sticky="e")
        self.rows = 0
        if self.layout == "two":
            area = ctk.CTkFrame(self, fg_color="transparent")
            area.grid(row=1, column=0, sticky="nsew", padx=(26, 8), pady=(0, 16))
            area.rowconfigure(0, weight=1)
            area.columnconfigure(0, weight=9, uniform="two")
            area.columnconfigure(1, weight=11, uniform="two")
            self.left = ctk.CTkFrame(area, fg_color="transparent")
            self.left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
            self.left.rowconfigure(0, weight=1)
            self.left.columnconfigure(0, weight=1)
            self.area = self._scroll(area)
            self.area.grid(row=0, column=1, sticky="nsew")
        elif self.layout == "stack":
            self.area = self._scroll(self)
            self.area.grid(row=1, column=0, sticky="nsew", padx=(26, 8), pady=(0, 12))
        else:
            self.area = ctk.CTkFrame(self, fg_color="transparent")
            self.area.grid(row=1, column=0, sticky="nsew", padx=26, pady=(0, 18))
        self.area.columnconfigure(0, weight=1)
        self.build()

    def _head_size(self, event):
        """The explanation beside the title needs space."""
        wide = event.width / T.scale(self) > 800
        if wide != self.wide:
            self.wide = wide
            self.short.grid() if wide else self.short.grid_remove()

    @staticmethod
    def _scroll(parent):
        return Scroll(parent)

    def build(self):
        raise NotImplementedError

    def shown(self):
        """Called each time the page is opened."""

    def _about(self):
        self.about.grid_remove() if self.about.winfo_manager() else self.about.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(10, 0))

    def add(self, widget, grow=False, gap=14):
        """The next card."""
        inside = 0 if self.layout == "fill" else 6
        widget.grid(row=self.rows, column=0, sticky="nsew" if grow else "ew", pady=(0 if not self.rows else gap, 0), padx=(0, inside))
        if grow:
            self.area.rowconfigure(self.rows, weight=1)
        widget.place_row = self.rows
        self.rows += 1
        return widget

    def panel(self, parent=None, **options):
        panel = JobPanel(parent or self.area, self.app, **options)
        panel.page_id = self.tool
        panel.below = 12 if self.layout == "fill" and parent is None else 0
        return panel


