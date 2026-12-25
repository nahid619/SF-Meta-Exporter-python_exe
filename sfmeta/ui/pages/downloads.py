"""Files and attachments."""

import customtkinter as ctk

from ...tools.attachments import download_attachments
from ...tools.files import download_files, is_date
from ..widgets import Button, Card, Check, Choice, Note, ObjectPicker, Select, collapse, empty, entry, field
from .exports import ExportPage

AT_ONCE = [(n, str(n)) for n in (1, 3, 5, 8, 10)]
FILTERS = [("created_from", "Created from", "2026-01-31"), ("created_to", "Created to", "2026-12-31"), ("modified_from", "Changed from", "2026-01-31"), ("modified_to", "Changed to", "2026-12-31"),
           ("title", "Title contains", "invoice"), ("file_extension", "File ending", "pdf"), ("file_type", "File type contains", "WORD")]


class FilesPage(ExportPage):
    tool, button = "files", "Choose a folder and download"

    def build(self):
        self.left.rowconfigure(0, weight=0)
        self.left.rowconfigure(1, weight=1)
        which = Card(self.left, "1. Which files?")
        which.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        self.scope = which.add(Choice(which.body, "", [("all", "All files I can see", "This can be a lot. Use the filters"), ("objects", "Files of some objects", "For example all files on Accounts")], changed=self._scope))
        self.picker = ObjectPicker(self.left, self.app, "Choose objects", changed=self.check)
        self.parts = [self.scope]
        self.options()
        self.work = self.add(self.panel(stop_note="Stopping. The finished files are kept."))
        self._scope("all")

    def _scope(self, value):
        self.picker.grid(row=1, column=0, sticky="nsew") if value == "objects" else self.picker.grid_remove()
        self.check()

    def ready(self):
        return self.scope.get() == "all" or bool(self.app.chosen)

    def options(self):
        card = self.add(Card(self.area, "2. Filters", "All of these are optional. Write dates like 2026-12-31."))
        self.clear = card.action(Button(card.actions, "Clear", self._clear, small=True))
        grid = card.add(ctk.CTkFrame(card.body, fg_color="transparent"))
        grid.columnconfigure((0, 1), weight=1, uniform="filter")
        self.boxes = {}
        for i, (key, label, hint) in enumerate(FILTERS):
            box = field(grid, label, lambda p, hint=hint: entry(p, hint=hint))
            box.grid(row=i // 2, column=i % 2, sticky="ew", padx=(0, 10) if i % 2 == 0 else 0, pady=(0, 10))
            self.boxes[key] = box.part
        box = field(grid, "Archived", lambda p: Select(p, [("", "All files"), ("false", "Not archived"), ("true", "Archived only")]))
        box.grid(row=3, column=1, sticky="ew", pady=(0, 10))
        self.archived = box.part
        self.wrong = card.add(ctk.CTkFrame(card.body, fg_color="transparent", height=0), gap=0)
        self.wrong.columnconfigure(0, weight=1)
        card = self.add(Card(self.area, "3. Download"))
        self.latest = card.add(Check(card.body, "Only the newest version", "Turn this off to get all old versions too", self.app.settings.get("files_latest", False)))
        speed = card.add(field(card.body, "Downloads at the same time", lambda p: Select(p, AT_ONCE, value=self.app.settings.get("at_once", 5), width=100)))
        speed.part.grid(sticky="w")
        self.speed = speed.part
        self.parts += [self.latest, self.speed, self.archived]
        self.start_button(card)

    def _clear(self):
        for box in self.boxes.values():
            empty(box)
        self.archived.choose("")
        self._problem("")

    def _problem(self, text):
        for w in self.wrong.winfo_children():
            w.destroy()
        if text:
            Note(self.wrong, text, "bad").grid(sticky="ew", pady=(4, 0))
        else:
            collapse(self.wrong)

    def start(self):
        filters = {key: box.get().strip() for key, box in self.boxes.items()}
        for key, label, _ in FILTERS[:4]:
            if filters[key] and not is_date(filters[key]):
                return self._problem(f"\"{label}\" is not a date. Write it like 2026-12-31.")
        self._problem("")
        filters["is_archived"] = self.archived.value
        objects = self.picker.selected if self.scope.get() == "objects" else []
        latest, at_once = self.latest.get(), self.speed.value
        path = self.app.ask_save("ContentDocument_Export", "csv")
        if path:
            self.app.settings.set(files_latest=latest, at_once=at_once)
            self.run(lambda job: download_files(job, path, objects, latest, filters, at_once))


class AttachmentPage(ExportPage):
    tool, button = "attachment", "Choose a folder and download"

    def options(self):
        card = self.add(Card(self.area, "2. Download", "You get the attachments of all records of the chosen objects."))
        speed = card.add(field(card.body, "Downloads at the same time", lambda p: Select(p, AT_ONCE, value=self.app.settings.get("at_once", 5), width=100)))
        speed.part.grid(sticky="w")
        self.speed = speed.part
        self.parts.append(self.speed)
        self.start_button(card)

    def start(self):
        objects, at_once = self.picker.selected, self.speed.value
        path = self.app.ask_save("Attachment_Export", "csv")
        if path:
            self.app.settings.set(at_once=at_once)
            self.run(lambda job: download_attachments(job, path, objects, at_once))


