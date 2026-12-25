"""Turn validation rules, workflow rules, flows and Apex triggers on or off."""

from ..core.job import result
from ..core.metadata_api import trigger_zip
from ..core.util import Cancelled, chunk, count, dig, in_list, is_fatal, pool, table_names

TYPES = {
    "ValidationRule": ("Validation rule", "Validation rules"), "WorkflowRule": ("Workflow rule", "Workflow rules"),
    "Flow": ("Flow", "Flows"), "ApexTrigger": ("Apex trigger", "Apex triggers"),
}


def _name(r, name):
    return f"{r['NamespacePrefix'] + '__' if r.get('NamespacePrefix') else ''}{name}"


def _item(kind, r, name, active, on_object="", info="", locked="", version=0):
    return {"id": r["Id"], "type": kind, "name": name, "object": on_object, "active": active, "info": info, "locked": locked, "version": version}


def _validation_rules(client, progress):
    return [_item("ValidationRule", r, _name(r, r["ValidationName"]), bool(r["Active"]), dig(r, "EntityDefinition", "QualifiedApiName", default=""), r.get("ErrorMessage") or "")
            for r in client.tooling("SELECT Id, Active, ValidationName, NamespacePrefix, EntityDefinition.QualifiedApiName, ErrorMessage FROM ValidationRule")]


def _workflow_rules(client, progress):
    """A workflow rule does not say in a list whether it is on. That is in the Metadata, one rule at a time."""
    found = client.tooling("SELECT Id, Name, NamespacePrefix, TableEnumOrId FROM WorkflowRule")
    to_name, done = table_names(client, [r["TableEnumOrId"] for r in found]), []

    def read(r):
        item = _item("WorkflowRule", r, _name(r, r["Name"]), False, to_name(r["TableEnumOrId"]))
        try:
            data = client.record("WorkflowRule", r["Id"]).get("Metadata")
            if not data:
                raise ValueError("no details")
            item["active"], item["info"] = data.get("active") is True, data.get("description") or ""
        except Exception as err:
            if is_fatal(err):
                raise
            item["locked"] = "Its state could not be read"
        done.append(1)
        progress(len(done), len(found))
        return item
    return pool(found, 6, read)


def _flows(client, progress):
    found = client.tooling("SELECT Id, DeveloperName, NamespacePrefix, MasterLabel, ActiveVersionId, LatestVersionId FROM FlowDefinition")
    versions, objects = {}, {}
    for part in chunk(dict.fromkeys(v for d in found for v in (d.get("ActiveVersionId"), d.get("LatestVersionId")) if v), 200):
        versions.update((v["Id"], v) for v in client.tooling(f"SELECT Id, MasterLabel, VersionNumber, ProcessType FROM Flow WHERE Id IN {in_list(part)}"))
    try:
        for v in client.query("SELECT ApiName, NamespacePrefix, TriggerObjectOrEvent.QualifiedApiName FROM FlowDefinitionView"):
            objects[v["ApiName"]] = dig(v, "TriggerObjectOrEvent", "QualifiedApiName", default="")
    except Exception as err:
        if is_fatal(err):
            raise
    items = []
    for d in found:
        active, latest = versions.get(d.get("ActiveVersionId")), versions.get(d.get("LatestVersionId"))
        shown = active or latest
        info = []
        if shown:
            newer = active and latest and active["VersionNumber"] != latest["VersionNumber"]
            info.append(f"Version {shown['VersionNumber']}" + (f" is on, version {latest['VersionNumber']} is newer" if newer else ""))
            if shown.get("ProcessType") == "Workflow":
                info.append("Process Builder")
        items.append(_item("Flow", d, (shown or {}).get("MasterLabel") or d.get("MasterLabel") or d["DeveloperName"], bool(d.get("ActiveVersionId")),
                           objects.get(d["DeveloperName"]) or objects.get(_name(d, d["DeveloperName"])) or "", ", ".join(info),
                           "" if shown else "It has no version that can be read", (shown or {}).get("VersionNumber", 0)))
    return items


def _triggers(client, progress):
    found = client.tooling("SELECT Id, Name, NamespacePrefix, TableEnumOrId, Status FROM ApexTrigger")
    to_name = table_names(client, [r["TableEnumOrId"] for r in found])
    return [_item("ApexTrigger", r, _name(r, r["Name"]), r["Status"] == "Active", to_name(r["TableEnumOrId"]),
                  locked="It belongs to an installed package" if r.get("NamespacePrefix") else "") for r in found]


