"""The main window: menu on the left, the org at the top, one page in the middle."""

import os
import queue
import sys
import threading
import traceback
from tkinter import filedialog

import customtkinter as ctk
from PIL import ImageTk

from .. import APP_NAME
from ..core.client import Client
from ..core.settings import Settings, folder
from ..core.util import stamp
from . import theme as T
from .dialogs import Confirm
from .icons import icon, logo
from .login import LoginPage
from .menu import GROUPS, TOOLS
from .pages import PAGES
from .widgets import Button, Note, Scroll, into_view

KINDS = {"xlsx": ("Excel file", "*.xlsx"), "csv": ("CSV file", "*.csv"), "zip": ("ZIP file", "*.zip"), "xml": ("XML file", "*.xml")}


class App(ctk.CTk):
    def __init__(self):
        self.settings = Settings()
        ctk.set_appearance_mode(self.settings.get("theme", "dark"))
        super().__init__(fg_color=T.PAGE)
        self.title(APP_NAME)
        self._set_icon()
        T.style_tables(self)
        self._first_size()
        self.login = self.client = self.shell = None
        self.objects, self.objects_error, self.chosen = None, "", set()
        self.watchers, self.choice_watchers, self.running = [], [], set()
        self.protocol("WM_DELETE_WINDOW", self.quit_app)
        self.bind("<Configure>", self._resized)
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.page = None
        self.start_page = LoginPage(self, self.logged_in)
        self.start_page.grid(row=0, column=0, sticky="nsew")

    # ── The window ───────────────────────────────────────────────────────────

    def _first_size(self):
        s = ctk.ScalingTracker.get_window_scaling(self)
        wide, high = self.winfo_screenwidth() / s, self.winfo_screenheight() / s
        width, height = min(1320, int(wide * 0.92)), min(860, int(high * 0.86))
        self.minsize(min(880, int(wide * 0.95)), min(560, int(high * 0.8)))
        self.geometry(f"{width}x{height}+{int((wide - width) / 2 * s)}+{int(max(0, (high - height) / 2.6) * s)}")
        if high < 760:  # a small screen: use all of it
            self.after(80, self._maximize)

    def _maximize(self):
        try:
            self.state("zoomed")
        except Exception:  # Linux has no such state
            pass

    def _set_icon(self):
        self.icon_file = None  # for the small windows
        try:
            self._picture = ImageTk.PhotoImage(logo(), master=self)
            self.iconphoto(True, self._picture)
            if sys.platform == "win32":  # the taskbar wants an .ico
                path = os.path.join(folder(), "app.ico")
                if not os.path.exists(path):
                    os.makedirs(folder(), exist_ok=True)
                    logo().save(path, sizes=[(16, 16), (32, 32), (48, 48)])
                self.iconbitmap(path)
                self.icon_file = path
        except Exception:  # only a picture: never a reason to stop
            pass

    def _resized(self, event):
        """A narrow window shows only the icons of the menu."""
        if event.widget is self and self.shell:
            self.shell.fold(event.width / T.scale(self) < 1080)

    def come_to_front(self):
        self.deiconify()
        self.lift()
        self.attributes("-topmost", True)
        self.after(300, lambda: self.attributes("-topmost", False))
        self.focus_force()

    def theme_button(self, parent, behind):
        """Sun or moon. Light and dark."""
        def paint():
            dark = ctk.get_appearance_mode() == "Dark"
            button.configure(image=icon("sun" if dark else "moon", T.TEXT, 20))

        def change():
            new = "light" if ctk.get_appearance_mode() == "Dark" else "dark"
            self.settings.set(theme=new)
            ctk.set_appearance_mode(new)
            T.style_tables(self)
            paint()
            self.event_generate("<<Theme>>")
        button = ctk.CTkButton(parent, text="", width=40, height=40, corner_radius=8, fg_color=behind, hover_color=T.CARD_ALT, command=change)
        paint()
        return button

    # ── Login ────────────────────────────────────────────────────────────────

    def logged_in(self, login):
        self.login, self.client = login, Client(login)
        self.start_page.destroy()
        self.shell = Shell(self)
        self.shell.grid(row=0, column=0, sticky="nsew")
        self.shell.fold(self.winfo_width() / T.scale(self) < 1080)
        self.show("home")
        self.load_objects()

    def login_ended(self):
        """Salesforce ended the login. The pages stay, so nothing that was chosen is lost."""
        if self.shell:
            self.shell.state("ended")

    def log_in_again(self):
        """Back to the login page. The pages come back when it is the same org."""
        old = (self.shell, self.login)
        self.shell.grid_remove()

        def done(login):
            self.start_page.destroy()
            if login.instance_url != old[1].instance_url:
                old[0].destroy()
                self._forget()
                self.logged_in(login)
                return
            old[1].access_token, old[1].refresh_token, old[1].ended = login.access_token, login.refresh_token, False
            self.shell.grid()
            self.shell.state("ok")
        self.start_page = LoginPage(self, done)
        self.start_page.grid(row=0, column=0, sticky="nsew")

    def _forget(self):
        self.shell = self.page = None
        self.objects, self.objects_error = None, ""
        self.chosen.clear()
        self.watchers, self.choice_watchers, self.running = [], [], set()

    def log_out(self):
        def go():
            for panel in list(self.running):
                panel.stop()
            login = self.login
            threading.Thread(target=login.log_out, daemon=True).start()
            self.shell.destroy()
            self._forget()
            self.login = self.client = None
            self.start_page = LoginPage(self, self.logged_in)
            self.start_page.grid(row=0, column=0, sticky="nsew")
        self._leave("Log out?", "Log out", go)

    def quit_app(self):
        self._leave("Close the app?", "Close", self.destroy)

    def _leave(self, title, button, go):
        if self.running:
            Confirm(self, title, ["Something is still running. It will be stopped before the end."], button, go)
        else:
            go()

    # ── Shared by the pages ──────────────────────────────────────────────────

    def show(self, page_id):
        if self.shell:
            self.shell.show(page_id)

    def later(self, work, done):
        """A short question to Salesforce. done(answer, problem) runs in the window."""
        box = queue.Queue()

        def run():
            try:
                box.put((work(), None))
            except Exception as err:
                box.put((None, err))

        def look():
            try:
                answer, problem = box.get_nowait()
            except queue.Empty:
                self.after(60, look)
                return
            if self.login and self.login.ended:
                self.login_ended()
            done(answer, problem)
        threading.Thread(target=run, daemon=True).start()
        self.after(60, look)

    def load_objects(self):
        self.objects, self.objects_error, client = None, "", self.client
        client.describes.clear()

        def done(found, problem):
            if self.client is not client:
                return
            if problem:
                self.objects_error = f"The objects could not be loaded: {problem}"
            else:
                self.objects = found
                self.chosen &= {o["name"] for o in found}
            for tell in list(self.watchers):
                tell()
        for tell in list(self.watchers):
            tell()
        self.later(client.objects, done)

    def watch_objects(self, tell):
        self.watchers.append(tell)

    def watch_choice(self, tell):
        self.choice_watchers.append(tell)

    def choice_changed(self, source):
        for tell in list(self.choice_watchers):
            tell(source)

    def job_changed(self, panel, running):
        (self.running.add if running else self.running.discard)(panel)
        if self.shell:
            self.shell.mark()

    def ask_save(self, name, *kinds):
        """Where to save? name: without date and ending. Returns the path or None. The folder is remembered."""
        start = self.settings.get("folder", "")
        if not os.path.isdir(start):
            start = next((p for p in (os.path.expanduser("~/Downloads"), os.path.expanduser("~")) if os.path.isdir(p)), "")
        path = filedialog.asksaveasfilename(parent=self, initialdir=start, initialfile=f"{name}.{kinds[0]}" if kinds[0] == "xml" else f"{name}_{stamp()}.{kinds[0]}", defaultextension=f".{kinds[0]}",
                                            filetypes=[KINDS[k] for k in kinds])
        if not path:
            return None
        if not path.lower().endswith(tuple(f".{k}" for k in kinds)):
            path += f".{kinds[0]}"
        self.settings.set(folder=os.path.dirname(path))
        return os.path.normpath(path)

    def report_callback_exception(self, kind, error, trace):
        """A mistake in the app itself is shown, never swallowed."""
        text = "".join(traceback.format_exception(kind, error, trace))
        print(text, file=sys.stderr)
        if self.shell and self.page:
            self.shell.trouble(f"{kind.__name__}: {error}", text)


