"""The differences between two orgs."""

import threading

from ..core.util import count, dig, in_list, is_fatal, now_text, pool, table_keys
from ..files.excel import sheet, write_excel
from .metadata import data_type


def _facts(f):
    """Field settings that are compared."""
    is_text = f["type"] in ("string", "textarea", "encryptedstring")
    return {"Type": data_type(f), "Label": f.get("label") or "", "Length": str(f.get("length")) if is_text else f"{f['precision']}, {f.get('scale')}" if f.get("precision") else "",
            "Required": "Yes" if f.get("nillable") is False and f["type"] != "boolean" else "No", "Unique": "Yes" if f.get("unique") else "No", "External ID": "Yes" if f.get("externalId") else "No",
            "Formula": f.get("calculatedFormula") or "", "Help text": f.get("inlineHelpText") or ""}


class _Side:
    """One of the two orgs."""

    def __init__(self, client, objects):
        self.client, self.lock, self.flow_list = client, threading.Lock(), None
        try:
            self.keys = table_keys(client, objects)
        except Exception as err:
            if is_fatal(err):
                raise
            self.keys = {}

    def flows(self):
        """Read once per org, not once per object."""
        with self.lock:
            if self.flow_list is None:
                self.flow_list = self.client.query("SELECT ApiName, Label, ActiveVersionId, TriggerType, RecordTriggerType, TriggerObjectOrEvent.QualifiedApiName FROM FlowDefinitionView")
        return self.flow_list

    def read(self, name, picklists, automation):
        """(parts, problems) or None when the object is not there. parts: kind → {name: facts}"""
        client = self.client
        try:
            described = client.describe(name)
        except Exception as err:
            if is_fatal(err):
                raise
            return None
        parts = {"Object": {name: {"Label": described.get("label") or ""}}, "Field": {f["name"]: _facts(f) for f in described["fields"]}, "Picklist value": {}}
        if picklists:
            parts["Picklist value"] = {f"{f['name']}: {v['value']}": {"Label": v.get("label") or ""} for f in described["fields"] for v in f.get("picklistValues") or [] if v.get("active")}
        problems, clean = [], lambda text: (text or "").replace("\r\n", "\n").strip()

        def rules():
            found = client.tooling(f"SELECT Id, ValidationName, Active, ErrorMessage FROM ValidationRule WHERE EntityDefinition.QualifiedApiName = '{name}'")
            details = pool(found, 5, lambda r: client.record("ValidationRule", r["Id"]).get("Metadata") or {})
            return {r["ValidationName"]: {"Active": "Yes" if r["Active"] else "No", "Formula": clean(m.get("errorConditionFormula")), "Message": r.get("ErrorMessage") or ""} for r, m in zip(found, details)}
        steps = {"Record type": lambda: {r["DeveloperName"]: {"Label": r["Name"], "Active": "Yes" if r["IsActive"] else "No"}
                                         for r in client.query(f"SELECT DeveloperName, Name, IsActive FROM RecordType WHERE SobjectType = '{name}'")}}
        if automation:
            steps["Validation rule"] = rules
            steps["Apex trigger"] = lambda: {r["Name"]: {"Active": "Yes" if r["Status"] == "Active" else "No", "Code": clean(r.get("Body"))}
                                             for r in client.tooling(f"SELECT Name, Status, Body FROM ApexTrigger WHERE TableEnumOrId IN {in_list(self.keys.get(name, [name]))}")}
            steps["Record-triggered flow"] = lambda: {f["ApiName"]: {"Label": f.get("Label") or "", "Active": "Yes" if f.get("ActiveVersionId") else "No",
                                                                     "Trigger": " ".join(x for x in (f.get("TriggerType"), f.get("RecordTriggerType")) if x)}
                                                      for f in self.flows() if dig(f, "TriggerObjectOrEvent", "QualifiedApiName") == name}
        for kind, work in steps.items():
            try:
                parts[kind] = work()
            except Exception as err:
                if is_fatal(err):
                    raise
                problems.append(kind)
        return parts, problems


def differences(kind, a, b):
    """Compare two sets of facts. Only differences come back."""
    left, right = ({name.lower(): (name, facts) for name, facts in side.items()} for side in (a, b))
    rows = []
    for key in sorted({*left, *right}):
        if key not in right:
            rows.append({"kind": kind, "name": left[key][0], "state": "onlyA", "what": "", "a": "Yes", "b": ""})
        elif key not in left:
            rows.append({"kind": kind, "name": right[key][0], "state": "onlyB", "what": "", "a": "", "b": "Yes"})
        else:
            name, facts, other = left[key][0], left[key][1], right[key][1]
            rows += [{"kind": kind, "name": name, "state": "different", "what": what, "a": facts[what], "b": other.get(what, "")} for what in facts if facts[what] != other.get(what, "")]
    return rows


def compare_orgs(job, objects, second, picklists=True, automation=True):
    """second: the Client of the other org. Gives {"rows", "same", "problems"}."""
    second = second.using(job.cancel, lambda text: job.log("warn", text))
    a_side, b_side = pool([job.client, second], 2, lambda c: _Side(c, objects))
    rows, same, problems, lock, done = [], [], [], threading.Lock(), [0]

    def one(name):
        a, b = pool([a_side, b_side], 2, lambda side: side.read(name, picklists, automation))
        found, trouble = [], []
        if a is None or b is None:
            if a is None and b is None:
                trouble.append(f"{name}: not found in both orgs")
            else:
                found = [{"kind": "Object", "name": name, "state": "onlyB" if a is None else "onlyA", "what": "", "a": "" if a is None else "Yes", "b": "" if b is None else "Yes"}]
        else:
            found = [d for kind in a[0] if kind in b[0] for d in differences(kind, a[0][kind], b[0][kind])]
            trouble = [f"{name}: {kind.lower()}s could not be read in both orgs" for kind in dict.fromkeys(a[1] + b[1])]
        with lock:
            rows.extend({"object": name, **d} for d in found)
            problems.extend(trouble)
            if not found and not trouble:
                same.append(name)
            done[0] += 1
            n = done[0]
        job.progress(n / len(objects) * 100, f"{n} of {count(len(objects), 'object')}")
        job.log("info" if found else "success", f"{name}: {count(len(found), 'difference') if found else 'the same'}")
    pool(objects, 3, one)
    rows.sort(key=lambda r: (r["object"].lower(), r["kind"], r["name"].lower()))
    return {"rows": rows, "same": sorted(same), "problems": problems}


def save_compare(path, rows, name_a, name_b):
    state = {"onlyA": f"Only in {name_a}", "onlyB": f"Only in {name_b}", "different": "Different"}
    return write_excel(path, [sheet("Differences", f"{name_a} compared with {name_b}", f"{count(len(rows), 'difference')} | Export Date: {now_text()}",
                                    ["Object", "Type", "Name", "Result", "What", name_a, name_b], [[r["object"], r["kind"], r["name"], state[r["state"]], r["what"], r["a"], r["b"]] for r in rows])])
