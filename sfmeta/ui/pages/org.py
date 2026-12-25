"""Automation List, Org Health and Setup Changes."""

import customtkinter as ctk

from ...core.job import result
from ...core.util import count
from ...tools import audit, automation, health
from .. import theme as T
from ..icons import icon
from ..widgets import Button, Card, Empty, Note, Search, Select, Table, Text, collapse, row
from .base import Page


class ListPage(Page):
    """Loads a list once, then you search and filter it here. The export has the lines that are shown."""
    layout = "fill"
    file_name, headers = "", []

    def build(self):
        self.items, self.words, self.filters = None, "", {}
        self.start_card = self.add(self.first_card())
        self.work = self.add(self.panel(), gap=0)
        self.notes = self.add(ctk.CTkFrame(self.area, fg_color="transparent", height=0), gap=0)
        self.notes.columnconfigure(0, weight=1)
        card = self.card = self.add(Card(self.area, " "), grow=True, gap=0)
        self.reload = card.action(Button(card.actions, "Reload", self.load, small=True, picture="refresh"))
        self.save = card.action(Button(card.actions, "Save as Excel", self._save, small=True, picture="down"))
        line = card.add(ctk.CTkFrame(card.body, fg_color="transparent"))
        line.columnconfigure(0, weight=1)
        self.search = Search(line, "Search", self._search)
        self.search.grid(row=0, column=0, sticky="ew")
        for i, (key, text) in enumerate(self.filter_names(), 1):
            self.filters[key] = Select(line, [("", text)], lambda v: self.fill(), width=190)
            self.filters[key].grid(row=0, column=i, padx=(10, 0))
        self.table = card.add(Table(card.body, height=5), grow=True)
        self.empty = Empty(card.body, "Nothing found")
        self.hint = card.add(Text(card.body, "", 13, color=T.TEXT_3), gap=6)
        card.grid_remove()

    def _search(self, words):
        self.words = words
        self.fill()

    def loaded(self, answer):
        self.start_card.grid_remove() if self.hides_start else None
        for key, text in self.filter_names():
            self.filters[key].fill([("", text)] + self.filter_values(key))
        self.card.grid()
        self.fill()

    def load(self):
        self.work.run(self.ask(), done=self.loaded, failed=lambda a: self.reload.enable(True), quiet=True, slim=True, title="Loading")
        self.reload.enable(False)

    def fill(self):
        if self.items is None:
            return
        self.reload.enable(True)
        self.shown_items = [i for i in self.items if self.fits(i) and self.words in self.search_text(i).lower()]
        self.card.title.configure(text=count(len(self.shown_items), self.word))
        self.save.enable(bool(self.shown_items))
        if self.shown_items:
            self.empty.grid_remove()
            self.table.grid()
            self.table.fill(self.headers, self.lines(self.shown_items), self.color)
        else:
            self.table.grid_remove()
            self.empty.grid(row=20, column=0)

    color = None

    def _save(self):
        path, items, org = self.app.ask_save(self.file_name, "xlsx"), self.shown_items, self.app.login.title
        if path:
            self.work.run(lambda job: result("good", "Saved", [("Lines", len(items))], files=[self.write(path, items, org)]), slim=True, title="Saving")


class AutomationPage(ListPage):
    tool, file_name, word, hides_start = "automation", "automation_list", "item", True
    headers = automation.HEADERS[:5]

    def first_card(self):
        card = Card(self.area, "Load the list", "This only reads. It can take a minute in a large org.")
        card.add(Button(card.body, "Show my automation", self.load, "primary")).grid(sticky="w")
        return card

    def filter_names(self):
        return [("object", "All objects"), ("type", "All types"), ("state", "On and off")]

    def filter_values(self, key):
        return ["On", "Off", "Unknown"] if key == "state" else sorted({i[key] for i in self.items if i[key]}, key=str.lower)

    def ask(self):
        self.start_card.grid_remove()
        return automation.list_automation

    def loaded(self, answer):
        self.items, problems = answer
        for w in self.notes.winfo_children():
            w.destroy()
        for p in problems:
            Note(self.notes, p, "warn").grid(sticky="ew", pady=(0, 10))
        old = sum(1 for i in self.items if i["old"] and i["active"])
        if old:
            Note(self.notes, "Workflow rules and Process Builder still run, but Salesforce ended their support in December 2025. Move them to flows.", "warn", f"{count(old, 'active item')} of an old kind").grid(sticky="ew", pady=(0, 12))
        elif not problems:
            collapse(self.notes)
        super().loaded(answer)

    def fits(self, i):
        f = {k: s.value for k, s in self.filters.items()}
        return (not f["object"] or i["object"] == f["object"]) and (not f["type"] or i["type"] == f["type"]) and (not f["state"] or automation.state_text(i["active"]) == f["state"])

    def search_text(self, i):
        return f"{i['name']} {i['object']}"

    def lines(self, items):
        self.hint.configure(text="The order of the lines is the order in which Salesforce runs them when a record is saved." if self.filters["object"].value else "Choose an object to see the order in which Salesforce runs its automation.")
        return [r[:5] for r in automation.table(items)]

    def color(self, r):
        return "" if r[3] == "On" else "dim" if r[3] == "Off" else "warn"

    write = staticmethod(automation.save_automation)


