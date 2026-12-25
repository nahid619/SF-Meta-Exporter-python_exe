"""One line per field: type, length, formula, description, history, where it is used and more."""

from ..core.job import result
from ..core.util import chunk, count, in_list, is_fatal, local_time, now_text, pool, stamp, table_keys, yes
from ..files.csvs import csv_text
from ..files.excel import ZipFile, sheet, write_excel
from ..files.names import safe_name, saving
from .field_usage import CHECKED, NOT_CHECKED, UsageReader, usage_text

HEADERS = ["Object", "Field Label", "API Name", "Data Type", "Length", "Field Type", "Required", "Picklist Values", "Formula",
           "External ID", "Track History", "Description", "Help Text", "Attributes", "Field Usage"]
MORE_HEADERS = ["Indexed", "Data Sensitivity", "Compliance", "Data Owner", "Usage Status"]
SUMMARY = ["SL", "Object Name", "Object API", "Master Object", "Total Field", "Standard Field", "Custom Field", "Object Type"]

TYPES = {
    "string": "Text", "boolean": "Checkbox", "int": "Number", "double": "Number", "long": "Number", "currency": "Currency", "percent": "Percent",
    "date": "Date", "datetime": "Date/Time", "time": "Time", "id": "ID", "picklist": "Picklist", "multipicklist": "Multi-Select Picklist",
    "email": "Email", "phone": "Phone", "url": "URL", "address": "Address", "location": "Geolocation", "encryptedstring": "Text (Encrypted)",
    "base64": "File", "combobox": "Combobox", "anyType": "Any Type", "complexvalue": "Complex Value", "datacategorygroupreference": "Data Category",
}


def is_master_detail(f):
    return f["type"] == "reference" and (f.get("relationshipOrder") is not None or bool(f.get("cascadeDelete") and not f.get("nillable")))


def _simple_type(f):
    if f["type"] == "reference":
        return "Master-Detail" if is_master_detail(f) else "Lookup"
    if f["type"] == "textarea":
        return "Rich Text Area" if f.get("extraTypeInfo") == "richtextarea" else "Long Text Area" if (f.get("length") or 0) > 255 else "Text Area"
    return "Auto Number" if f.get("autoNumber") else TYPES.get(f["type"], f["type"])


def data_type(f):
    """The name as Salesforce Setup shows it, for example Lookup(Account) or Formula (Currency)."""
    name = _simple_type(f)
    if f["type"] == "reference":
        to = f.get("referenceTo") or []
        name += f"({', '.join(to[:5])}{', …' if len(to) > 5 else ''})"
    if f.get("calculated"):
        return f"Formula ({name})" if f.get("calculatedFormula") else f"Roll-Up or Calculated ({name})"
    return name


def length_text(f):
    if f["type"] in ("string", "textarea", "encryptedstring", "email", "phone", "url"):
        return str(f["length"]) if f.get("length") else ""
    if f["type"] == "int":
        return str(f["digits"]) if f.get("digits") else ""
    if f["type"] in ("double", "currency", "percent") and f.get("precision"):
        return f"{f['precision']},{f.get('scale') or 0}"
    return ""


def field_type(f):
    """The type with its details, for example Text (255) or Lookup (User) [Owner]."""
    name = _simple_type(f)
    if f["type"] == "reference":
        way = f.get("relationshipName")
        return f"{name} ({', '.join(f.get('referenceTo') or [])})" + (f" [{way}]" if way else "")
    if f["type"] in ("picklist", "multipicklist"):
        return f"{name} ({count(sum(1 for v in f.get('picklistValues') or [] if v.get('active') is not False), 'value')})"
    size = length_text(f)
    return f"{name} ({size})" if size else name


ATTRIBUTES = [("unique", "Unique"), ("caseSensitive", "Case Sensitive"), ("autoNumber", "Auto Number"), ("calculated", "Formula"), ("cascadeDelete", "Cascade Delete"),
              ("restrictedPicklist", "Restricted Picklist"), ("encrypted", "Encrypted"), ("dependentPicklist", "Dependent Picklist"), ("filteredLookupInfo", "Filtered Lookup"),
              ("idLookup", "ID Lookup"), ("nameField", "Name Field")]
MISSING = [("filterable", "Not Filterable"), ("sortable", "Not Sortable"), ("groupable", "Not Groupable")]


def attributes(f):
    return ", ".join([text for key, text in ATTRIBUTES if f.get(key)] + [text for key, text in MISSING if f.get(key) is False])


def is_required(f):
    return bool(f.get("createable")) and not f.get("nillable") and not f.get("defaultedOnCreate") and f["type"] != "boolean"


def _owner_names(client, ids):
    names = {}
    for prefix, table in (("005", "User"), ("00G", "Group")):
        for part in chunk([i for i in ids if i.startswith(prefix)], 200):
            names.update((r["Id"], r["Name"]) for r in client.query(f"SELECT Id, Name FROM {table} WHERE Id IN {in_list(part)}"))
    return names


