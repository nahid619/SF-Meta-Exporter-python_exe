"""
Where is a field used?

Two ways are combined:
  1. Salesforce's own list of dependencies (custom fields only, still beta at Salesforce)
  2. Reading layouts, rules, flows, code and templates, also for standard fields

Neither is complete. So the export never says "not used", only "nothing found".
"""

import json
import re

from ..core.util import chunk, custom_name, dig, id15, in_list, is_fatal, pool

NOTHING_FOUND = "Nothing found in the places we checked"

CHECKED = [
    "Formulas and dependent picklists on the same object", "Page layouts", "Record types (picklist values)", "Validation rules", "Workflow rules and field updates",
    "Active flows and processes", "Apex triggers and classes", "Visualforce pages and components", "Buttons and links", "Classic email templates",
    "Everything in Salesforce's own dependency list (custom fields only, beta), for example Lightning components and quick actions",
]
NOT_CHECKED = [
    "Reports, dashboards and list views",
    "Standard fields that code uses through SOQL or a variable, for example acc.Industry in a class",
    "Integrations, Data Loader jobs and other apps",
    "Code of installed packages",
]
PLACES = {
    "ApexClass": "Apex Classes", "ApexTrigger": "Apex Triggers", "ApexPage": "Visualforce Pages", "ApexComponent": "Visualforce Components",
    "Layout": "Page Layouts", "Flow": "Flows", "ValidationRule": "Validation Rules", "WorkflowFieldUpdate": "Workflows", "WorkflowRule": "Workflows",
    "FlexiPage": "Lightning Pages", "LightningComponentBundle": "Lightning Components", "AuraDefinitionBundle": "Lightning Components",
    "CustomField": "Formulas and Other Fields", "WebLink": "Custom Buttons/Links", "EmailTemplate": "Email Templates", "QuickActionDefinition": "Quick Actions",
}


def names_in_formula(formula):
    """Names in a formula, without the texts in quotes."""
    return set(re.findall(r"[A-Za-z]\w*", re.sub(r'"(?:[^"\\]|\\.)*"', " ", formula or "")))


def fields_in_flow(metadata, name):
    """Fields of the object `name` that a flow touches. Works on the flow's Metadata."""
    found, holders = set(), set()  # holders: names that hold a record of this object
    if dig(metadata, "start", "object") == name:
        holders |= {"$Record", "$Record__Prior"}
    process = next((v for v in metadata.get("processMetadataValues") or [] if v.get("name") == "ObjectType"), None)
    if dig(process, "value", "stringValue") == name:
        holders |= {"myVariable_current", "myVariable_old"}
    holders |= {v["name"] for v in metadata.get("variables") or [] if v.get("objectType") == name}
    holders |= {e["name"] for e in metadata.get("recordLookups") or [] if e.get("object") == name}
    holders |= {e["name"] for e in metadata.get("loops") or [] if e.get("collectionReference") in holders}

    def visit(node):
        if isinstance(node, list):
            for n in node:
                visit(n)
        elif isinstance(node, dict):
            if node.get("object") == name:
                for key in ("filters", "inputAssignments", "outputAssignments"):
                    found.update(x["field"] for x in node.get(key) or [] if x.get("field"))
                found.update(node.get("queriedFields") or [])
                if node.get("sortField"):
                    found.add(node["sortField"])
            for n in node.values():
                visit(n)
    visit(metadata)
    for holder, field in re.findall(r"([$\w]+)\.([A-Za-z]\w*)", json.dumps(metadata, ensure_ascii=False)):
        if holder in holders or holder == name:
            found.add(field)
    return found