class ChangesPage(ListPage):
    tool, file_name, word, hides_start = "changes", "setup_changes", "change", False
    headers = ["Date", "Who", "Part of Setup", "What changed"]
    DAYS = [(1, "Last 24 hours"), (7, "Last 7 days"), (30, "Last 30 days"), (90, "Last 90 days"), (180, "Everything (180 days)")]

    def first_card(self):
        card = Card(self.area, "Which time?")
        line = card.add(row(card.body, lambda p: Select(p, self.DAYS, value=30, width=220), lambda p: Button(p, "Show changes", self.load, "primary")))
        self.days = line.parts[0]
        return card

    def filter_names(self):
        return [("who", "Everybody"), ("section", "All parts of Setup")]

    def filter_values(self, key):
        return sorted({i[key] for i in self.items}, key=str.lower)

    def ask(self):
        days = self.days.value
        return lambda job: audit.load_changes(job, days)

    def loaded(self, answer):
        self.items, cut = answer
        self.hint.configure(text="There are more changes than this page can load. Choose a shorter time to see all of them." if cut else "")
        super().loaded(answer)

    def fits(self, i):
        return (not self.filters["who"].value or i["who"] == self.filters["who"].value) and (not self.filters["section"].value or i["section"] == self.filters["section"].value)

    def search_text(self, i):
        return f"{i['what']} {i['who']}"

    def lines(self, items):
        return [[i["date"], f"{i['who']} (login as: {i['by']})" if i["by"] else i["who"], i["section"], i["what"]] for i in items]

    write = staticmethod(audit.save_changes)


class HealthPage(Page):
    tool, layout = "health", "stack"

    def build(self):
        self.checks, self.apex = [], None
        card = self.add(Card(self.area, "Check my org", "Old versions, test coverage, triggers, old automation and limits."))
        self.save = card.action(Button(card.actions, "Save as Excel", self._save, small=True, picture="down"))
        self.save.enable(False)
        self.go = card.add(Button(card.body, "Start the check", self._check, "primary"))
        self.go.grid(sticky="w")
        self.work = self.add(self.panel(), gap=10)
        self.results = self.add(ctk.CTkFrame(self.area, fg_color="transparent", height=0), gap=0)
        self.results.columnconfigure(0, weight=1)
        new = float(self.app.login.api_version) >= 68
        card = self.add(Card(self.area, "Find broken Apex", "Salesforce compiles the classes and triggers that it marked as not valid and says which ones have errors. This can take some minutes. You need the \"Author Apex\" permission." if new
                             else f"Your org uses API {self.app.login.api_version}. This check needs 68.0 or newer."))
        self.compile = card.add(Button(card.body, "Compile now", self._apex))
        self.compile.grid(sticky="w")
        self.compile.enable(new)
        self.compiling = self.add(self.panel(), gap=10)
        self.apex_result = self.add(ctk.CTkFrame(self.area, fg_color="transparent", height=0), gap=0)
        self.apex_result.columnconfigure(0, weight=1)

    def _check(self):
        self.go.enable(False)
        self.checks = []
        self._show(self.results, [])
        self.work.run(health.check_health, done=self._done, failed=lambda a: self.go.enable(True), show=lambda found: self._show(self.results, found), quiet=True, title="Checking")

    def _done(self, checks):
        self.checks = checks
        self._show(self.results, checks)
        self.go.configure(text="Check again")
        self.go.enable(True)
        self.save.enable(True)

    def _apex(self):
        self.compile.enable(False)

        def done(answer):
            self.apex = answer
            self._show(self.apex_result, [answer])
            self.compile.enable(True)
            self.save.enable(True)
        self.compiling.run(health.check_broken_apex, done=done, failed=lambda a: self.compile.enable(True), quiet=True, title="Compiling")

    def _show(self, holder, checks):
        old = holder.winfo_children()
        for i, c in enumerate(checks):
            if i >= len(old):
                self._card(holder, c).grid(row=i, column=0, sticky="ew", pady=(0, 10))
        if not checks:
            for w in old:
                w.destroy()
            collapse(holder)

    def _card(self, parent, c):
        line, color, behind = T.TONES[c["tone"]]
        box = ctk.CTkFrame(parent, fg_color=T.CARD, corner_radius=12, border_width=1, border_color=line)
        box.columnconfigure(1, weight=1)
        ctk.CTkLabel(box, text="", image=icon({"good": "check", "info": "info"}.get(c["tone"], "warn"), color, 24), width=26).grid(row=0, column=0, padx=(18, 14), pady=(14, 0), sticky="n")
        Text(box, c["title"], 16, True, T.TEXT, wrap=False).grid(row=0, column=1, sticky="w", pady=(14, 0))
        ctk.CTkLabel(box, text=health.TONES[c["tone"]], font=T.font(12, True), text_color=color, fg_color=behind, corner_radius=6, height=24).grid(row=0, column=2, padx=18, pady=(14, 0))
        Text(box, c["text"], 14).grid(row=1, column=1, columnspan=2, sticky="ew", padx=(0, 18), pady=(2, 14))
        if c["rows"]:
            holder = ctk.CTkFrame(box, fg_color="transparent", height=0)
            holder.columnconfigure(0, weight=1)

            def toggle():
                if holder.winfo_manager():
                    holder.grid_remove()
                else:
                    if not holder.winfo_children():
                        table = Table(holder, height=min(10, len(c["rows"])))
                        table.grid(sticky="ew")
                        table.fill(c["headers"], c["rows"])
                    holder.grid(row=3, column=1, columnspan=2, sticky="ew", padx=(0, 18), pady=(0, 14))
                button.configure(text=("Hide the list" if holder.winfo_manager() else "Show the list") + f" ({len(c['rows']):,})")
            button = Button(box, f"Show the list ({len(c['rows']):,})", toggle, "link", small=True)
            button.grid(row=2, column=1, sticky="w", pady=(0, 10))
        return box

    def _save(self):
        path, results, org = self.app.ask_save("org_health", "xlsx"), self.checks + ([self.apex] if self.apex else []), self.app.login.title
        if path:
            self.work.run(lambda job: result("good", "Saved", files=[health.save_health(path, results, org)]), slim=True, title="Saving")
