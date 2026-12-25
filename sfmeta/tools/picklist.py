"""All picklist fields of the chosen objects with their values, also the inactive ones."""

import threading

from ..core.job import result
from ..core.util import count, custom_name, dig, in_list, is_fatal, now_text, pool, stamp, table_keys, yes
from ..files.csvs import csv_text, write_csv
from ..files.excel import ZipFile, sheet, write_excel
from ..files.names import safe_name, saving

HEADERS = ["Object", "Field Label", "Field API", "Picklist Value Label", "Picklist Value API", "Status", "IsGlobal?"]
SUMMARY = ["SL", "Object Name", "Object API", "Total Picklist Fields", "Standard Picklist", "Global Picklist", "Dependent Picklist",
           "Custom Picklist", "Active Values", "Inactive Values", "Object Type"]


class _GlobalSets:
    """Value lists that several fields share. Read once, and only when a field uses one."""

    def __init__(self, client):
        self.client, self.sets, self.lock = client, None, threading.Lock()

    def get(self, name):
        with self.lock:
            if self.sets is None:
                ids = [r["Id"] for r in self.client.tooling("SELECT Id, MasterLabel FROM GlobalValueSet")]
                found = pool(ids, 5, lambda i: self.client.record("GlobalValueSet", i))
                self.sets = {r.get("FullName"): dig(r, "Metadata", "customValue", default=[]) for r in found}
        return self.sets.get(name)


def _value(v):
    api = v.get("valueName") if v.get("valueName") is not None else v.get("fullName") or ""
    return {"label": v.get("label") or api, "value": api, "active": v.get("isActive") is not False}


def _from_metadata(metadata, global_sets):
    """(values, is global) from a field's Metadata. values is None when it has no list."""
    values = (metadata or {}).get("valueSet")
    if not values:
        return None, False
    if values.get("valueSetName"):
        shared = global_sets.get(values["valueSetName"])
        return ([_value(v) for v in shared] if shared is not None else None), True
    own = dig(values, "valueSetDefinition", "value")
    return ([_value(v) for v in own] if own else None), False


def _read_object(job, name, keys, global_sets, standard):
    """[(field, values, is global)] of one object."""
    client = job.client
    fields = [f for f in client.describe(name)["fields"] if f["type"] in ("picklist", "multipicklist")]
    custom = {}
    if any(f["name"].endswith("__c") for f in fields):
        try:
            custom = {custom_name(r): r["Id"] for r in client.tooling(f"SELECT Id, DeveloperName, NamespacePrefix FROM CustomField WHERE TableEnumOrId IN {in_list(keys)}")}
        except Exception as err:
            if is_fatal(err):
                raise
            job.log("warn", f"{name}: inactive values are missing, because the field details could not be read ({err})")

    def read(f):
        """The normal description leaves out inactive values. The complete list is in the field's Metadata."""
        values = [{"label": v.get("label") or v["value"], "value": v["value"], "active": v.get("active") is not False} for v in f.get("picklistValues") or []]
        try:
            if f["name"] in custom:
                more, is_global = _from_metadata(client.record("CustomField", custom[f["name"]]).get("Metadata"), global_sets)
                return f, more or values, is_global
            if not f["name"].endswith("__c") and standard["try"]:
                found = client.tooling(f"SELECT Metadata FROM FieldDefinition WHERE EntityDefinition.QualifiedApiName = '{name}' AND QualifiedApiName = '{f['name']}'")
                more, is_global = _from_metadata(found[0].get("Metadata") if found else None, global_sets)
                if more and len(more) >= len(values):
                    return f, more, is_global
        except Exception as err:
            if is_fatal(err):
                raise
            if f["name"] in custom:
                job.log("warn", f"{name}.{f['name']}: only the active values could be read ({err})")
            else:
                standard["try"] = False  # this org does not give it, so do not ask for every field
        return f, values, False

    return pool(fields, 5, read)


