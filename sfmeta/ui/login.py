"""The first page: log in to Salesforce."""

import queue
import threading

import customtkinter as ctk

from ..core.auth import BrowserLogin, login_url
from ..core.util import Cancelled
from . import theme as T
from .dialogs import SetupGuide
from .icons import icon, logo
from .menu import GROUPS
from .widgets import Button, Note, Tabs, Text, collapse, entry

NOT_SALESFORCE = "This is not a Salesforce address. Use your My Domain address, for example mycompany.my.salesforce.com."


class LoginForm(ctk.CTkFrame):
    """Consumer Key, org type and the login button. Also used for the second org of Compare."""

    def __init__(self, parent, app, done, slot=""):
        super().__init__(parent, fg_color="transparent")
        self.app, self.done, self.slot, self.attempt = app, done, slot, None
        self.columnconfigure(0, weight=1)
        settings = app.settings
        Text(self, "Consumer Key", 14, True, T.TEXT, wrap=False).grid(sticky="w")
        self.key = entry(self, hint="3MVG9…")
        saved = settings.get("consumer_key" + slot) or settings.get("consumer_key") or ""
        if saved:
            self.key.insert(0, saved)
        self.key.grid(sticky="ew", pady=(5, 0))
        self.key.bind("<Return>", lambda e: self.start())
        under = ctk.CTkFrame(self, fg_color="transparent")
        under.grid(sticky="ew", pady=(2, 0))
        Button(under, "Open the setup guide", lambda: SetupGuide(app), "link", small=True, picture="help").grid(row=0, column=0)
        if not slot:
            self.forget_button = Button(under, "Forget this key", self._forget, "link", small=True)
            self.forget_button.grid(row=0, column=1, padx=(6, 0))
        Text(self, "Org type", 14, True, T.TEXT, wrap=False).grid(sticky="w", pady=(12, 5))
        self.kind = Tabs(self, [("login", "Production or Developer"), ("test", "Sandbox"), ("custom", "My Domain")], self._kind, settings.get("org_type" + slot, "test" if slot else "login"))
        self.kind.grid(sticky="w")
        self.domain = entry(self, hint="mycompany.my.salesforce.com")
        if settings.get("domain" + slot):
            self.domain.insert(0, settings.get("domain" + slot))
        self.domain.grid(sticky="ew", pady=(8, 0))
        self.domain.bind("<Return>", lambda e: self.start())
        self.button = Button(self, "Log in with Salesforce" if not slot else "Log in to the second org", self.start, "primary")
        self.button.configure(height=46)
        self.button.grid(sticky="ew", pady=(18, 0))
        self.message = ctk.CTkFrame(self, fg_color="transparent", height=0)
        self.message.columnconfigure(0, weight=1)
        self.message.grid(sticky="ew", pady=(12, 0))
        self._kind(self.kind.value)

    def _kind(self, kind):
        self.domain.grid() if kind == "custom" else self.domain.grid_remove()

    def _forget(self):
        """Start again from zero, for example with another org."""
        self.key.delete(0, "end")
        self.app.settings.set(consumer_key="", domain="", org_type="login")
        self.kind.choose("login", True)
        self.say("The saved Consumer Key was removed from this computer.", "good")

    def say(self, text="", tone="info", button=None):
        for w in self.message.winfo_children():
            w.destroy()
        if text:
            Note(self.message, text, tone, button=button).grid(sticky="ew")
        else:
            collapse(self.message)

    def start(self):
        if self.attempt:
            return
        key, kind = self.key.get().strip(), self.kind.value
        if not key:
            return self.say("Enter your Consumer Key first. The setup guide shows where to find it.", "bad")
        url = f"https://{kind}.salesforce.com" if kind != "custom" else login_url(self.domain.get())
        if not url:
            return self.say(NOT_SALESFORCE if self.domain.get().strip() else "Enter your My Domain address first.", "bad")
        self.attempt = attempt = BrowserLogin(key, url)
        self.answers = queue.Queue()

        def work():
            try:
                self.answers.put(("ok", attempt.run()))
            except Cancelled:
                self.answers.put(("stopped", None))
            except Exception as err:
                self.answers.put(("bad", str(err)))
        self.button.configure(text="Waiting for your browser…", state="disabled")
        self.say("Your browser opens now. Log in there and click Allow, then come back here.", button=("Cancel", self.cancel))
        self.copy = Button(self.message, "No browser window? Copy the login address", lambda: self._copy(attempt.address), "link", small=True)
        self.copy.grid(sticky="w", pady=(4, 0))
        threading.Thread(target=work, daemon=True).start()
        self.after(150, self._wait)

    def _copy(self, address):
        self.clipboard_clear()
        self.clipboard_append(address)
        self.copy.configure(text="Copied. Paste it into any browser on this computer.")

    def cancel(self):
        if self.attempt:
            self.attempt.cancel.set()

    def _wait(self):
        try:
            state, answer = self.answers.get_nowait()
        except queue.Empty:
            if self.winfo_exists():
                self.after(150, self._wait)
            return
        self.attempt = None
        self.button.configure(text="Log in with Salesforce" if not self.slot else "Log in to the second org", state="normal")
        if state == "ok":
            # Saved only now, because a wrong key should not come back
            self.app.settings.set(**{"consumer_key" + self.slot: self.key.get().strip(), "org_type" + self.slot: self.kind.value, "domain" + self.slot: self.domain.get().strip()})
            self.say()
            self.app.come_to_front()
            self.done(answer)
        elif state == "bad":
            self.say(answer, "bad")
            self.app.come_to_front()
        else:
            self.say()

    def destroy(self):
        self.cancel()
        super().destroy()