class Shell(ctk.CTkFrame):
    """Menu, top bar and the pages. A page stays alive when you open another one, so its work goes on."""

    def __init__(self, app):
        super().__init__(app, fg_color=T.PAGE, corner_radius=0)
        self.app, self.pages, self.items, self.folded = app, {}, {}, None
        self.rowconfigure(1, weight=1)
        self.columnconfigure(1, weight=1)
        self._menu()
        self._topbar()
        self.middle = ctk.CTkFrame(self, fg_color=T.PAGE, corner_radius=0)
        self.middle.grid(row=1, column=1, sticky="nsew")
        self.middle.rowconfigure(1, weight=1)
        self.middle.columnconfigure(0, weight=1)
        self.alerts = ctk.CTkFrame(self.middle, fg_color=T.PAGE, height=1, corner_radius=0)

    # ── Menu ─────────────────────────────────────────────────────────────────

    def _menu(self):
        self.menu = ctk.CTkFrame(self, fg_color=T.BAR, corner_radius=0, width=244)
        self.menu.grid(row=0, column=0, rowspan=2, sticky="nsew")
        self.menu.grid_propagate(False)
        self.menu.rowconfigure(1, weight=1)
        self.menu.columnconfigure(0, weight=1)
        top = ctk.CTkFrame(self.menu, fg_color="transparent", height=58)
        top.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(top, text="", image=ctk.CTkImage(logo(), size=(32, 32))).grid(row=0, column=0, padx=(14, 10), pady=13)
        self.brand = ctk.CTkLabel(top, text=APP_NAME, font=T.font(15, True), text_color=T.TEXT)
        self.brand.grid(row=0, column=1)
        self.list = Scroll(self.menu, T.BAR)
        self.list.grid(row=1, column=0, sticky="nsew")
        self.list.columnconfigure(0, weight=1)
        self.heads = []
        self._item("home", "home", "Dashboard", T.TEXT_2)
        for group, tools in GROUPS:
            head = ctk.CTkLabel(self.list, text=group, font=T.font(12, True), text_color=T.TEXT_3, anchor="w", height=18)
            head.grid(sticky="ew", padx=12, pady=(8, 2))
            self.heads.append((head, group))
            for tool in tools:
                self._item(tool[0], tool[1], tool[2], T.HUES[group])
        ctk.CTkFrame(self.menu, fg_color=T.BORDER, height=1, corner_radius=0).grid(row=2, column=0, sticky="ew")
        foot = ctk.CTkFrame(self.menu, fg_color="transparent")
        foot.grid(row=3, column=0, sticky="ew", padx=12, pady=(10, 12))
        foot.columnconfigure(0, weight=1)
        user = self.app.login.user
        self.person = ctk.CTkFrame(foot, fg_color="transparent", height=36, width=110)
        self.person.grid(row=0, column=0, sticky="ew")
        for text, size, color in ((user["name"] or "Logged in", 13, T.TEXT), (user["username"], 11, T.TEXT_3)):
            ctk.CTkLabel(self.person, text=text, font=T.font(size), text_color=color, height=17, width=20, anchor="w").pack(anchor="w")
        self.person.pack_propagate(False)
        self.exit = Button(foot, "Log out", self.app.log_out, small=True, picture="exit", width=44)
        self.exit.grid(row=0, column=1, padx=(6, 0))

    def _item(self, page_id, picture, name, hue):
        button = ctk.CTkButton(self.list, text="  " + name, image=icon(picture, hue, 19), anchor="w", font=T.font(14), height=31, corner_radius=8, fg_color="transparent", hover_color=T.CARD_ALT, text_color=T.TEXT_2,
                               command=lambda: self.show(page_id))
        button.grid(sticky="ew", padx=4, pady=1)
        self.items[page_id] = (button, "  " + name)

    def fold(self, small):
        if small == self.folded:
            return
        self.folded = small
        self.menu.configure(width=76 if small else 244)
        self.mark()
        for head, group in self.heads:
            head.configure(text="" if small else group, height=4 if small else 18)
        self.brand.grid_remove() if small else self.brand.grid()
        self.person.grid_remove() if small else self.person.grid()
        self.exit.configure(text="" if small else "Log out")

    def mark(self):
        """A dot beside the pages that are working."""
        busy = {panel.page_id for panel in self.app.running if getattr(panel, "page_id", None)}
        for page_id, (button, name) in self.items.items():
            button.configure(text=("•" if page_id in busy else "") if self.folded else name + ("   •" if page_id in busy else ""))

    # ── Top bar ──────────────────────────────────────────────────────────────

    def _topbar(self):
        login = self.app.login
        label, color, behind = T.ORG[login.org["kind"]]
        bar = ctk.CTkFrame(self, fg_color=behind, corner_radius=0, height=60)
        bar.grid(row=0, column=1, sticky="ew")
        bar.columnconfigure(2, weight=1)
        ctk.CTkFrame(bar, fg_color=color, height=4, corner_radius=0).grid(row=0, column=0, columnspan=6, sticky="ew")
        ctk.CTkLabel(bar, text=label, font=T.font(12, True), text_color="#ffffff", fg_color=color, corner_radius=5, height=27).grid(row=1, column=0, rowspan=2, padx=(24, 12), pady=10)
        ctk.CTkLabel(bar, text=login.title, font=T.font(14, True), text_color=T.TEXT, height=20).grid(row=1, column=1, sticky="sw", pady=(7, 0))
        ctk.CTkLabel(bar, text=login.host, font=T.font(12), text_color=T.TEXT_3, height=16).grid(row=2, column=1, sticky="nw", pady=(0, 8))
        self.dot = ctk.CTkFrame(bar, width=10, height=10, corner_radius=5)
        self.dot.grid(row=1, column=3, rowspan=2, padx=(0, 8))
        self.status = ctk.CTkLabel(bar, text="", font=T.font(13), text_color=T.TEXT_2)
        self.status.grid(row=1, column=4, rowspan=2, padx=(0, 10))
        self.app.theme_button(bar, behind).grid(row=1, column=5, rowspan=2, padx=(0, 18))
        self._status("ok")

    def _status(self, state):
        self.dot.configure(fg_color=T.TONES["good" if state == "ok" else "bad"][0])
        self.status.configure(text=f"Connected, API {self.app.login.api_version}" if state == "ok" else "Login ended")

    def state(self, state):
        self._status(state)
        for w in self.alerts.winfo_children():
            w.destroy()
        if state == "ok":
            self.alerts.grid_forget()
        else:
            self._alert(Note(self.alerts, "What you chose on the pages stays.", "bad", "Your Salesforce login has ended", ("Log in again", self.app.log_in_again)))

    def _alert(self, note):
        note.pack(fill="x", padx=24, pady=(14, 0))
        self.alerts.grid(row=0, column=0, sticky="ew")

    def trouble(self, title, details):
        for w in self.alerts.winfo_children():
            w.destroy()

        def close():
            for w in self.alerts.winfo_children():
                w.destroy()
            self.alerts.grid_forget()

        def copy():
            self.clipboard_clear()
            self.clipboard_append(details)
            close()
        self._alert(Note(self.alerts, title, "bad", "Something went wrong in the app", ("Copy details and close", copy)))

    # ── Pages ────────────────────────────────────────────────────────────────

    def show(self, page_id):
        app = self.app
        if page_id not in self.pages:
            self.pages[page_id] = PAGES[page_id](self.middle, app)
        for other, page in self.pages.items():
            if other != page_id:
                page.grid_forget()
        app.page = self.pages[page_id]
        app.page.grid(row=1, column=0, sticky="nsew")
        for other, (button, _) in self.items.items():
            on = other == page_id
            button.configure(fg_color=T.ACCENT_DIM if on else "transparent", text_color=T.ON_DIM if on else T.TEXT_2, font=T.font(14, on))
        name = TOOLS[page_id]["name"] if page_id in TOOLS else "Dashboard"
        app.title(f"{name} - {app.login.title} - {APP_NAME}")
        app.page.shown()
        into_view(self.items[page_id][0])


def main():
    App().mainloop()