def export_picklists(job, path, objects, layout="single", as_csv=False):
    """
    layout: single = one list, tabs = one sheet per object, files = one file per object in a ZIP
    path: where to save (.xlsx, .csv or .zip)
    """
    client, objects = job.client, sorted(objects)
    global_sets, standard = _GlobalSets(client), {"try": True}
    try:
        keys = table_keys(client, objects)
    except Exception as err:
        if is_fatal(err):
            raise
        keys = {}
    tables, failed, empty = [], 0, 0

    for i, name in enumerate(objects):
        job.check()
        job.progress(i / len(objects) * 92, f"{name} ({i + 1} of {len(objects)})")
        try:
            found = _read_object(job, name, keys.get(name, [name]), global_sets, standard)
            if not found:
                empty += 1
                job.log("info", f"{name}: no picklist fields")
                continue
            rows, total = [], {"standard": 0, "global": 0, "dependent": 0, "custom": 0, "active": 0, "inactive": 0}
            for f, values, is_global in found:
                total["global" if is_global else "custom" if f["name"].endswith("__c") else "standard"] += 1
                total["dependent"] += bool(f.get("dependentPicklist"))
                if not values:
                    rows.append([name, f["label"], f["name"], "(no values)", "", "", yes(is_global)])
                for v in values:
                    total["active" if v["active"] else "inactive"] += 1
                    rows.append([name, f["label"], f["name"], v["label"], v["value"], "Active" if v["active"] else "Inactive", yes(is_global)])
            tables.append({"name": name, "label": client.describe(name).get("label") or name, "rows": rows, "fields": len(found), **total})
            job.log("success", f"{name}: {count(len(found), 'field')}, {count(total['active'] + total['inactive'], 'value')}")
        except Exception as err:
            if is_fatal(err):
                raise
            failed += 1
            job.log("error", f"{name}: {err}")

    if not tables:
        return result("bad" if failed else "warn", "Nothing was exported" if failed else "These objects have no picklist fields",
                      notes=["The details below say why."] if failed else ["No file was made."])

    job.progress(94, "Making the file")
    add = lambda key: sum(t[key] for t in tables)
    values = add("active") + add("inactive")
    when, now = stamp(), now_text()
    summary = sheet("Summary", "Salesforce Picklist Export - Summary",
                    f"Total Objects: {len(tables)} | Total Picklist Fields: {add('fields')} | Total Values: {values} | Export Date: {now}", SUMMARY,
                    [[n, t["label"], t["name"], t["fields"], t["standard"], t["global"], t["dependent"], t["custom"], t["active"], t["inactive"],
                      "Custom" if t["name"].endswith("__c") else "Standard"] for n, t in enumerate(tables, 1)],
                    ["", "TOTAL", ""] + [add(k) for k in ("fields", "standard", "global", "dependent", "custom", "active", "inactive")] + [""])
    one = lambda t: sheet(t["label"], f"Salesforce Picklist Export - {t['label']}", f"Object: {t['label']} ({t['name']}) | Total Records: {len(t['rows'])} | Export Date: {now}", HEADERS, t["rows"])
    every = [row for t in tables for row in t["rows"]]

    if layout == "files" or (as_csv and layout == "tabs"):
        with saving(path) as out:
            with ZipFile(out.temp) as box:
                if not as_csv:
                    box.excel(f"Summary_Picklist_{when}.xlsx", [summary])
                for t in tables:
                    name = safe_name(t["name"], f"_Picklist_{when}.{'csv' if as_csv else 'xlsx'}")
                    box.text(name, csv_text(HEADERS, t["rows"])) if as_csv else box.excel(name, [one(t)])
        saved = out.path
    elif as_csv:
        saved = write_csv(path, HEADERS, every)
    elif layout == "tabs":
        saved = write_excel(path, [summary] + [one(t) for t in tables])
    else:
        saved = write_excel(path, [summary, sheet("Picklist Data", "Salesforce Picklist Export",
                                                  f"Objects: {len(tables) + empty} | Total Picklist Values: {values} | Global Picklists: {add('global')} | Export Date: {now}", HEADERS, every)])
    return result("warn" if failed else "good", f"Finished, but {count(failed, 'object')} failed" if failed else "Your picklists are ready",
                  [("Objects", len(tables)), ("Fields", add("fields")), ("Active values", add("active")), ("Inactive values", add("inactive"))],
                  [empty and f"{count(empty, 'object has', 'objects have')} no picklist fields.",
                   not standard["try"] and "For standard fields Salesforce gave only the active values."], [saved])
