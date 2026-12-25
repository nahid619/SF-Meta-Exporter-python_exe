"""package.xml Maker."""

import customtkinter as ctk

from ...files.names import saving
from ...tools import package_xml as tool
from .. import theme as T
from ..dialogs import PickDialog
from ..widgets import Button, Card, Check, CheckList, Empty, Note, Search, Select, Text, collapse, row
from .base import Page

OTHER = "\0other"


class PackagePage(Page):
    tool = "package-xml"

    def build(self):
        self.types, self.kind, self.items, self.chosen, self.words = None, "", {}, {}, ""  # chosen: type → set of names, or {"*"}
        card = self.card = Card(self.left, "1. Choose items")
        card.grid(row=0, column=0, sticky="nsew")
        self.select = card.add(Select(card.body, [("", "Loading the types…")], self._pick_type))
        self.select.enable(False)
        self.work = card.add(self.panel(card.body), gap=6)
        self.trouble = card.add(ctk.CTkFrame(card.body, fg_color="transparent", height=0), gap=0)
        self.trouble.columnconfigure(0, weight=1)
        self.star = card.add(Check(card.body, "All of this type (*)", "Also items that are added later. Without items of installed packages", changed=self._star))
        self.search = card.add(Search(card.body, "Search items", self._search))
        self.managed = card.add(Check(card.body, "Show items of installed packages", changed=lambda v: self._fill()))
        line = card.add(row(card.body, lambda p: Button(p, "Add all shown", self._all, small=True), lambda p: Button(p, "Clear", self._clear, small=True)))
        self.add_all, self.clear = line.parts
        self.line = line
        self.list = card.add(CheckList(card.body, ("Name", "Last changed"), self._picked), grow=True)
        self.empty = Empty(card.body, "No type chosen yet", "For example ApexClass, CustomField or Flow.")

        card = self.out = self.add(Card(self.area, "2. Your package.xml", "Nothing chosen yet"))
        self.tags = card.add(Text(card.body, "", 13, color=T.LINK))
        self.xml = card.add(ctk.CTkTextbox(card.body, height=330, font=T.font(12, mono=True), fg_color=T.INPUT, text_color=T.TEXT, border_width=1, border_color=T.BORDER_HI, corner_radius=8, wrap="none"))
        line = card.add(row(card.body, lambda p: Button(p, "Save package.xml", self._save, "primary", picture="down"), lambda p: Button(p, "Copy", self._copy, picture="copy"), lambda p: Button(p, "Clear all", self._clear_all)))
        self.buttons = line.parts
        self.saved = card.add(Text(card.body, "", 13, color=T.TONES["good"][1]), gap=6)
        self.app.bind("<<Theme>>", lambda e: self.winfo_exists() and self.list.repaint(), add="+")
        self._parts()
        self._write()
        self._load_types()

    def _load_types(self):
        client = self.app.client

        def done(types, problem):
            if not self.winfo_exists():
                return
            if problem:
                Note(self.trouble, str(problem), "bad", "The types could not be loaded", ("Try again", self._load_types)).grid(sticky="ew", pady=(8, 0))
                return
            for w in self.trouble.winfo_children():
                w.destroy()
            self.types = {t["name"]: t for t in types}
            self._fill_types("")
            self.select.enable(True)
        self.app.later(lambda: tool.load_types(client), done)

    def _fill_types(self, value):
        """The menu has the common types and the ones you use. All others are in a window with a search."""
        names = [n for n in tool.COMMON if n in self.types]
        names += sorted(n for n in {*self.chosen, *([value] if value else [])} if n not in names)
        self.select.fill([("", "Choose a type")] + names + [(OTHER, f"All {len(self.types)} types…")], value)

    def _pick_type(self, value):
        if value == OTHER:
            self.select.choose(self.kind)
            PickDialog(self.app, "Choose a type", ["Type", "Chosen"], [[n, len(self.chosen.get(n, ())) or ""] for n in self.types], lambda line: self._open(line[0]))
        else:
            self._open(value)

    def _open(self, kind):
        self.kind = kind
        self._fill_types(kind)
        for w in self.trouble.winfo_children():
            w.destroy()
        collapse(self.trouble)
        if kind and kind not in self.items:
            def done(answer):
                self.items[kind], problems = answer
                self.select.enable(True)
                if problems:
                    Note(self.trouble, " ".join(problems), "warn", "Some folders could not be read").grid(sticky="ew", pady=(8, 0))
                self._parts()

            def failed(answer):
                self.select.enable(True)
                self.kind = ""
                self._fill_types("")
                self._parts()
            self.select.enable(False)
            self.work.run(lambda job: tool.load_items(job, self.types[kind]), done=done, failed=failed, quiet=True, title="Loading")
        self._parts()

    def _parts(self):
        """Show only what fits to the chosen type."""
        ready = bool(self.kind) and self.kind in self.items
        star_ok = ready and self.kind not in tool.NO_STAR and not self.types[self.kind]["in_folder"]
        self.list.chosen = self.chosen.setdefault(self.kind, set()) if ready else set()
        star = "*" in self.list.chosen
        self.star.set(star)
        for part, on in ((self.star, star_ok), (self.search, ready and not star), (self.managed, ready and not star), (self.line, ready and not star), (self.list, ready and not star)):
            part.grid() if on else part.grid_remove()
        self.empty.grid(row=30, column=0) if not self.kind and not self.work.running else self.empty.grid_remove()
        if ready:
            self._fill()

    def _search(self, words):
        self.words = words
        self._fill()

    def _fill(self):
        self.visible = [i for i in self.items.get(self.kind, []) if (self.managed.get() or not i["managed"]) and self.words in i["name"].lower()]
        self.list.fill([{"id": i["name"], "text": i["name"], "more": "" if i["changed"].startswith("1970") else f"{i['changed'][:10]} {i['by']}"} for i in self.visible])
        self.add_all.configure(text=f"Add all {len(self.visible):,} shown")
        self.add_all.enable(bool(self.visible))
        self.clear.enable(bool(self.list.chosen))

    def _star(self, on):
        self.chosen[self.kind] = {"*"} if on else set()
        self._parts()
        self._write()

    def _all(self):
        self.list.chosen.update(i["name"] for i in self.visible)
        self.list.repaint()
        self._picked()

    def _clear(self):
        self.list.chosen.clear()
        self.list.repaint()
        self._picked()

    def _clear_all(self):
        self.chosen = {}
        self._parts()
        self._write()

    def _picked(self):
        self.clear.enable(bool(self.list.chosen))
        self._write()

    def _write(self):
        self.text = tool.package_xml(self.chosen, self.app.login.api_version)
        self.out.tell(tool.chosen_text(self.chosen))
        used = {k: v for k, v in self.chosen.items() if v}
        total = sum(map(len, used.values()))
        self.tags.configure(text=", ".join(f"{k} ({'*' if '*' in v else len(v)})" for k, v in sorted(used.items())))
        self.xml.configure(state="normal")
        self.xml.delete("1.0", "end")
        self.xml.insert("1.0", self.text)
        self.xml.configure(state="disabled")
        for b in self.buttons:
            b.enable(total > 0)
        self.saved.configure(text=f"Salesforce takes at most 10,000 files in one go. You have {total:,} items." if total > 10_000 else "")

    def _copy(self):
        self.clipboard_clear()
        self.clipboard_append(self.text)
        self.saved.configure(text="Copied")

    def _save(self):
        path = self.app.ask_save("package", "xml")
        if path:
            try:
                with saving(path) as out, open(out.temp, "w", encoding="utf-8", newline="\n") as f:
                    f.write(self.text)
                self.saved.configure(text=f"Saved: {out.path}")
            except OSError as err:
                self.saved.configure(text=f"The file could not be saved: {err.strerror or err}")
