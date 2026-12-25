"""Small windows above the main one."""

import webbrowser

import customtkinter as ctk

from ..core.auth import CALLBACK
from . import theme as T
from .widgets import Button, Scroll, Text, entry


class Dialog(ctk.CTkToplevel):
    """The main window waits until this one is closed."""

    def __init__(self, app, title, width=520, height=None):
        super().__init__(app, fg_color=T.CARD)
        self.withdraw()
        self.app, self.size = app, (width, height)
        self.title(title)
        if app.icon_file:
            self.iconbitmap(app.icon_file)
        self.columnconfigure(0, weight=1)
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.grid(row=0, column=0, sticky="nsew", padx=26, pady=22)
        self.body.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self.bind("<Escape>", lambda e: self.close())
        self.protocol("WM_DELETE_WINDOW", self.close)

    def open(self):
        """In the middle of the app, never larger than the screen."""
        self.update_idletasks()
        s, (width, height) = T.scale(self), self.size
        most = int((self.winfo_screenheight() / s) * 0.86)
        self.geometry(f"{width}x{min(height or 200, most)}")
        self._place(height or 200, most, s)
        self.deiconify()
        if not height:
            # The texts know their lines only when the window is on the screen
            for wait in (20, 120):
                self.after(wait, lambda: self.winfo_exists() and self._place(int(self.body.winfo_reqheight() / s) + 46, most, s))
        self.transient(self.app)
        self.lift()
        self.after(60, self._hold)
        return self

    def _place(self, height, most, s):
        self.update_idletasks()
        width, height = self.size[0], min(height, most)
        x = self.app.winfo_rootx() + (self.app.winfo_width() - width * s) / 2
        y = self.app.winfo_rooty() + (self.app.winfo_height() - height * s) / 3
        y = min(y, self.winfo_screenheight() - (height + 60) * s)  # its last line stays on the screen
        self.geometry(f"{width}x{height}+{max(0, int(x))}+{max(0, int(y))}")

    def _hold(self):
        try:
            self.grab_set()
            self.focus_force()
        except Exception:  # the window is not on the screen yet
            if self.winfo_exists():
                self.after(60, self._hold)

    def close(self):
        self.grab_release()
        self.destroy()


class Confirm(Dialog):
    """
    Shown before anything is written to Salesforce. In production (or when the kind of org could not be checked) the
    person also has to type a word.
    """

    def __init__(self, app, title, lines, button, yes, word=None, changes=()):
        super().__init__(app, title)
        login, careful = app.login, bool(word) and T.needs_care(app.login)
        self.word, self.yes = word if careful else None, yes
        Text(self.body, title, 19, True, T.TEXT).grid(sticky="ew")
        if word:
            label, color, behind = T.ORG[login.org["kind"]]
            box = ctk.CTkFrame(self.body, fg_color=behind if careful else T.CARD_ALT, corner_radius=8, border_width=1, border_color=color if careful else T.BORDER_HI)
            box.grid(sticky="ew", pady=(14, 0))
            ctk.CTkLabel(box, text=label, font=T.font(12, True), text_color="#ffffff", fg_color=color, corner_radius=5, height=26).grid(row=0, column=0, rowspan=2, padx=12, pady=12)
            Text(box, login.title, 14, True, T.TEXT, wrap=False).grid(row=0, column=1, sticky="sw", pady=(8, 0))
            Text(box, login.host, 12, color=T.TEXT_3, wrap=False).grid(row=1, column=1, sticky="nw", pady=(0, 8))
        for line in lines:
            Text(self.body, line, 14).grid(sticky="ew", pady=(12, 0))
        if changes:
            holder = Scroll(self.body, T.INPUT, height=min(200, 30 * len(changes)), border_width=1, border_color=T.BORDER_HI, corner_radius=8)
            holder.grid(sticky="ew", pady=(12, 0))
            holder.columnconfigure(1, weight=1)
            for i, (kind, tone, text) in enumerate(changes[:200]):
                _, color, behind = T.TONES[tone]
                ctk.CTkLabel(holder, text=kind, font=T.font(12, True), text_color=color, fg_color=behind, corner_radius=5, height=22).grid(row=i, column=0, sticky="w", padx=(0, 10), pady=3)
                Text(holder, text, 13, color=T.TEXT, wrap=False).grid(row=i, column=1, sticky="w")
            if len(changes) > 200:
                Text(holder, f"and {len(changes) - 200:,} more", 13).grid(row=201, column=0, columnspan=2, sticky="w")
        self.box = None
        if careful:
            what = "This is a production org with real data." if login.org["kind"] == "production" else "We could not check if this is production."
            Text(self.body, f"{what} Type {word} to continue.", 14, True, T.TEXT).grid(sticky="ew", pady=(16, 6))
            self.box = entry(self.body)
            self.box.grid(sticky="ew")
            self.box.bind("<KeyRelease>", self._typed)
            self.box.bind("<Return>", lambda e: self._go())
        buttons = ctk.CTkFrame(self.body, fg_color="transparent")
        buttons.grid(sticky="e", pady=(20, 0))
        Button(buttons, "Go back", self.close).grid(row=0, column=0, padx=(0, 10))
        self.button = Button(buttons, button, self._go, "danger" if careful else "primary")
        self.button.grid(row=0, column=1)
        self.button.enable(not careful)
        self.open()

    def _typed(self, event=None):
        self.button.enable(self.box.get().strip().upper() == self.word)

    def _go(self):
        if self.word and self.box.get().strip().upper() != self.word:
            return
        self.close()
        self.yes()


