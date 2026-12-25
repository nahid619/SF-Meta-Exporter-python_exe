"""The first page after the login."""

import customtkinter as ctk

from .. import theme as T
from ..icons import icon
from ..menu import GROUPS
from ..widgets import Scroll, Text


class HomePage(Scroll):
    def __init__(self, parent, app):
        super().__init__(parent, T.PAGE)
        self.app = app
        self.columnconfigure((0, 1), weight=1, uniform="home")
        ctk.CTkLabel(self, text="What do you want to do?", font=T.font(25, True), text_color=T.TEXT).grid(row=0, column=0, columnspan=2, sticky="w", padx=20, pady=(16, 0))
        Text(self, "The bar at the top is red in a production org and green in a sandbox or developer org.", 14).grid(row=1, column=0, columnspan=2, sticky="ew", padx=20, pady=(4, 10))
        for n, (group, tools) in enumerate(GROUPS):
            box = ctk.CTkFrame(self, fg_color="transparent")
            box.grid(row=2 + n // 2, column=n % 2, sticky="new", padx=(20, 0) if n % 2 == 0 else (16, 14), pady=(6, 14))
            box.columnconfigure(0, weight=1)
            ctk.CTkLabel(box, text=group, font=T.font(15, True), text_color=T.HUES[group]).grid(sticky="w", pady=(0, 6))
            for tool in tools:
                self._tile(box, group, *tool[:4]).grid(sticky="ew", pady=(0, 8))
        self.usage = Text(self, "", 13, color=T.TEXT_3)
        self.usage.grid(row=9, column=0, columnspan=2, sticky="ew", padx=20, pady=(0, 16))

    def _tile(self, parent, group, page_id, picture, name, short):
        tile = ctk.CTkFrame(parent, fg_color=T.CARD, corner_radius=10, border_width=1, border_color=T.BORDER, cursor="hand2")
        tile.columnconfigure(1, weight=1)
        parts = [tile, ctk.CTkLabel(tile, text="", image=icon(picture, T.HUES[group], 22), width=24), ctk.CTkLabel(tile, text=name, font=T.font(15, True), text_color=T.TEXT, anchor="w", height=22),
                 ctk.CTkLabel(tile, text=short, font=T.font(13), text_color=T.TEXT_3, anchor="w", height=18)]
        parts[1].grid(row=0, column=0, rowspan=2, padx=(16, 14), pady=14)
        parts[2].grid(row=0, column=1, sticky="ew", pady=(10, 0), padx=(0, 14))
        parts[3].grid(row=1, column=1, sticky="ew", pady=(0, 11), padx=(0, 14))
        for p in parts:
            p.bind("<Button-1>", lambda e: self.app.show(page_id))
            p.bind("<Enter>", lambda e: tile.configure(fg_color=T.CARD_ALT, border_color=T.CONTROL))
            p.bind("<Leave>", lambda e: tile.configure(fg_color=T.CARD, border_color=T.BORDER))
        return tile

    def shown(self):
        usage = self.app.login.usage
        self.usage.configure(text=f"{usage[0]:,} of {usage[1]:,} API requests used in the last 24 hours." if usage else "")
