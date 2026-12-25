"""Picklists, fields and permissions: choose objects, choose the file, get it."""

from ...tools.metadata import export_metadata
from ...tools.permissions import export_permissions
from ...tools.picklist import export_picklists
from .. import theme as T
from ..widgets import Button, Card, Check, Choice, ObjectPicker, Text
from .base import Page

LAYOUTS = [("single", "One sheet", "All objects in one list, with a summary sheet"), ("tabs", "One sheet per object", "With a summary sheet"), ("files", "One file per object", "All files in one ZIP")]


class ExportPage(Page):
    """The object list on the left, options and the button on the right."""
    button = "Export"
    missing = "Choose at least one object first."

    def build(self):
        self.picker = ObjectPicker(self.left, self.app, changed=self.check)
        self.picker.grid(row=0, column=0, sticky="nsew")
        self.parts = []
        self.options()
        self.work = self.add(self.panel())
        self.check()

    def options(self):
        raise NotImplementedError

    def start_button(self, card):
        self.go = card.add(Button(card.body, self.button, self.start, "primary"), gap=14)
        self.go.grid(sticky="w")
        self.hint = card.add(Text(card.body, self.missing, 13, color=T.TEXT_3), gap=6)

    def ready(self):
        return bool(self.app.chosen)

    def check(self, *_):
        if not hasattr(self, "work"):
            return
        busy, ready = self.work.running, self.ready()
        self.go.enable(ready and not busy)
        self.hint.grid_remove() if ready else self.hint.grid()
        self.picker.enable(not busy)
        for part in self.parts:
            part.enable(not busy)

    def run(self, work):
        self.work.run(work, done=self.check, failed=self.check, title="Working")
        self.check()

    def start(self):
        raise NotImplementedError


class FileChoice:
    """Excel or CSV, and how the objects are divided."""

    def file_card(self, title, layouts, csv_text):
        card = self.add(Card(self.area, title))
        self.format = card.add(Choice(card.body, "Format", [("excel", "Excel", "With colors, filters and a summary"), ("csv", "CSV", csv_text)], self.app.settings.get(self.tool + "_format", "excel"), self._format))
        self.divide = card.add(Choice(card.body, "Layout", layouts, self.app.settings.get(self.tool + "_layout", "single")))
        self.parts += [self.format, self.divide]
        return card

    def _format(self, value=None):
        """Overwritten where CSV cannot do every layout."""

    def remember(self):
        self.app.settings.set(**{self.tool + "_format": self.format.get(), self.tool + "_layout": self.divide.get()})


class PicklistPage(FileChoice, ExportPage):
    tool, button = "picklist", "Export picklists"

    def options(self):
        self.start_button(self.file_card("2. Choose the file", LAYOUTS, "Plain text. Bangla opens correctly in Excel"))

    def start(self):
        objects, as_csv, layout = self.picker.selected, self.format.get() == "csv", self.divide.get()
        layout = "files" if as_csv and layout == "tabs" else layout  # a CSV has no sheets
        zipped = layout == "files"
        path = self.app.ask_save("Salesforce_Picklist_Export" if zipped else "Picklist_Export", "zip" if zipped else "csv" if as_csv else "xlsx")
        if path:
            self.remember()
            self.run(lambda job: export_picklists(job, path, objects, layout, as_csv))


class MetadataPage(FileChoice, ExportPage):
    tool, button = "metadata", "Export fields"

    def options(self):
        card = self.add(Card(self.area, "2. Choose what to add", "Type, length, formula, picklist values and help text are always there."))
        saved = self.app.settings.get("metadata_add", {})
        self.adds = {}
        for key, title, text, value in (
                ("descriptions", "Descriptions and Track History", "What the field is for, and if its history is tracked", True),
                ("usage", "Where each field is used", "Slower. Looks into code, flows, rules, layouts and more", True),
                ("classification", "Sensitivity, data owner and index", "Five more columns, useful for privacy checks", False),
                ("pages", "Page setup", "Record types, page layouts with their fields, and Lightning pages", False)):
            self.adds[key] = card.add(Check(card.body, title, text, saved.get(key, value)))
            self.parts.append(self.adds[key])
        self.start_button(self.file_card("3. Choose the file", LAYOUTS, "One plain file per object, in a ZIP"))
        self._format(self.format.get())

    def _format(self, value=None):
        """CSV is always one file per object."""
        if hasattr(self, "divide"):
            self.divide.grid_remove() if value == "csv" else self.divide.grid()

    def start(self):
        objects, as_csv, layout = self.picker.selected, self.format.get() == "csv", self.divide.get()
        adds = {key: box.get() for key, box in self.adds.items()}
        zipped = as_csv or layout == "files"
        path = self.app.ask_save("Salesforce_Metadata_Export" if zipped else "Object_Metadata", "zip" if zipped else "xlsx")
        if path:
            self.remember()
            self.app.settings.set(metadata_add=adds)
            self.run(lambda job: export_metadata(job, path, objects, layout, as_csv, **adds))


class PermissionsPage(ExportPage):
    tool, button = "permissions", "Export permissions to Excel"

    def options(self):
        card = self.add(Card(self.area, "2. Choose what you need"))
        self.fields = card.add(Check(card.body, "Permissions of each field", "One sheet per object: a line per field, a column per profile and permission set", True))
        self.used = card.add(Check(card.body, "Only the ones in use", "Leaves out profiles and permission sets without an active user"))
        self.parts += [self.fields, self.used]
        self.start_button(card)

    def start(self):
        objects, fields, used = self.picker.selected, self.fields.get(), self.used.get()
        path = self.app.ask_save("permissions_export", "xlsx")
        if path:
            self.run(lambda job: export_permissions(job, path, objects, fields, used))
