"""Everything that runs by itself, per object, in the order in which Salesforce runs it."""

from ..core.util import count, dig, is_fatal, pool, table_names
from ..files.excel import sheet, write_excel

SAVE = {"Create": "created", "Update": "updated", "CreateAndUpdate": "created or updated", "Delete": "deleted"}
FLOW_TRIGGER = {"RecordBeforeSave": "Before save", "RecordAfterSave": "After save", "RecordBeforeDelete": "Before delete", "Scheduled": "On a schedule", "PlatformEvent": "On a platform event"}
EVENTS = [("UsageBeforeInsert", "before insert"), ("UsageAfterInsert", "after insert"), ("UsageBeforeUpdate", "before update"), ("UsageAfterUpdate", "after update"),
          ("UsageBeforeDelete", "before delete"), ("UsageAfterDelete", "after delete"), ("UsageAfterUndelete", "after undelete")]


def _line(on_object, step, kind, name, active, when="", old=False):
    """step: the place in Salesforce's order when a record is saved. active: None = not known"""
    return {"object": on_object or "", "step": step, "type": kind, "name": name, "active": active, "when": when, "old": old}


def _flows(client):
    found = client.query("SELECT ApiName, Label, ActiveVersionId, LatestVersionId, ProcessType, TriggerType, RecordTriggerType, TriggerOrder, TriggerObjectOrEvent.QualifiedApiName FROM FlowDefinitionView")

    def process_object(f):
        """A process keeps its object inside its details."""
        try:
            values = dig(client.record("Flow", f.get("ActiveVersionId") or f["LatestVersionId"]), "Metadata", "processMetadataValues", default=[])
            return f["ApiName"], next((dig(v, "value", "stringValue") for v in values if v.get("name") == "ObjectType"), "")
        except Exception as err:
            if is_fatal(err):
                raise
            return f["ApiName"], ""
    objects = dict(pool([f for f in found if f.get("ProcessType") == "Workflow" and not f.get("TriggerObjectOrEvent")], 5, process_object))
    lines = []
    for f in found:
        old, trigger, saved = f.get("ProcessType") == "Workflow", f.get("TriggerType"), SAVE.get(f.get("RecordTriggerType"))
        when = [FLOW_TRIGGER.get(trigger), saved and f"when {saved}", f.get("TriggerOrder") and f"order {f['TriggerOrder']}"]
        lines.append(_line(dig(f, "TriggerObjectOrEvent", "QualifiedApiName") or objects.get(f["ApiName"]), 1 if trigger == "RecordBeforeSave" else 7 if old else 8 if trigger == "RecordAfterSave" else 9,
                           "Process Builder" if old else "Flow", f.get("Label") or f["ApiName"], bool(f.get("ActiveVersionId")),
                           ", ".join(w for w in when if w) or ("After save" if old else "Started by a person, a button or another flow"), old))
    return lines


def _triggers(client):
    found = client.tooling(f"SELECT Name, NamespacePrefix, Status, TableEnumOrId, {', '.join(e[0] for e in EVENTS)} FROM ApexTrigger")
    to_name, lines = table_names(client, [r["TableEnumOrId"] for r in found]), []
    for r in found:
        name = f"{r['NamespacePrefix']}__{r['Name']}" if r.get("NamespacePrefix") else r["Name"]
        before, after = ([text for field, text in EVENTS if r.get(field) and text.startswith(word)] for word in ("before", "after"))
        for step, events in ((2, before), (5, after)):
            if events or (step == 5 and not before):
                lines.append(_line(to_name(r["TableEnumOrId"]), step, "Apex trigger", name, r["Status"] == "Active", ", ".join(events)))
    return lines


def _workflow_rules(client):
    found = client.tooling("SELECT Id, Name, TableEnumOrId FROM WorkflowRule")
    to_name = table_names(client, [r["TableEnumOrId"] for r in found])
    when = {"onAllChanges": "when created or edited", "onCreateOnly": "when created", "onCreateOrTriggeringUpdate": "when created or edited to match"}

    def read(r):
        data = {}
        try:
            data = client.record("WorkflowRule", r["Id"]).get("Metadata") or {}
        except Exception as err:
            if is_fatal(err):
                raise
        return _line(to_name(r["TableEnumOrId"]), 6.5, "Workflow rule", r["Name"], data.get("active") is True if data else None, when.get(data.get("triggerType"), ""), True)
    return pool(found, 6, read)


def _approvals(client):
    found = client.query("SELECT Name, State, TableEnumOrId FROM ProcessDefinition WHERE Type = 'Approval'")
    to_name = table_names(client, [r["TableEnumOrId"] for r in found])
    return [_line(to_name(r["TableEnumOrId"]), 10, "Approval process", r["Name"], r["State"] == "Active", "When a record is submitted") for r in found]


SOURCES = [
    ("Flows", _flows), ("Apex triggers", _triggers),
    ("Validation rules", lambda c: [_line(dig(r, "EntityDefinition", "QualifiedApiName"), 3, "Validation rule", r["ValidationName"], bool(r["Active"]), f"Shows: {r['ErrorMessage']}" if r.get("ErrorMessage") else "")
                                    for r in c.tooling("SELECT ValidationName, NamespacePrefix, Active, ErrorMessage, EntityDefinition.QualifiedApiName FROM ValidationRule")]),
    ("Duplicate rules", lambda c: [_line(r["SobjectType"], 4, "Duplicate rule", r["MasterLabel"], bool(r["IsActive"]), "Before the record is saved") for r in c.query("SELECT MasterLabel, IsActive, SobjectType FROM DuplicateRule")]),
    ("Assignment rules", lambda c: [_line(r["SobjectType"], 6, "Assignment rule", r["Name"], bool(r["Active"]), "After save") for r in c.query("SELECT Name, Active, SobjectType FROM AssignmentRule")]),
    ("Workflow rules", _workflow_rules), ("Approval processes", _approvals),
]


def list_automation(job):
    """(items, problems)"""
    items, problems = [], []
    for i, (label, load) in enumerate(SOURCES):
        job.check()
        job.progress(i / len(SOURCES) * 100, f"Loading {label.lower()}")
        try:
            found = load(job.client)
            items += found
            job.log("success", f"{label}: {len(found)}")
        except Exception as err:
            if is_fatal(err):
                raise
            problems.append(f"{label} could not be loaded: {err}")
            job.log("error", problems[-1])
    items.sort(key=lambda i: (i["object"].lower() or "~", i["step"], i["name"].lower()))
    return items, problems


def state_text(active):
    return "Unknown" if active is None else "On" if active else "Off"


HEADERS = ["Object", "Type", "Name", "State", "When it runs", "Note"]


def table(items):
    return [[i["object"] or "(no object)", i["type"], i["name"], state_text(i["active"]), i["when"], "No longer supported by Salesforce. Move it to a flow." if i["old"] else ""] for i in items]


def save_automation(path, items, org):
    return write_excel(path, [sheet("Automation", f"Automation in {org}", f"{count(len(items), 'item')} | sorted by object and by the order in which Salesforce runs them", HEADERS, table(items))])
