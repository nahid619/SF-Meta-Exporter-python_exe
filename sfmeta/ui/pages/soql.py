"""SOQL Runner: an editor with colors and field names, and a table for the result."""

import re
import time
import tkinter as tk

import customtkinter as ctk

from ...core.util import count
from ...tools.soql import format_soql, main_object, run_query, save_rows
from .. import theme as T
from ..dialogs import PickDialog
from ..widgets import Button, Card, Check, Empty, Search, Select, Table, Text, Tree, empty
from .base import Page

SAMPLES = [
    ("Accounts", "SELECT Id, Name, AccountNumber, Industry, AnnualRevenue, Owner.Name\nFROM Account\nLIMIT 50"),
    ("Open opportunities", "SELECT Id, Name, Account.Name, Amount, CloseDate, StageName\nFROM Opportunity\nWHERE IsClosed = false\nORDER BY CloseDate ASC\nLIMIT 100"),
    ("Active users", "SELECT Id, Name, Email, Username, Profile.Name, LastLoginDate\nFROM User\nWHERE IsActive = true\nORDER BY LastLoginDate DESC NULLS LAST\nLIMIT 50"),
    ("Recent cases", "SELECT Id, CaseNumber, Subject, Status, Priority, Account.Name, CreatedDate\nFROM Case\nWHERE CreatedDate = LAST_90_DAYS\nORDER BY CreatedDate DESC\nLIMIT 100"),
    ("Accounts per industry", "SELECT Industry, COUNT(Id) total\nFROM Account\nGROUP BY Industry\nORDER BY COUNT(Id) DESC"),
    ("Custom objects", "SELECT QualifiedApiName, Label\nFROM EntityDefinition\nWHERE IsCustomizable = true AND QualifiedApiName LIKE '%\\_\\_c'\nORDER BY QualifiedApiName\nLIMIT 200"),
]
FIRST = "SELECT Id, Name, CreatedDate\nFROM Account\nLIMIT 10"
WORDS = r"\b(SELECT|FROM|WHERE|AND|OR|NOT|IN|LIKE|INCLUDES|EXCLUDES|ORDER BY|GROUP BY|HAVING|LIMIT|OFFSET|ASC|DESC|NULLS|FIRST|LAST|USING SCOPE|TYPEOF|WHEN|THEN|ELSE|END|WITH|FOR|VIEW|UPDATE)\b"


def app_height(app):
    return app.winfo_height() / T.scale(app)