class DetailDialog(Dialog):
    """Everything about one line of a table."""

    def __init__(self, app, title, pairs):
        super().__init__(app, "Details", 680, 560)
        self.body.rowconfigure(1, weight=1)
        Text(self.body, title, 18, True, T.TEXT).grid(sticky="ew")
        area = ctk.CTkTextbox(self.body, font=T.font(14), fg_color=T.INPUT, text_color=T.TEXT, border_width=1, border_color=T.BORDER_HI, corner_radius=8, wrap="word")
        area.grid(row=1, column=0, sticky="nsew", pady=14)
        area.tag_config("name", foreground=T.now(T.LINK))
        for name, value in pairs:
            area.insert("end", f"{name}\n", "name")
            area.insert("end", f"{'' if value is None else value}\n\n")
        area.configure(state="disabled")
        buttons = ctk.CTkFrame(self.body, fg_color="transparent")
        buttons.grid(row=2, column=0, sticky="e")

        def copy():
            self.clipboard_clear()
            self.clipboard_append("\n".join(f"{n}: {'' if v is None else v}" for n, v in pairs))
            copied.configure(text="Copied")
        copied = Button(buttons, "Copy", copy, picture="copy")
        copied.grid(row=0, column=0, padx=(0, 10))
        Button(buttons, "Close", self.close, "primary").grid(row=0, column=1)
        self.open()


class PickDialog(Dialog):
    """Choose one thing from a long list."""

    def __init__(self, app, title, columns, items, chosen):
        from .widgets import Search, Table
        super().__init__(app, title, 620, 600)
        self.body.rowconfigure(2, weight=1)
        self.items, self.chosen, self.columns = items, chosen, columns
        Text(self.body, title, 18, True, T.TEXT).grid(sticky="ew")
        self.search = Search(self.body, "Search", self._fill)
        self.search.grid(sticky="ew", pady=(12, 8))
        self.table = Table(self.body, on_open=self._take)
        self.table.grid(row=2, column=0, sticky="nsew")
        buttons = ctk.CTkFrame(self.body, fg_color="transparent")
        buttons.grid(row=3, column=0, sticky="e", pady=(14, 0))
        Button(buttons, "Close", self.close).grid(row=0, column=0, padx=(0, 10))
        Button(buttons, "Use this one", lambda: self.table.chosen() and self._take(self.table.chosen()[0]), "primary").grid(row=0, column=1)
        self._fill("")
        self.open()
        self.after(120, self.search.box.focus)

    def _fill(self, words):
        self.table.fill(self.columns, [i for i in self.items if words in " ".join(map(str, i)).lower()])

    def _take(self, line):
        self.close()
        self.chosen(line)


# ── Setup guide ──────────────────────────────────────────────────────────────

ON, OFF = "Turn on", "Turn off"
GUIDE = [
    ("Open Setup in Salesforce", ["Log in to your Salesforce org. Click the gear icon at the top right, then Setup."], None, []),
    ("Create a new External Client App", ["Type this in the Quick Find box on the left, and open the result. Then click \"New External Client App\" at the top right."], "External Client App Manager",
     ["Can't see it? Ask your Salesforce admin for access. Don't make a Connected App instead: Salesforce now blocks new ones by default."]),
    ("Fill in the basic information", [("External Client App Name", "SFMetaExporter"), ("API Name", "Salesforce fills this in for you"), ("Contact Email", "Your email address"), ("Distribution State", "Local")], None, []),
    ("Turn on OAuth and paste the callback URL", ["Open the OAuth Settings section and tick \"Enable OAuth\". Paste this into Callback URL:"], CALLBACK,
     ["Do you also use the web version? The same app works for both. Add the web address on a second line."]),
    ("Choose the OAuth scopes", ["Scopes say what the app may do. Move these two to the Selected side:", ("Full access (full)", "Lets the app read and change what you can"),
                                 ("Perform requests at any time (refresh_token, offline_access)", "Lets the login last longer")], None, ["The app can never do more than your own Salesforce user is allowed to do."]),
    ("Set the login and security options", ["These are in the same section, a little lower:", ("Enable Authorization Code and Credentials Flow", ON), ("Require user credentials in the POST body", OFF),
                                            ("Require Proof Key for Code Exchange (PKCE)", ON), ("Require secret for Web Server Flow", OFF), ("Require secret for Refresh Token Flow", OFF),
                                            ("Enforce Refresh Token IP Allowlist (if you see it)", OFF), "Leave all other options as they are."], None, []),
    ("Save, then set the policies", ["Click Create. Then open the Policies tab, click Edit, and set:", ("Permitted Users", "All users can self-authorize"), ("IP Relaxation", "Relax IP restrictions"),
                                     ("Refresh Token Policy", "Leave as it is"), "Click Save."], None, ["Wait 2 to 10 minutes. A new app does not work right away. If the login fails at first, try again a little later."]),
    ("Copy your Consumer Key", ["Open the Settings tab, then OAuth Settings, and click \"Consumer Key and Secret\". Salesforce sends a code to your email. Enter it, then copy the Consumer Key. It is a long text that usually starts with 3MVG.",
                                "You don't need the Consumer Secret. Never share it, and don't paste it here."], None, []),
    ("Connect", ["Close this guide, paste the Consumer Key, choose your org type and click \"Log in with Salesforce\". Your browser opens. Log in there and click Allow."], None, []),
]
HELP_PAGE = "https://help.salesforce.com/s/articleView?id=xcloud.configure_external_client_app_oauth_settings.htm&type=5"