LOADERS = {"ValidationRule": _validation_rules, "WorkflowRule": _workflow_rules, "Flow": _flows, "ApexTrigger": _triggers}


def load_items(job, kinds=None):
    """(items, problems). kinds: only these types, for Reload."""
    kinds = kinds or list(TYPES)
    items, problems = [], []
    for i, kind in enumerate(kinds):
        job.check()
        label, share = TYPES[kind][1], 100 / len(kinds)
        job.progress(i * share, f"Loading {label.lower()}")
        try:
            found = LOADERS[kind](job.client, lambda n, of: job.progress((i + n / of) * share, f"Loading {label.lower()}: {n} of {of}"))
            items += found
            job.log("success", f"{label}: {len(found)}")
        except Exception as err:
            if is_fatal(err):
                raise
            problems.append(f"{label} could not be loaded: {err}")
            job.log("error", problems[-1])
    items.sort(key=lambda i: (i["object"].lower(), i["name"].lower()))
    return items, problems


def deploy_changes(job, changes, pause=3):
    """
    changes: items with the wanted state in "active".
    result["done"]: {id: "" when it worked, or the problem}
    """
    client = job.client
    fast = [c for c in changes if c["type"] != "ApexTrigger"]
    slow = [c for c in changes if c["type"] == "ApexTrigger"]
    done, ended = {}, None
    word = lambda c: "on" if c["active"] else "off"

    def report(c, problem=""):
        done[c["id"]] = problem
        job.log("error" if problem else "success", f"{c['name']}: {problem}" if problem else f"{c['name']} is {word(c)}")
    lost = "The answer got lost. Press Reload to see its state."

    for c in fast:
        if job.cancel.is_set() or ended:
            break
        job.progress(len(done) / len(changes) * 90, f"Switching {word(c)}: {c['name']}")
        try:
            client.switch_item("FlowDefinition" if c["type"] == "Flow" else c["type"], c["id"], c["active"], c.get("version", 0))
            report(c)
        except Cancelled:
            break
        except Exception as err:
            if is_fatal(err):
                ended = err
            report(c, lost if getattr(err, "code", "") == "UNCERTAIN" else str(err))

    if slow and not job.cancel.is_set() and not ended:
        job.progress(len(done) / len(changes) * 90, f"Sending {count(len(slow), 'Apex trigger')} to Salesforce")
        try:
            deploy_id = client.start_deploy(trigger_zip(client, [(c["id"], c["active"]) for c in slow]))
            job.log("info", f"Salesforce is working on the triggers (deployment {deploy_id})")
            # After Stop we still wait for Salesforce's final word, so the result is always known.
            watcher, asked = client.using(), False
            while True:
                watcher.cancel.wait(pause)
                if job.cancel.is_set() and not asked:
                    asked = True
                    job.log("warn", "Asking Salesforce to stop the triggers")
                    try:
                        watcher.cancel_deploy(deploy_id)
                    except Exception as err:
                        job.log("warn", f"Salesforce did not stop it: {err}")
                state = watcher.deploy_state(deploy_id)
                job.progress(92, "Apex triggers: " + (f"{state['tests_run']} of {count(state['tests_all'], 'test')} finished" if state["tests_all"] else "Salesforce is working"))
                if state["done"]:
                    break

            def reason(c):
                own = next((text for name, text in state["problems"] if name == c["name"]), "")
                if own or state["status"] == "Canceled":
                    return own or "Stopped before it was changed."
                return "; ".join(f"{name}: {text}" for name, text in state["problems"][:3]) or state["error"] or f"Salesforce ended with \"{state['status']}\"."
            # Look at the triggers themselves: only their real state counts.
            now = {r["Id"]: r["Status"] == "Active" for r in watcher.tooling(f"SELECT Id, Status FROM ApexTrigger WHERE Id IN {in_list(c['id'] for c in slow)}")}
            for c in slow:
                report(c, "" if now.get(c["id"]) == c["active"] else reason(c))
        except Cancelled:
            pass
        except Exception as err:
            if is_fatal(err):
                ended = err
            for c in slow:
                if c["id"] not in done:
                    report(c, lost if getattr(err, "code", "") == "UNCERTAIN" else str(err))

    bad = sum(1 for p in done.values() if p)
    ok, left = len(done) - bad, len(changes) - len(done)
    title = "Stopped" if job.cancel.is_set() else "Finished, but some items did not change" if bad or left else "All changes are live"
    return result(("warn" if ok else "bad") if bad or left else "good", title, [("Changed", ok), ("Failed", bad), ("Not done", left)],
                  [ended and str(ended)], done=done)
