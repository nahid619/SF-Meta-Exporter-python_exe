"""Compare Orgs."""

import re
import threading

import customtkinter as ctk

from ...core.client import Client
from ...core.job import result
from ...core.util import count
from ...tools.compare import compare_orgs, save_compare
from .. import theme as T
from ..login import LoginForm
from ..widgets import Button, Card, Check, Empty, Note, ObjectPicker, Search, Select, Table, Tabs, Text, row
from .base import Page

NO_FIELDS = re.compile(r"__(share|history|feed|changeevent)$|(Share|History|Feed|ChangeEvent)$")


class ComparePage(Page):
    tool, layout = "compare", "fill"

    def build(self):
        self.second, self.data, self.words = None, None, ""
        self.orgs = self.add(ctk.CTkFrame(self.area, fg_color="transparent"))
        self.orgs.columnconfigure((0, 1), weight=1, uniform="org")
        self._org_card(self.orgs, "First org", self.app.login).grid(row=0, column=0, sticky="new", padx=(0, 7))
        self.holder = ctk.CTkFrame(self.orgs, fg_color="transparent")
        self.holder.columnconfigure(0, weight=1)
        self.holder.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        self.work = self.add(self.panel(), gap=10)

        self.choose = self.add(ctk.CTkFrame(self.area, fg_color="transparent"), grow=True, gap=4)
        self.choose.columnconfigure(0, weight=9, uniform="two")
        self.choose.columnconfigure(1, weight=11, uniform="two")
        self.choose.rowconfigure(0, weight=1)
        self.picker = ObjectPicker(self.choose, self.app, "Choose objects", changed=self._check)
        self.picker.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        card = Card(self.choose, "What to compare", "Fields and record types are always compared.")
        card.grid(row=0, column=1, sticky="new")
        self.picklists = card.add(Check(card.body, "Picklist values", value=True))
        self.automation = card.add(Check(card.body, "Validation rules, triggers and flows", "Slower when an object has many rules", True))
        self.go = card.add(Button(card.body, "Compare", self.start, "primary"), gap=14)
        self.go.grid(sticky="w")

        card = self.result = self.add(Card(self.area, "Differences"), grow=True, gap=0)
        self.back = card.action(Button(card.actions, "Choose other objects", self._again, small=True))
        self.save = card.action(Button(card.actions, "Save as Excel", self._save, small=True, picture="down"))
        self.tab_holder = card.add(ctk.CTkFrame(card.body, fg_color="transparent"))
        line = card.add(row(card.body, lambda p: Select(p, [("", "All types")], lambda v: self._fill(), width=210)))
        self.kind = line.parts[0]
        self.search = Search(line, "Search by object or name", self._search)
        self.search.grid(row=0, column=1, sticky="ew")
        line.columnconfigure(1, weight=1)
        self.table = card.add(Table(card.body, height=5), grow=True)
        self.empty = Empty(card.body, "Nothing found")
        self._second_card()

    def _org_card(self, parent, title, login, action=None):
        card = Card(parent, title)
        if action:
            card.action(Button(card.actions, *action, small=True))
        box = card.add(ctk.CTkFrame(card.body, fg_color="transparent"))
        label, color, _ = T.ORG[login.org["kind"]]
        ctk.CTkLabel(box, text=label, font=T.font(12, True), text_color="#ffffff", fg_color=color, corner_radius=5, height=27).grid(row=0, column=0, rowspan=2, padx=(0, 12))
        Text(box, login.title, 14, True, T.TEXT, wrap=False).grid(row=0, column=1, sticky="w")
        Text(box, login.host, 12, color=T.TEXT_3, wrap=False).grid(row=1, column=1, sticky="w")
        return card

    def _second_card(self):
        for w in self.holder.winfo_children():
            w.destroy()
        same = self.second and self.second.instance_url == self.app.login.instance_url
        if self.second:
            self._org_card(self.holder, "Second org", self.second, ("Log out of this org", self._leave)).grid(sticky="ew")
            if same:
                Note(self.holder, "This is the same org as the first one. Log out here and log in to another org.", "warn").grid(sticky="ew", pady=(10, 0))
        else:
            card = Card(self.holder, "Second org", "Often the same Consumer Key works for both orgs. If not, set up the app in the second org too, as in the setup guide.")
            card.add(LoginForm(card.body, self.app, self._logged_in, slot="_b"))
            card.grid(sticky="ew")
        self._stage(bool(self.second) and not same)

    def _stage(self, ready):
        self.choose.grid() if ready and not self.data else self.choose.grid_remove()
        self.result.grid() if ready and self.data else self.result.grid_remove()
        self._check()

    def _logged_in(self, login):
        self.second = login
        self._second_card()

    def _leave(self):
        if not self.work.running:
            threading.Thread(target=self.second.log_out, daemon=True).start()
            self.second = self.data = None
            self.work.clear()
            self._second_card()

    def _objects(self):
        """Objects like AccountHistory have no settings to compare."""
        return [n for n in self.picker.selected if not NO_FIELDS.search(n)]

    def _check(self, *_):
        if hasattr(self, "go"):
            n = len(self._objects())
            self.go.configure(text=f"Compare {count(n, 'object')}" if n else "Choose objects first")
            self.go.enable(n > 0 and not self.work.running)
            self.picker.enable(not self.work.running)

    def start(self):
        objects, second = self._objects(), Client(self.second)
        picklists, rules = self.picklists.get(), self.automation.get()

        def done(answer):
            names = [self.app.login.title, self.second.title]
            if names[0] == names[1]:
                names = [self.app.login.host, self.second.host]
            self.data = {**answer, "names": names}
            if answer["problems"]:
                self.work.tell(result("warn", "Some parts could not be compared", notes=[". ".join(answer["problems"][:8]) + "."]))
            self._show()

        def failed(answer):
            if self.second.ended:
                self.second = None
                self._second_card()
            self._check()
        self.work.run(lambda job: compare_orgs(job, objects, second, picklists, rules), done=done, failed=failed, quiet=True, slim=True, title="Comparing")
        self._check()

    def _show(self):
        rows, names = self.data["rows"], self.data["names"]
        total = lambda s: sum(1 for r in rows if r["state"] == s)
        self.result.title.configure(text=f"{count(len(rows), 'difference')} found" if rows else "No differences found")
        self.result.tell(f"{count(len(self.data['same']), 'object is', 'objects are')} the same." if self.data["same"] else "")
        for w in self.tab_holder.winfo_children():
            w.destroy()
        short = lambda n: n if len(n) < 26 else n[:24] + "…"
        self.state = Tabs(self.tab_holder, [("all", f"All ({len(rows):,})"), ("onlyA", f"Only in {short(names[0])} ({total('onlyA'):,})"), ("onlyB", f"Only in {short(names[1])} ({total('onlyB'):,})"),
                                            ("different", f"Different ({total('different'):,})")], lambda v: self._fill())
        self.state.grid(sticky="w")
        self.kind.fill([("", "All types")] + sorted({r["kind"] for r in rows}))
        self._stage(True)
        self._fill()

    def _search(self, words):
        self.words = words
        self._fill()

    def _fill(self):
        if not self.data:
            return
        self.visible = [r for r in self.data["rows"] if self.state.value in ("all", r["state"]) and (not self.kind.value or r["kind"] == self.kind.value) and self.words in f"{r['object']} {r['name']}".lower()]
        self.save.enable(bool(self.visible))
        if self.visible:
            self.empty.grid_remove()
            self.table.grid()
            gone = lambda r, side: r[side] or ("Not there" if r["state"] == ("onlyB" if side == "a" else "onlyA") else "(empty)")
            self.table.fill(["Object", "Type", "Name", "What", *self.data["names"]], [[r["object"], r["kind"], r["name"], r["what"] or "Exists", gone(r, "a"), gone(r, "b")] for r in self.visible])
        else:
            self.table.grid_remove()
            self.empty.grid(row=20, column=0)

    def _again(self):
        self.data = None
        self._stage(True)

    def _save(self):
        path, rows, names = self.app.ask_save("org_compare", "xlsx"), self.visible, self.data["names"]
        if path:
            self.work.run(lambda job: result("good", "Saved", [("Differences", len(rows))], files=[save_compare(path, rows, *names)]), slim=True, title="Saving")