class LoginPage(ctk.CTkFrame):
    def __init__(self, app, done):
        super().__init__(app, fg_color=T.PAGE, corner_radius=0)
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        box = ctk.CTkFrame(self, fg_color=T.CARD, corner_radius=16, border_width=1, border_color=T.BORDER_HI)
        box.grid(row=0, column=0, padx=24, pady=20)
        side = ctk.CTkFrame(box, fg_color=T.BAR, corner_radius=14, width=290)
        side.grid(row=0, column=0, sticky="nsew", padx=(2, 0), pady=2)
        top = ctk.CTkFrame(side, fg_color="transparent")
        top.pack(anchor="w", padx=26, pady=(26, 8))
        ctk.CTkLabel(top, text="", image=ctk.CTkImage(logo(), size=(38, 38))).grid(row=0, column=0, padx=(0, 12))
        ctk.CTkLabel(top, text="SF Meta Exporter", font=T.font(18, True), text_color=T.TEXT).grid(row=0, column=1)
        ctk.CTkLabel(side, text="Export, back up and manage\nyour Salesforce org.", font=T.font(14), text_color=T.TEXT_2, justify="left").pack(anchor="w", padx=26, pady=(4, 12))
        for group, tools in GROUPS:
            ctk.CTkLabel(side, text=group, font=T.font(12, True), text_color=T.TEXT_3, height=18).pack(anchor="w", padx=26, pady=(8, 2))
            for tool in tools:
                line = ctk.CTkFrame(side, fg_color="transparent")
                line.pack(anchor="w", padx=(26, 40))
                ctk.CTkLabel(line, text="", image=icon(tool[1], T.HUES[group], 16), width=20, height=22).grid(row=0, column=0, padx=(0, 9))
                ctk.CTkLabel(line, text=tool[2], font=T.font(13), text_color=T.TEXT_2, height=22).grid(row=0, column=1)
        ctk.CTkLabel(side, text="", height=14).pack()

        form = ctk.CTkFrame(box, fg_color="transparent", width=470)
        form.grid(row=0, column=1, sticky="nsew", padx=36, pady=30)
        form.columnconfigure(0, weight=1, minsize=440)
        head = ctk.CTkFrame(form, fg_color="transparent")
        head.grid(sticky="ew")
        head.columnconfigure(0, weight=1)
        ctk.CTkLabel(head, text="Connect to Salesforce", font=T.font(24, True), text_color=T.TEXT, anchor="w").grid(row=0, column=0, sticky="w")
        app.theme_button(head, T.CARD).grid(row=0, column=1)
        Text(form, "You log in with your own browser, on Salesforce's page. Passkeys, security keys and single sign-on work. This app never sees your password.", 14).grid(sticky="ew", pady=(6, 20))
        self.form = LoginForm(form, app, done)
        self.form.grid(sticky="ew")
        self.side = side
        self.bind("<Configure>", self._fit)

    def _fit(self, event):
        """In a small window only the form."""
        s = T.scale(self)
        room = event.height >= self.side.winfo_reqheight() + 30 * s and event.width > 860 * s
        self.side.grid() if room else self.side.grid_remove()