class SetupGuide(Dialog):
    def __init__(self, app):
        super().__init__(app, "Setup guide", 720, 700)
        self.body.rowconfigure(2, weight=1)
        Text(self.body, "Setup guide", 20, True, T.TEXT).grid(sticky="ew")
        Text(self.body, "You do this once for each Salesforce org. It takes about 10 minutes.", 14).grid(sticky="ew", pady=(4, 12))
        page = Scroll(self.body, T.CARD)
        page.grid(row=2, column=0, sticky="nsew")
        page.columnconfigure(1, weight=1)
        for n, (title, lines, copy, notes) in enumerate(GUIDE):
            ctk.CTkLabel(page, text=str(n + 1), font=T.font(14, True), text_color=T.ON_DIM, fg_color=T.ACCENT_DIM, corner_radius=14, width=28, height=28).grid(row=n, column=0, sticky="n", padx=(0, 14), pady=(4, 0))
            step = ctk.CTkFrame(page, fg_color="transparent")
            step.grid(row=n, column=1, sticky="ew", pady=(4, 22), padx=(0, 8))
            step.columnconfigure(0, weight=1)
            Text(step, title, 16, True, T.TEXT).grid(sticky="ew")
            for line in lines:
                if isinstance(line, tuple):
                    self._setting(step, *line).grid(sticky="ew", pady=(6, 0))
                else:
                    Text(step, line, 14).grid(sticky="ew", pady=(6, 0))
            if copy:
                self._copy_line(step, copy).grid(sticky="ew", pady=(8, 0))
            for note in notes:
                box = ctk.CTkFrame(step, fg_color=T.CARD_ALT, corner_radius=8)
                box.columnconfigure(0, weight=1)
                box.grid(sticky="ew", pady=(10, 0))
                Text(box, note, 13).grid(sticky="ew", padx=12, pady=9)
        Text(page, "Where is my data kept? The Consumer Key is saved on this computer. Your login is only kept while the app is open, and your password never reaches the app.", 13, color=T.TEXT_3).grid(
            row=99, column=0, columnspan=2, sticky="ew", padx=(0, 8), pady=(0, 8))
        buttons = ctk.CTkFrame(self.body, fg_color="transparent")
        buttons.grid(row=3, column=0, sticky="ew", pady=(14, 0))
        buttons.columnconfigure(0, weight=1)
        Button(buttons, "Salesforce help page", lambda: webbrowser.open(HELP_PAGE), "link").grid(row=0, column=0, sticky="w")
        Button(buttons, "Close the guide", self.close, "primary").grid(row=0, column=1)
        self.open()

    def _setting(self, parent, name, value):
        line = ctk.CTkFrame(parent, fg_color=T.INPUT, corner_radius=8)
        line.columnconfigure(0, weight=3, uniform="setting")
        line.columnconfigure(1, weight=2, uniform="setting")
        Text(line, name, 13, True, T.TEXT).grid(row=0, column=0, sticky="ew", padx=12, pady=8)
        tone = {ON: T.TONES["good"][1], OFF: T.TONES["bad"][1]}.get(value, T.TEXT_2)
        Text(line, value, 13, value in (ON, OFF), tone).grid(row=0, column=1, sticky="ew", padx=(0, 12), pady=8)
        return line

    def _copy_line(self, parent, text):
        line = ctk.CTkFrame(parent, fg_color=T.INPUT, corner_radius=8, border_width=1, border_color=T.CONTROL)
        line.columnconfigure(0, weight=1)
        ctk.CTkLabel(line, text=text, font=T.font(14, mono=True), text_color=T.TEXT, anchor="w").grid(row=0, column=0, sticky="ew", padx=12, pady=6)

        def copy():
            self.clipboard_clear()
            self.clipboard_append(text)
            button.configure(text="Copied")
            self.after(1800, lambda: button.winfo_exists() and button.configure(text="Copy"))
        button = Button(line, "Copy", copy, small=True, width=80)
        button.grid(row=0, column=1, padx=6, pady=6)
        return line