def _page_setup(job, objects, keys):
    """Record types, page layouts and Lightning pages of the chosen objects."""
    client, record_types, layouts, layout_fields, lightning = job.client, [], [], [], []

    def step(what, work):
        try:
            work()
        except Exception as err:
            if is_fatal(err):
                raise
            job.log("warn", f"{what} could not be read ({err})")

    for i, name in enumerate(objects):
        job.check()
        job.progress(80 + i / len(objects) * 12, f"Page setup of {name}")
        tables = in_list(keys.get(name, [name]))

        def read_types():
            for r in client.query(f"SELECT Id, Name, DeveloperName, IsActive, Description FROM RecordType WHERE SobjectType = '{name}' ORDER BY Name"):
                record_types.append([name, r["Name"], r["DeveloperName"], "Active" if r["IsActive"] else "Inactive", r.get("Description")])

        def read_layouts():
            found = client.tooling(f"SELECT Id, Name FROM Layout WHERE TableEnumOrId IN {tables} ORDER BY Name")
            for r, m in zip(found, pool(found, 5, lambda r: client.record("Layout", r["Id"]).get("Metadata") or {})):
                fields = 0
                for s in m.get("layoutSections") or []:
                    for c in s.get("layoutColumns") or []:
                        for f in c.get("layoutItems") or []:
                            if f.get("field"):
                                fields += 1
                                layout_fields.append([name, r["Name"], s.get("label"), f["field"], {"Required": "Required", "Readonly": "Read only", "Edit": "Can edit"}.get(f.get("behavior"), f.get("behavior"))])
                layouts.append([name, r["Name"], len(m.get("layoutSections") or []), fields, len(m.get("relatedLists") or [])])

        def read_lightning():
            for r in client.tooling(f"SELECT MasterLabel, DeveloperName, NamespacePrefix, Type, Description, LastModifiedDate FROM FlexiPage WHERE EntityDefinitionId IN {tables} ORDER BY MasterLabel"):
                lightning.append([name, r["MasterLabel"], r["DeveloperName"], r.get("Type"), r.get("Description"), local_time(r.get("LastModifiedDate"))])
        step(f"{name}: record types", read_types)
        step(f"{name}: page layouts", read_layouts)
        step(f"{name}: Lightning pages", read_lightning)
    return [("Record Types", ["Object", "Name", "API Name", "Status", "Description"], record_types),
            ("Page Layouts", ["Object", "Layout", "Sections", "Fields", "Related Lists"], layouts),
            ("Layout Fields", ["Object", "Layout", "Section", "Field", "On the Page"], layout_fields),
            ("Lightning Pages", ["Object", "Name", "API Name", "Type", "Description", "Last Changed"], lightning)]