class SoqlPage(Page):
    tool, layout = "soql", "fill"

    def build(self):
        self.object, self.fields, self.answer = None, [], None
        self.area.columnconfigure(0, weight=1)
        card = self.add(Card(self.area, "Query"))
        self.samples = card.action(Select(card.actions, [("", "Examples")] + [(q, n) for n, q in SAMPLES], self._sample, width=170))
        self.history = card.action(Select(card.actions, [("", "History")], self._sample, width=170))
        self._fill_history()
        card.action(Button(card.actions, "Objects", self._objects, small=True)).configure(height=38)
        card.action(Button(card.actions, "Format", self._format, small=True)).configure(height=38)

        middle = card.add(ctk.CTkFrame(card.body, fg_color="transparent"))
        middle.columnconfigure(0, weight=3, uniform="q")
        middle.columnconfigure(1, weight=2, uniform="q")
        holder = ctk.CTkFrame(middle, fg_color=T.INPUT, corner_radius=8, border_width=1, border_color=T.CONTROL)
        holder.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        holder.columnconfigure(0, weight=1)
        holder.rowconfigure(0, weight=1)
        small = app_height(self.app) < 780
        self.editor = tk.Text(holder, height=6 if small else 9, width=20, wrap="word", undo=True, borderwidth=0, highlightthickness=0, padx=12, pady=10)
        self.editor.grid(row=0, column=0, sticky="nsew", padx=3, pady=3)
        bar = ctk.CTkScrollbar(holder, command=self.editor.yview, width=14, height=40, fg_color="transparent", button_color=T.BORDER_HI)
        bar.grid(row=0, column=1, sticky="ns", padx=(0, 2), pady=4)
        self.editor.configure(yscrollcommand=bar.set)
        self.editor.insert("1.0", self.app.settings.get("soql", FIRST))
        self.editor.bind("<Control-Return>", lambda e: (self.start(), "break")[1])
        self.editor.bind("<Control-space>", lambda e: (self._suggest(), "break")[1])
        self.editor.bind("<KeyRelease>", self._typed)

        side = ctk.CTkFrame(middle, fg_color="transparent")
        side.grid(row=0, column=1, sticky="nsew")
        side.columnconfigure(0, weight=1)
        side.rowconfigure(1, weight=1)
        self.find = Search(side, "Fields", self._show_fields)
        self.find.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        self.names = Tree(side, columns=("label", "type"), show="tree headings", height=3 if small else 5)
        self.names.grid(row=1, column=0, sticky="nsew")
        view, s = self.names.view, T.scale(self)
        for c, text, width in (("#0", "Field", 150), ("label", "Label", 120), ("type", "Type", 80)):
            view.heading(c, text=text, anchor="w")
            view.column(c, width=round(width * s), minwidth=round(50 * s))
        view.bind("<Double-1>", self._insert)
        view.bind("<Return>", self._insert)

        line = card.add(ctk.CTkFrame(card.body, fg_color="transparent"))
        line.columnconfigure(4, weight=1)
        self.go = Button(line, "Run query", self.start, "primary", picture="play")
        self.go.grid(row=0, column=0)
        Button(line, "Clear", self._clear).grid(row=0, column=1, padx=(10, 0))
        self.tooling = Check(line, "Tooling API")
        self.tooling.grid(row=0, column=2, padx=(18, 0))
        self.says = Text(line, "Ctrl + Enter also runs it. Ctrl + Space shows fields. Double-click a field to add it.", 13, color=T.TEXT_3)
        self.says.grid(row=0, column=4, sticky="ew", padx=(16, 0))

        self.work = self.add(self.panel(stop_note="Stopping after this page."), gap=0)
        self.result = self.add(Card(self.area, "Result"), grow=True)
        self.filter = self.result.action(Search(self.result.actions, "Filter these rows", self._filter))
        self.save_buttons = [self.result.action(Button(self.result.actions, text, lambda k=k: self._save(k), small=True, picture="down")) for text, k in (("Save as CSV", "csv"), ("Save as Excel", "xlsx"))]
        self.table = self.result.add(Table(self.result.body, height=4), grow=True)
        self.empty = Empty(self.result.body, "No result yet", "Write a query, or take one of the examples.")
        self._no_rows("No result yet", "Write a query, or take one of the examples.")
        self.app.bind("<<Theme>>", lambda e: self.winfo_exists() and self._paint(), add="+")
        self._paint()
        self._load_fields()

    # ── Editor ───────────────────────────────────────────────────────────────

    def text(self):
        return self.editor.get("1.0", "end-1c")

    def _paint(self, event=None):
        """Colors for the words of SOQL."""
        e = self.editor
        e.configure(font=T.table_font(self, mono=True), bg=T.now(T.INPUT), fg=T.now(T.TEXT), insertbackground=T.now(T.TEXT), selectbackground=T.now(T.ACCENT_DIM), selectforeground=T.now(T.ON_DIM))
        for tag, color in (("word", T.HUES["Export"]), ("quote", T.TONES["good"][1]), ("number", T.HUES["Automation"])):
            e.tag_configure(tag, foreground=T.now(color))
            e.tag_remove(tag, "1.0", "end")
        text = self.text()
        quotes = [m.span() for m in re.finditer(r"'(?:[^'\\]|\\.)*'?", text)]
        for a, b in quotes:
            e.tag_add("quote", f"1.0+{a}c", f"1.0+{b}c")
        for tag, pattern in (("word", WORDS), ("number", r"\b\d[\d.:TZ-]*\b")):
            for m in re.finditer(pattern, text, re.I):
                if not any(a <= m.start() < b for a, b in quotes):
                    e.tag_add(tag, f"1.0+{m.start()}c", f"1.0+{m.end()}c")

    def _typed(self, event):
        self._paint()
        if main_object(self.text()) != self.object:
            self._load_fields()

    def _replace(self, text):
        self.editor.delete("1.0", "end")
        self.editor.insert("1.0", text)
        self._paint()
        self._load_fields()
        self.editor.focus_set()

    def _sample(self, query):
        self._replace(query) if query else None
        self.samples.choose("")
        self.history.choose("")

    def _fill_history(self):
        past = self.app.settings.get("soql_history", [])
        lines = {}
        for q in past:
            short = " ".join(q.split())
            short = short[:80] + ("…" if len(short) > 80 else "")
            while short in lines.values():
                short += " "
            lines[q] = short
        self.history.fill([("", f"History ({len(past)})" if past else "History")] + list(lines.items()))

    def _format(self):
        self._replace(format_soql(self.text()))

    def _clear(self):
        self._replace("")

    def _objects(self):
        """Choose an object: it takes the place of the one after FROM, or makes a new query."""
        def take(line):
            text, old = self.text(), main_object(self.text())
            if old:
                self._replace(re.sub(rf"(\bFROM\s+){old}\b(?![\s\S]*\bFROM\s+{old}\b)", lambda m: m[1] + line[0], text, count=1, flags=re.I))
            elif text.strip():
                self.editor.insert("insert", line[0])
                self._typed(None)
                self.editor.focus_set()
            else:
                self._replace(f"SELECT Id, Name\nFROM {line[0]}\nLIMIT 10")
        PickDialog(self.app, "Choose an object", ["API name", "Object"], [[o["name"], o["label"]] for o in self.app.objects or []], take)

    # ── Fields ───────────────────────────────────────────────────────────────

    def _load_fields(self):
        """The fields of the object after FROM."""
        self.object = name = main_object(self.text())
        self._describe(name, lambda fields: self.object == name and self._set_fields(name, fields))

    def _describe(self, name, done):
        known = {o["name"].lower(): o["name"] for o in self.app.objects or []}
        name = known.get((name or "").lower(), name if not known else None)
        if not name:
            return done([])
        client = self.app.client
        if name in client.describes:
            return done(client.describes[name]["fields"])
        self.app.later(lambda: client.describe(name)["fields"], lambda fields, problem: self.winfo_exists() and done(fields or []))

    def _set_fields(self, name, fields, prefix="", words=""):
        self.fields, self.prefix = sorted(fields, key=lambda f: f["name"].lower()), prefix
        self.find.box.configure(placeholder_text=f"Fields of {name}" if fields else "Fields (write FROM and an object)")
        if words or self.find.get():
            empty(self.find.box)
            if words:
                self.find.box.insert(0, words)
        self._show_fields(words)

    def _show_fields(self, words):
        view = self.names.view
        view.delete(*view.get_children())
        words = words.lower()
        first = [f for f in self.fields if f["name"].lower().startswith(words)] if words else self.fields
        more = [f for f in self.fields if words in f["name"].lower() or words in (f.get("label") or "").lower()] if words else []
        for f in first + [f for f in more if f not in first]:
            kind = f"{f['type']} → {f['relationshipName']}" if f["type"] == "reference" and f.get("relationshipName") else f["type"]
            view.insert("", "end", iid=f["name"], text=f["name"], values=(f.get("label") or "", kind))
        if words and view.get_children():
            top = view.get_children()[0]
            view.focus(top)
            view.selection_set(top)

    def _word(self):
        """What stands directly before the cursor, for example Owner.Na"""
        before = self.editor.get("1.0", "insert")
        return re.search(r"[\w.]*$", before)[0]

    def _suggest(self):
        """Show the fields that fit. Owner.Na looks into the object behind Owner."""
        path = self._word().split(".")

        def step(fields, ways, name):
            if not ways:
                self._set_fields(name, fields, ".".join(path[:-1]), path[-1])
                self.names.view.focus_set()
                return
            way = next((f for f in fields if (f.get("relationshipName") or "").lower() == ways[0].lower()), None)
            to = (way.get("referenceTo") or [None])[0] if way else None
            if to:
                self._describe(to, lambda more: step(more, ways[1:], to))
        name = main_object(self.text())
        self._describe(name, lambda fields: step(fields, path[:-1], name))

    def _insert(self, event=None):
        """Put the field at the cursor. A word that was started is completed."""
        if event is not None and event.type == tk.EventType.ButtonPress and not self.names.view.identify_row(event.y):
            return None
        name = self.names.view.focus()
        if name:
            started = self._word().split(".")[-1]
            if started and name.lower().startswith(started.lower()) and started.lower() != name.lower():
                self.editor.delete(f"insert-{len(started)}c", "insert")
            else:
                before = self.editor.get("1.0", "insert").rstrip()
                if before and before[-1] not in ",.(=" and not re.search(r"\b(select|and|or|by|where|not)$", before, re.I) and "from" not in before.lower():
                    self.editor.insert("insert", ", ")
            self.editor.insert("insert", name)
            self._paint()
            self.editor.focus_set()
        return "break"

    # ── Result ───────────────────────────────────────────────────────────────

    def _no_rows(self, title, text=""):
        self.table.grid_remove()
        self.filter.grid_remove()
        self.empty.destroy()
        self.empty = Empty(self.result.body, title, text)
        self.empty.grid(row=9, column=0)
        for b in self.save_buttons:
            b.enable(False)

    def start(self):
        soql = self.text()
        if not soql.strip() or self.work.running:
            return
        began, tooling = time.time(), self.tooling.get()
        self.go.enable(False)
        self.app.settings.set(soql=soql)
        self.result.title.configure(text="Result")
        self._no_rows("")

        def done(answer):
            self.go.enable(True)
            past = [q for q in self.app.settings.get("soql_history", []) if q != soql.strip()]
            self.app.settings.set(soql_history=[soql.strip(), *past][:20])
            self._fill_history()
            self.answer = answer
            answer["title"] += f" in {time.time() - began:.1f} s"
            self.result.title.configure(text=answer["title"])
            if not answer["rows"]:
                return self._no_rows("No records found", "The query is correct, but nothing matches it.")
            self.empty.grid_remove()
            self.table.grid()
            self.filter.grid()
            empty(self.filter.box)
            for b in self.save_buttons:
                b.enable(True)
            self._filter("")
        self.work.run(lambda job: run_query(job, soql, tooling), done=done, failed=lambda a: self.go.enable(True), quiet=True, slim=True, title="Running")

    def _filter(self, words):
        columns = self.answer["columns"]
        rows = [[r.get(c) for c in columns] for r in self.answer["rows"]]
        if words:
            rows = [r for r in rows if any(words in str(v).lower() for v in r if v is not None)]
        self.table.fill(columns, rows)
        self.result.title.configure(text=self.answer["title"] + (f", {count(len(rows), 'row')} shown" if words else ""))

    def _save(self, kind):
        path = self.app.ask_save("SOQL_Export", kind, "xlsx" if kind == "csv" else "csv")
        if path:
            answer, soql = self.answer, self.app.settings.get("soql", "")
            from ...core.job import result
            self.work.run(lambda job: result("good", "Saved", [("Rows", len(answer["rows"]))], files=[save_rows(path, answer["columns"], answer["rows"], soql)]), slim=True, title="Saving")