class UsageReader:
    """Reads the things that belong to the whole org only once, however many objects are exported."""

    def __init__(self, job, keys):
        self.job, self.client, self.keys = job, job.client, keys
        self.missing = set()  # places that could not be read
        self.remembered = {}

    def _once(self, name, load):
        if name not in self.remembered:
            self.remembered[name] = load()
        return self.remembered[name]

    def _flows(self):
        found = self.client.tooling("SELECT Id, MasterLabel, ProcessType FROM Flow WHERE Status = 'Active'")
        self.job.log("info", f"Reading {len(found)} active flows")

        def read(f):
            try:
                return f["MasterLabel"], f["ProcessType"] == "Workflow", self.client.record("Flow", f["Id"]).get("Metadata") or {}
            except Exception as err:
                if is_fatal(err):
                    raise
                self.missing.add("Some flows")
        return [f for f in pool(found, 6, read) if f]

    def _source(self, kind, column):
        return [(r["Name"], r.get(column) or "") for r in self.client.tooling(f"SELECT Name, {column} FROM {kind} WHERE NamespacePrefix = null")]

    def _templates(self):
        return [(r["Name"], f"{r.get('Subject') or ''} {r.get('HtmlValue') or ''} {r.get('Body') or ''}") for r in self.client.query("SELECT Name, Subject, HtmlValue, Body FROM EmailTemplate")]

    def read(self, name, fields):
        """{field name in small letters: {place: set of names}}"""
        client, usage = self.client, {f["name"].lower(): {} for f in fields}
        tables = in_list(self.keys.get(name, [name]))

        def add(field, place, where):
            entry = usage.get(str(field or "").split(".")[-1].lower())
            if entry is not None:
                entry.setdefault(place, set()).add(where)

        def from_text(items, place):
            pattern = re.compile(rf"\b{re.escape(name)}\.([A-Za-z]\w*)", re.I)
            for where, text in items:
                for field in pattern.findall(text):
                    add(field, place, where)

        def step(place, work):
            self.job.check()
            try:
                work()
            except Exception as err:
                if is_fatal(err):
                    raise
                self.missing.add(place)
                self.job.log("warn", f"{name}: {place} could not be checked ({err})")

        def with_metadata(kind, soql, work):
            """Salesforce gives the Metadata of only one record at a time."""
            found = client.tooling(soql)
            for r, data in zip(found, pool(found, 5, lambda r: client.record(kind, r["Id"]).get("Metadata") or {})):
                work(r, data)

        # Formulas and dependent picklists of the object itself are already in the field list
        for f in fields:
            for n in names_in_formula(f.get("calculatedFormula")):
                if n != f["name"]:
                    add(n, "Formulas and Other Fields", f["name"])
            if f.get("controllerName"):
                add(f["controllerName"], "Formulas and Other Fields", f["name"])

        def layouts(r, m):
            for section in m.get("layoutSections") or []:
                for column in section.get("layoutColumns") or []:
                    for item in column.get("layoutItems") or []:
                        add(item.get("field"), "Page Layouts", r["Name"])

        def rules(r, m):
            add(m.get("errorDisplayField"), "Validation Rules", r["ValidationName"])
            for n in names_in_formula(m.get("errorConditionFormula")):
                add(n, "Validation Rules", r["ValidationName"])

        def workflows(r, m):
            for c in m.get("criteriaItems") or []:
                add(c.get("field"), "Workflows", r["Name"])
            for n in names_in_formula(m.get("formula")):
                add(n, "Workflows", r["Name"])

        def record_types(r, m):
            for p in m.get("picklistValues") or []:
                add(p.get("picklist"), "Record Types", r["Name"])

        def flows():
            for label, is_process, metadata in self._once("flows", self._flows):
                for n in fields_in_flow(metadata, name):
                    add(n, "Process Builder" if is_process else "Flows", label)

        def triggers():
            for t in client.tooling(f"SELECT Name, Body FROM ApexTrigger WHERE TableEnumOrId IN {tables}"):
                for n in re.findall(r"\.\s*([A-Za-z]\w*)", t.get("Body") or ""):
                    add(n, "Apex Triggers", t["Name"])

        step("Page Layouts", lambda: with_metadata("Layout", f"SELECT Id, Name FROM Layout WHERE TableEnumOrId IN {tables}", layouts))
        step("Record Types", lambda: with_metadata("RecordType", f"SELECT Id, Name FROM RecordType WHERE SobjectType = '{name}'", record_types))
        step("Validation Rules", lambda: with_metadata("ValidationRule", f"SELECT Id, ValidationName FROM ValidationRule WHERE EntityDefinition.QualifiedApiName = '{name}'", rules))
        step("Workflows", lambda: with_metadata("WorkflowRule", f"SELECT Id, Name FROM WorkflowRule WHERE TableEnumOrId IN {tables}", workflows))
        step("Flows", flows)
        step("Apex Triggers", triggers)
        for place, kind, column in (("Apex Classes", "ApexClass", "Body"), ("Visualforce Pages", "ApexPage", "Markup"), ("Visualforce Components", "ApexComponent", "Markup")):
            step(place, lambda: from_text(self._once(kind, lambda: self._source(kind, column)), place))
        step("Email Templates", lambda: from_text(self._once("templates", self._templates), "Email Templates"))
        step("Custom Buttons/Links", lambda: from_text([(r["Name"], r.get("Url") or "") for r in client.tooling(
            f"SELECT Name, Url FROM WebLink WHERE EntityDefinition.QualifiedApiName = '{name}'")], "Custom Buttons/Links"))

        def dependencies():
            """At most 2,000 lines per question and no second page, so a full answer is asked again in smaller parts."""
            custom = {id15(r["Id"]): custom_name(r) for r in client.tooling(f"SELECT Id, DeveloperName, NamespacePrefix FROM CustomField WHERE TableEnumOrId IN {tables}")}

            def ask(ids):
                found = client.tooling(f"SELECT MetadataComponentName, MetadataComponentType, RefMetadataComponentId FROM MetadataComponentDependency WHERE RefMetadataComponentId IN {in_list(ids)}")
                if len(found) >= 2000 and len(ids) > 1:
                    half = (len(ids) + 1) // 2
                    ask(ids[:half])
                    ask(ids[half:])
                    return
                for r in found:
                    kind = r["MetadataComponentType"]
                    add(custom.get(id15(r["RefMetadataComponentId"])), PLACES.get(kind, kind), r["MetadataComponentName"])
            for part in chunk([i for i in custom], 50):
                ask(part)
        step("Salesforce dependency list", dependencies)
        return usage


def usage_text(entry):
    """The text for one cell: place, then the names below it."""
    if not entry:
        return NOTHING_FOUND
    return "\n\n".join(f"{place}\n" + "\n".join(f"- {n}" for n in sorted(names)) for place, names in sorted(entry.items()))
