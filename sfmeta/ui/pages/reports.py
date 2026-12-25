"""Reports: a tree of folders on the left, the file on the right."""

import customtkinter as ctk

from ...tools.reports import FORMATS, export_reports, list_reports
from .. import theme as T
from ..widgets import Button, Card, Check, Choice, Empty, Note, Search, Select, Text, Tree, box_picture, collapse, field, row
from .base import Page


class ReportsPage(Page):
    tool = "reports"

    def build(self):
        self.reports, self.chosen, self.words, self.groups, self.folder_ids = None, set(), "", {}, {}
        card = self.card = Card(self.left, "1. Choose reports")
        card.grid(row=0, column=0, sticky="nsew")
        self.number = card.action(Text(card.actions, "None chosen", 13, True, T.LINK, wrap=False))
        self.reload = card.action(Button(card.actions, "", self.load, small=True, picture="refresh", width=34))
        self.search = card.add(Search(card.body, "Search folders and reports", self._search))
        line = card.add(row(card.body, lambda p: Button(p, "Add all shown", self._all, small=True), lambda p: Button(p, "Clear", self._clear, small=True), lambda p: Button(p, "Open all folders", self._open_all, small=True)))
        self.add_all, self.clear_all, self.open_all = line.parts
        self.tree = card.add(Tree(card.body, columns=("kind",), show="tree headings"), grow=True)
        self.view, s = self.tree.view, T.scale(self)
        self.view.heading("#0", text="Folder and report", anchor="w")
        self.view.heading("kind", text="Type", anchor="w")
        self.view.column("#0", width=round(300 * s), minwidth=round(160 * s))
        self.view.column("kind", width=round(90 * s), minwidth=round(70 * s), stretch=False)
        self.view.bind("<ButtonRelease-1>", self._click)
        self.view.bind("<space>", lambda e: (self._toggle(self.view.focus()), "break")[1])
        self.view.bind("<<TreeviewOpen>>", self._opened)
        self.empty = Empty(card.body, "Loading your reports…")

        card = self.add(Card(self.area, "2. Choose the file"))
        self.format = card.add(Choice(card.body, "Format", [("csv", "CSV", "Plain rows, good for other programs"), ("xlsx", "Excel", "Looks like the export from Salesforce")], self.app.settings.get("reports_format", "csv"), self._format))
        self.folders = card.add(Check(card.body, "Keep the folders", "The ZIP gets the same folders as Salesforce", self.app.settings.get("reports_folders", False)))
        speed = card.add(field(card.body, "Reports at the same time", lambda p: Select(p, [(n, str(n)) for n in (1, 2, 4, 6)], width=100)))
        speed.part.grid(sticky="w")
        self.speed = speed.part
        self.speed_note = card.add(Text(card.body, "", 13, color=T.TEXT_3), gap=4)
        self.joined = card.add(ctk.CTkFrame(card.body, fg_color="transparent", height=0), gap=0)
        self.joined.columnconfigure(0, weight=1)
        self.go = card.add(Button(card.body, "Export reports", self.start, "primary"), gap=14)
        self.go.grid(sticky="w")
        self.hint = card.add(Text(card.body, "Choose at least one report first.", 13, color=T.TEXT_3), gap=6)
        self.work = self.add(self.panel(stop_note="Stopping. The finished reports are saved."))
        self.app.bind("<<Theme>>", lambda e: self._paint(), add="+")
        self.app.bind("<F5>", lambda e: self._here() and self.load(), add="+")
        self.app.bind("<Control-e>", lambda e: self._here() and self.start(), add="+")
        self.app.bind("<Escape>", lambda e: self._here() and self.work.stop(), add="+")
        self._format(self.format.get())
        self.load()

    def _here(self):
        return self.app.page is self and self.winfo_exists()

    # ── The tree ─────────────────────────────────────────────────────────────

    def load(self):
        if self.work.running if hasattr(self, "work") else False:
            return
        self.reports = None
        self._fill()
        self.empty.title.configure(text="Loading your reports…")
        client = self.app.client

        def done(found, problem):
            if not self.winfo_exists():
                return
            if problem:
                self.empty.title.configure(text=f"The reports could not be loaded: {problem}")
                return
            self.reports = {r["id"]: r for r in found}
            self.chosen &= set(self.reports)
            self._fill()
        self.app.later(lambda: list_reports(client), done)

    def _search(self, words):
        self.words = words
        self._fill()

    def _visible(self):
        w = self.words
        return [r for r in (self.reports or {}).values() if w in r["name"].lower() or w in r["folder"].lower() or w in r["api"].lower()]

    def _fill(self):
        """Folders first. The reports of a folder are drawn when it is opened, so 20,000 reports stay fast."""
        self.view.delete(*self.view.get_children())
        self.groups = {}
        for r in self._visible():
            self.groups.setdefault(r["folder"], []).append(r)
        self.folder_ids = {}
        few = sum(map(len, self.groups.values())) <= 60 or (self.words and len(self.groups) <= 15)
        for n, (folder, reports) in enumerate(self.groups.items()):
            iid = f"folder{n}"
            self.folder_ids[iid] = folder
            self.view.insert("", "end", iid=iid, text=f" {folder} ({len(reports):,})", image=box_picture(self, self._folder_state(folder)))
            self.view.insert(iid, "end", iid=f"{iid}-wait", text="…")
            if few:
                self._add_reports(iid)
                self.view.item(iid, open=True)
        if self.groups:
            self.empty.grid_remove()
            self.tree.grid()
        else:
            self.tree.grid_remove()
            self.empty.title.configure(text="No report found" if self.reports else "There are no reports that you can see")
            self.empty.grid(row=self.card.rows, column=0)
        self._count()

    def _add_reports(self, iid):
        if self.view.exists(f"{iid}-wait"):
            self.view.delete(f"{iid}-wait")
            for r in self.groups[self.folder_ids[iid]]:
                self.view.insert(iid, "end", iid=r["id"], text=" " + r["name"], values=(FORMATS.get(r["format"], r["format"]),), image=box_picture(self, "on" if r["id"] in self.chosen else "off"))

    def _opened(self, event=None):
        iid = self.view.focus()
        if iid in self.folder_ids:
            self._add_reports(iid)

    def _open_all(self):
        for iid in self.folder_ids:
            self._add_reports(iid)
            self.view.item(iid, open=True)

    def _folder_state(self, folder):
        ids = [r["id"] for r in self.groups[folder]]
        n = sum(1 for i in ids if i in self.chosen)
        return "off" if not n else "on" if n == len(ids) else "some"

    def _click(self, event):
        # the small arrow only opens and closes a folder
        if self.view.identify_region(event.x, event.y) in ("tree", "cell") and "indicator" not in self.view.identify_element(event.x, event.y):
            self._toggle(self.view.identify_row(event.y))

    def _toggle(self, iid):
        if not iid or self.work.running or iid.endswith("-wait"):
            return
        if iid in self.folder_ids:
            folder = self.folder_ids[iid]
            ids = {r["id"] for r in self.groups[folder]}
            self.chosen = self.chosen - ids if self._folder_state(folder) == "on" else self.chosen | ids
        else:
            self.chosen ^= {iid}
        self._paint()

    def _paint(self):
        if not self.winfo_exists():
            return
        for iid, folder in self.folder_ids.items():
            self.view.item(iid, image=box_picture(self, self._folder_state(folder)))
            for child in self.view.get_children(iid):
                if not child.endswith("-wait"):
                    self.view.item(child, image=box_picture(self, "on" if child in self.chosen else "off"))
        self._count()

    def _all(self):
        self.chosen |= {r["id"] for r in self._visible()}
        self._paint()

    def _clear(self):
        self.chosen.clear()
        self._paint()

    # ── The export ───────────────────────────────────────────────────────────

    def _format(self, value):
        excel = value == "xlsx"
        self.speed.choose(1 if excel else 4)
        self.speed_note.configure(text="Salesforce asks to export large Excel reports one at a time." if excel else "")
        self._count()

    def _count(self):
        if not hasattr(self, "work"):
            return
        n, busy = len(self.chosen), self.work.running
        self.number.configure(text=f"{n:,} chosen" if n else "None chosen")
        self.add_all.configure(text=f"Add all {len(self._visible()):,} shown")
        self.add_all.enable(bool(self.groups) and not busy)
        self.clear_all.enable(n > 0 and not busy)
        self.go.configure(text=f"Export {n:,} {'report' if n == 1 else 'reports'}" if n else "Export reports")
        self.go.enable(n > 0 and not busy)
        self.hint.grid_remove() if n else self.hint.grid()
        for part in (self.format, self.folders, self.speed, self.reload):
            part.enable(not busy) if hasattr(part, "enable") else None
        for w in self.joined.winfo_children():
            w.destroy()
        joined = self.format.get() == "csv" and any(self.reports[i]["format"] == "MultiBlock" for i in self.chosen if i in (self.reports or {}))
        if joined:
            Note(self.joined, "Joined reports are only possible as Excel. The ZIP gets an Excel file for them.").grid(sticky="ew", pady=(10, 0))
        else:
            collapse(self.joined)

    def start(self):
        if not self.chosen or self.work.running:
            return
        reports = [r for r in self.reports.values() if r["id"] in self.chosen]
        kind, folders, at_once = self.format.get(), self.folders.get(), self.speed.value
        path = self.app.ask_save("salesforce_reports", "zip")
        if path:
            self.app.settings.set(reports_format=kind, reports_folders=folders)
            self.work.run(lambda job: export_reports(job, path, reports, kind, at_once, folders), done=lambda a: self._count(), failed=lambda a: self._count())
            self._count()