def export_metadata(job, path, objects, layout="single", as_csv=False, descriptions=True, classification=False, usage=True, pages=False):
    """
    layout: single = all fields on one sheet, tabs = one sheet per object, files = one file per object in a ZIP
    A CSV export is always a ZIP with one file per object.
    """
    client, objects = job.client, sorted(objects)
    try:
        keys = table_keys(client, objects)
    except Exception as err:
        if is_fatal(err):
            raise
        keys = {}
    reader = UsageReader(job, keys) if usage else None
    # A column that was not asked for is left out. Empty, it would look like "no".
    left_out = set() if descriptions else {"Track History", "Description"}
    left_out |= set() if usage else {"Field Usage"}
    everything = HEADERS + (MORE_HEADERS if classification else [])
    wanted = [i for i, h in enumerate(everything) if h not in left_out]
    headers = [everything[i] for i in wanted]
    columns = (["Description", "IsFieldHistoryTracked"] if descriptions else []) + (["IsIndexed", "SecurityClassification", "ComplianceGroup", "BusinessStatus", "BusinessOwnerId"] if classification else [])
    tables, owners, failed, no_details = [], set(), 0, 0

    for i, name in enumerate(objects):
        job.check()
        job.progress(i / len(objects) * (78 if pages else 92), f"{name} ({i + 1} of {len(objects)})")
        try:
            described = client.describe(name)
            fields, details, refused = described["fields"], {}, False
            if columns:
                try:
                    found = client.tooling(f"SELECT QualifiedApiName, {', '.join(columns)} FROM FieldDefinition WHERE EntityDefinition.QualifiedApiName = '{name}'")
                    details = {r["QualifiedApiName"]: r for r in found}
                except Exception as err:
                    if is_fatal(err):
                        raise
                    no_details, refused = no_details + 1, True
                    job.log("warn", f"{name}: descriptions and extra columns are missing, because Salesforce refused them ({err})")
            used = reader.read(name, fields) if reader else {}
            rows = []
            for f in fields:
                d = details.get(f["name"], {})
                if d.get("BusinessOwnerId"):
                    owners.add(d["BusinessOwnerId"])
                row = [name, f.get("label"), f["name"], data_type(f), length_text(f), field_type(f), yes(is_required(f)),
                       ", ".join(v.get("label") or v["value"] for v in f.get("picklistValues") or [] if v.get("active") is not False), f.get("calculatedFormula"),
                       yes(f.get("externalId")), "Unknown" if refused else yes(d.get("IsFieldHistoryTracked")), d.get("Description"), f.get("inlineHelpText"), attributes(f),
                       usage_text(used.get(f["name"].lower())) if reader else "",
                       "Unknown" if refused else yes(d.get("IsIndexed")), d.get("SecurityClassification"), (d.get("ComplianceGroup") or "").replace(";", ", "), d.get("BusinessOwnerId"), d.get("BusinessStatus")]
                rows.append([row[c] for c in wanted])
            masters = dict.fromkeys(to for f in fields if is_master_detail(f) for to in f.get("referenceTo") or [])
            tables.append({"name": name, "label": described.get("label") or name, "rows": rows, "masters": list(masters), "custom": sum(1 for f in fields if f["name"].endswith("__c"))})
            job.log("success", f"{name}: {count(len(rows), 'field')}")
        except Exception as err:
            if is_fatal(err):
                raise
            failed += 1
            job.log("error", f"{name}: {err}")
    if not tables:
        return result("bad", "Nothing was exported", notes=["The details below say why."])

    if owners:
        try:
            names, at = _owner_names(client, owners), headers.index("Data Owner")
            for row in (r for t in tables for r in t["rows"]):
                row[at] = names.get(row[at], row[at])
        except Exception as err:
            if is_fatal(err):
                raise

    extra = _page_setup(job, [t["name"] for t in tables], keys) if pages else []
    if usage:
        extra.append(("About Field Usage", ["Checked?", "Place"], [["Checked", p] for p in CHECKED] + [["NOT checked", p] for p in NOT_CHECKED]
                      + [["Could not be read this time", p] for p in sorted(reader.missing)]))

    def label_of(name):
        try:
            return client.describe(name).get("label") or name
        except Exception as err:
            if is_fatal(err):
                raise
            return name

    job.progress(94, "Making the file")
    total, when, now = sum(len(t["rows"]) for t in tables), stamp(), now_text()
    custom = sum(t["custom"] for t in tables)
    summary = sheet("Summary", "Salesforce Metadata Export - Summary", f"Total Objects: {len(tables)} | Total Fields: {total} | Export Date: {now}", SUMMARY,
                    [[n, t["label"], t["name"], ", ".join(label_of(m) for m in t["masters"]), len(t["rows"]), len(t["rows"]) - t["custom"], t["custom"],
                      "Custom" if t["name"].endswith("__c") else "Standard"] for n, t in enumerate(tables, 1)],
                    ["", "TOTAL", "", "", total, total - custom, custom, ""])
    one = lambda t: sheet(t["label"], f"Salesforce Metadata Export - {t['label']}", f"Object: {t['label']} ({t['name']}) | Total Records: {len(t['rows'])} | Export Date: {now}", headers, t["rows"])
    more = [sheet(title, f"Salesforce Metadata Export - {title}", f"Total Records: {len(rows)} | Export Date: {now}", heads, rows) for title, heads, rows in extra]

    if as_csv or layout == "files":
        with saving(path) as out:
            with ZipFile(out.temp) as box:
                if not as_csv:
                    box.excel(f"Summary_Metadata_{when}.xlsx", [summary])
                for t in tables:
                    name = safe_name(t["name"], f"_Metadata_{when}.{'csv' if as_csv else 'xlsx'}")
                    box.text(name, csv_text(headers, t["rows"])) if as_csv else box.excel(name, [one(t)])
                for (title, heads, rows), s in zip(extra, more):
                    box.text(f"{title}.csv", csv_text(heads, rows)) if as_csv else box.excel(f"{title}.xlsx", [s])
        saved = out.path
    elif layout == "tabs":
        saved = write_excel(path, [summary] + [one(t) for t in tables] + more)
    else:
        saved = write_excel(path, [summary, sheet("Metadata", "Salesforce Metadata Export", f"Objects: {len(tables)} | Total Fields: {total} | Export Date: {now}", headers,
                                                  [r for t in tables for r in t["rows"]])] + more)
    return result("warn" if failed or no_details else "good", f"Finished, but {count(failed, 'object')} failed" if failed else "Your field list is ready",
                  [("Objects", len(tables)), ("Fields", total)] + [(title, len(rows)) for title, _, rows in extra if title != "About Field Usage"],
                  [usage and "\"Nothing found\" does not mean that a field is unused. Reports, list views and integrations are not checked.",
                   no_details and f"Descriptions could not be read for {count(no_details, 'object')}."], [saved])
