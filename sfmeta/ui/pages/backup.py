"""Backup and Restore."""

import os
from tkinter import filedialog

import customtkinter as ctk

from ...core.util import count, local_time
from ...tools.backup import make_backup
from ...tools.restore import check_restore, read_backup, run_restore
from .. import theme as T
from ..dialogs import Confirm
from ..widgets import Button, Card, Check, Note, ObjectPicker, Tabs, Text, collapse
from .base import Page


class BackupPage(Page):
    tool, layout = "backup", "fill"

    def build(self):
        self.tabs = self.add(Tabs(self.area, [("backup", "Backup"), ("restore", "Restore")], self._tab))
        self.sides = {"backup": self._backup(), "restore": self._restore()}
        self.area.rowconfigure(1, weight=1)
        self._tab("backup")

    def _tab(self, name):
        """Both stay on the page, so changing the tab does not stop a job."""
        for key, side in self.sides.items():
            side.grid(row=1, column=0, sticky="nsew", pady=(12, 0)) if key == name else side.grid_remove()

    # ── Backup ───────────────────────────────────────────────────────────────

    def _backup(self):
        side = ctk.CTkFrame(self.area, fg_color="transparent")
        side.rowconfigure(0, weight=1)
        side.columnconfigure(0, weight=9, uniform="two")
        side.columnconfigure(1, weight=11, uniform="two")
        self.picker = ObjectPicker(side, self.app, note="Choose parents and children together, for example Account and Contact. Then a restore can connect them again.", changed=self._check)
        self.picker.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        right = self._scroll(side)
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        card = Card(right, "2. Make the backup", "You get one ZIP with a CSV file per object.")
        card.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.go = card.add(Button(card.body, "Start backup", self._start_backup, "primary"))
        self.go.grid(sticky="w")
        self.hint = card.add(Text(card.body, "Choose at least one object first.", 13, color=T.TEXT_3), gap=6)
        self.saving = self.panel(right)
        self.saving.grid(row=1, column=0, sticky="ew", pady=(14, 0), padx=(0, 6))
        self._check()
        return side

    def _check(self, *_):
        if hasattr(self, "saving"):
            ready, busy = bool(self.app.chosen), self.saving.running
            self.go.enable(ready and not busy)
            self.hint.grid_remove() if ready else self.hint.grid()
            self.picker.enable(not busy)

    def _start_backup(self):
        objects = self.picker.selected
        path = self.app.ask_save("backup", "zip")
        if path:
            self.saving.run(lambda job: make_backup(job, path, objects), done=self._check, failed=self._check, title="Saving")
            self._check()

    # ── Restore ──────────────────────────────────────────────────────────────

    def _restore(self):
        side = self._scroll(self.area)
        side.columnconfigure(0, weight=1)
        card = Card(side, "1. Choose the backup", "Take the ZIP that this app or the web version made. It is read on your computer first. Nothing is written yet.")
        card.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.choose = card.add(Button(card.body, "Choose a ZIP file", self._choose, "primary", picture="folder"))
        self.choose.grid(sticky="w")
        self.file_name = card.add(Text(card.body, "", 13, color=T.TEXT_3), gap=6)
        self.checking = self.panel(side)
        self.checking.grid(row=1, column=0, sticky="ew", padx=(0, 6), pady=(12, 0))
        self.preview = ctk.CTkFrame(side, fg_color="transparent", height=0)
        self.preview.columnconfigure(0, weight=1)
        self.preview.grid(row=2, column=0, sticky="ew", padx=(0, 6))
        self.restoring = self.panel(side, stop_note="Stopping. The group that is on its way is finished first, so the numbers stay correct.")
        self.restoring.grid(row=3, column=0, sticky="ew", padx=(0, 6), pady=(14, 0))
        return side

    def _choose(self):
        path = filedialog.askopenfilename(parent=self.app, filetypes=[("Backup", "*.zip")], initialdir=self.app.settings.get("folder") or None)
        if path:
            self.open_backup(path)

    def open_backup(self, path):
        if self.checking.running or self.restoring.running:
            return
        self.file_name.configure(text=os.path.normpath(path))
        self._no_preview()
        self.restoring.clear()

        def work(job):
            job.progress(1, "Reading the ZIP")
            backup = read_backup(path)
            return backup, check_restore(job, backup)
        self.choose.enable(False)
        self.checking.run(work, done=self._show_preview, failed=lambda a: self.choose.enable(True), quiet=True, title="Checking the backup")

    def _no_preview(self):
        for w in self.preview.winfo_children():
            w.destroy()
        collapse(self.preview)

    def _show_preview(self, answer):
        self.choose.enable(True)
        self._no_preview()
        backup, plan = answer
        data = backup["metadata"]
        made = f", {local_time(data['created_at'])}" if data.get("created_at") else ""
        card = Card(self.preview, "2. Look at the preview", f"Backup from {str(data.get('org_instance') or 'an unknown org').replace('https://', '')}{made}")
        card.grid(sticky="ew", pady=(14, 0))
        if plan["still_there"]:
            card.add(Note(card.body, "A restore always makes new records, so you would have them twice. Only go on if you want that.", "bad", "Records from this backup are still in this org"))
        if backup["missing"]:
            card.add(Note(card.body, f"These files are missing in the ZIP: {', '.join(backup['missing'])}.", "warn"))
        for line in plan["objects"]:
            card.add(self._preview_line(card.body, line), gap=8)
        card.add(Text(card.body, "Validation rules, triggers and flows run for every new record. They can refuse records or send emails, and the preview cannot see that. You can turn them off in SF Switch first.", 13, color=T.TEXT_3))
        total = sum(o["rows"] for o in plan["objects"] if not o["problem"])
        card = Card(self.preview, "3. Restore")
        card.grid(sticky="ew", pady=(14, 0))
        empty = None
        if any(link["missing"] and link["can_be_empty"] for o in plan["objects"] for link in o["links"]):
            empty = card.add(Check(card.body, "Leave a link empty when its record is not here", "Without this, records with such a link fail", True))
        go = card.add(Button(card.body, f"Restore {count(total, 'record')} into {self.app.login.title}", lambda: self._confirm(backup, plan, total, empty, go, used), "primary"))
        go.grid(sticky="w")
        go.enable(total > 0)
        used = card.add(Text(card.body, "", 13, color=T.TEXT_3), gap=6)

    def _preview_line(self, parent, line):
        """What the preview found for one object."""
        tone = "bad" if line["problem"] else "warn" if line["required"] or line["skipped"] or any(link["missing"] for link in line["links"]) else "good"
        edge, color, behind = T.TONES[tone]
        box = ctk.CTkFrame(parent, fg_color=behind, corner_radius=8, border_width=1, border_color=edge)
        box.columnconfigure(0, weight=1)
        Text(box, line["name"], 14, True, T.TEXT, wrap=False).grid(row=0, column=0, sticky="w", padx=14, pady=(8, 8))
        Text(box, "Cannot be restored" if line["problem"] else count(line["rows"], "record"), 13, True, color, wrap=False).grid(row=0, column=1, sticky="e", padx=14)
        texts = [line["problem"]] if line["problem"] else []
        texts += [f"{r['field']} is required here, but empty in {count(r['empty'], 'record')}. {'It' if r['empty'] == 1 else 'They'} will probably fail." for r in line["required"]]
        for link in line["links"]:
            parts = [link["matched"] and f"{count(link['matched'], 'link')} found by name",
                     link["missing"] and f"{count(link['missing'], 'link')} to records that are not here ({'can be left empty' if link['can_be_empty'] else 'these records will fail'})"]
            texts.append(f"{link['field']}: {', '.join(p for p in parts if p)}.")
        if line["skipped"]:
            texts.append(f"These fields do not exist here and are left out: {', '.join(line['skipped'])}.")
        for i, text in enumerate(texts, 1):
            Text(box, text, 13).grid(row=i, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 8))
        return box

    def _confirm(self, backup, plan, total, empty, go, used):
        lines = [f"{count(total, 'new record')} will be made in this org.", "Existing records are not changed and not deleted."]
        if plan["still_there"]:
            lines.append("You will have records twice, because the old ones are still there.")
        lines.append("This app cannot undo a restore.")

        def start():
            usable = {n: t for n, t in backup["tables"].items() if not next(o for o in plan["objects"] if o["name"] == n)["problem"]}
            leave = empty.get() if empty else True
            go.enable(False)
            self.choose.enable(False)

            def done(answer):
                self.choose.enable(True)
                used.configure(text="This backup was used just now. Another restore would make the inserted records twice. To do it anyway, choose the file again.")
            self.restoring.run(lambda job: run_restore(job, {**backup, "tables": usable}, plan, leave), done=done, failed=done, title="Restoring")
        Confirm(self.app, "Restore these records?", lines, "Start restore", start, "RESTORE")
