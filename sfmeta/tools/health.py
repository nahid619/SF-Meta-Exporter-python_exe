"""Checks of the org: old versions, test coverage, limits and more. They only read."""

from ..core.util import count, dig, is_fatal, now_text, table_names
from ..files.excel import sheet, write_excel

OLD_API = 50  # more than five years old
TONES = {"good": "Good", "warn": "Look at this", "bad": "Needs work", "info": "Not known"}


def _check(tone, text, headers=(), rows=()):
    return {"tone": tone, "text": text, "headers": list(headers), "rows": list(rows)}


def _old_versions(client):
    kinds = [("Apex class", "Name", "ApexClass WHERE NamespacePrefix = null"), ("Apex trigger", "Name", "ApexTrigger WHERE NamespacePrefix = null"),
             ("Flow", "MasterLabel", "Flow WHERE Status = 'Active'"), ("Visualforce page", "Name", "ApexPage WHERE NamespacePrefix = null"),
             ("Lightning web component", "DeveloperName", "LightningComponentBundle WHERE NamespacePrefix = null"), ("Aura component", "DeveloperName", "AuraDefinitionBundle WHERE NamespacePrefix = null")]
    rows, skipped, total = [], [], 0
    for kind, name, source in kinds:
        try:
            found = client.tooling(f"SELECT {name}, ApiVersion FROM {source}")
        except Exception as err:
            if is_fatal(err):
                raise
            skipped.append(kind)
            continue
        total += len(found)
        rows += [[kind, r[name], r["ApiVersion"]] for r in found if r.get("ApiVersion") and r["ApiVersion"] < OLD_API]
    rows.sort(key=lambda r: r[2])
    if len(skipped) == len(kinds):
        return _check("info", "Your user may not read this.")
    text = f"{len(rows)} of {count(total, 'item')} use a version below {OLD_API}. Raise the version and test again, the oldest first." if rows else f"All {count(total, 'item')} use version {OLD_API} or newer."
    return _check("good" if not rows else "bad" if rows[0][2] <= 40 else "warn", text + (f" Not checked: {', '.join(skipped)}." if skipped else ""), ["Type", "Name", "API Version"], rows)


def _coverage(client):
    org = client.tooling("SELECT PercentCovered FROM ApexOrgWideCoverage")
    found = client.tooling("SELECT ApexClassOrTrigger.Name, NumLinesCovered, NumLinesUncovered FROM ApexCodeCoverageAggregate")
    if not found:
        return _check("info", "There are no test results yet. Run all tests in Setup, then check again.")
    rows = []
    for r in found:
        lines = r["NumLinesCovered"] + r["NumLinesUncovered"]
        percent = int(r["NumLinesCovered"] / lines * 100 + 0.5) if lines else 100
        if percent < 75:
            rows.append([dig(r, "ApexClassOrTrigger", "Name", default=""), percent, r["NumLinesUncovered"]])
    rows.sort(key=lambda r: r[1])
    percent = (org[0].get("PercentCovered") if org else 0) or 0
    text = f"The org has {percent}% coverage from its last tests. Salesforce needs 75% to deploy to production."
    return _check("bad" if percent < 75 else "warn" if rows else "good", text + (f" {count(len(rows), 'class or trigger is', 'classes and triggers are')} below that." if rows else ""),
                  ["Class or Trigger", "Coverage %", "Lines Not Covered"], rows)


def _several_triggers(client):
    found = client.tooling("SELECT Name, TableEnumOrId FROM ApexTrigger WHERE Status = 'Active' AND NamespacePrefix = null")
    to_name, groups = table_names(client, [r["TableEnumOrId"] for r in found]), {}
    for r in found:
        groups.setdefault(to_name(r["TableEnumOrId"]), []).append(r["Name"])
    rows = sorted(([o, len(names), ", ".join(names)] for o, names in groups.items() if len(names) > 1), key=lambda r: -r[1])
    return _check("warn" if rows else "good", f"{count(len(rows), 'object has', 'objects have')} more than one active trigger. Salesforce does not promise in which order they run." if rows
                  else "No object has more than one active trigger.", ["Object", "Triggers", "Names"], rows)


def _old_automation(client):
    rules = client.tooling("SELECT Name FROM WorkflowRule WHERE NamespacePrefix = null")
    old = [r for r in client.query("SELECT Label, ActiveVersionId FROM FlowDefinitionView WHERE ProcessType = 'Workflow' AND NamespacePrefix = null") if r.get("ActiveVersionId")]
    rows = [["Workflow rule", r["Name"]] for r in rules] + [["Active process (Process Builder)", r["Label"]] for r in old]
    return _check("warn" if rows else "good", f"{count(len(rules), 'workflow rule')} and {count(len(old), 'active process', 'active processes')}. They still run, but Salesforce ended support in December 2025. "
                  "Plan to move them to flows." if rows else "No workflow rules or active processes.", ["Type", "Name"], rows)


def _limits(client):
    limits = client.limits()
    names = {"DataStorageMB": "Data storage (MB)", "FileStorageMB": "File storage (MB)", "DailyApiRequests": "API requests in 24 hours", "DailyAsyncApexExecutions": "Async Apex in 24 hours",
             "DailyWorkflowEmails": "Workflow emails today", "SingleEmail": "Single emails today"}
    rows = []
    for key, label in names.items():
        most = dig(limits, key, "Max", default=0)
        if most > 0:
            used = most - limits[key]["Remaining"]
            rows.append([label, used, most, int(used / most * 100 + 0.5)])
    rows.sort(key=lambda r: -r[3])
    if not rows:
        return _check("info", "Salesforce did not give the limits.")
    label, percent = rows[0][0], rows[0][3]
    return _check("bad" if percent >= 95 else "warn" if percent >= 80 else "good", f"{label} is {percent}% full." if percent >= 80 else f"Nothing is close to its limit. The highest is {label} with {percent}%.",
                  ["Limit", "Used", "Allowed", "Used %"], rows)


CHECKS = [("Old API versions", _old_versions), ("Test coverage", _coverage), ("Several triggers on one object", _several_triggers), ("Old automation", _old_automation), ("Storage and API use", _limits)]


def check_health(job):
    """Runs all checks. A check that your user may not run does not stop the others."""
    results = []
    for i, (title, check) in enumerate(CHECKS):
        job.check()
        job.progress(i / len(CHECKS) * 100, f"Checking: {title.lower()}")
        try:
            found = check(job.client)
        except Exception as err:
            if is_fatal(err):
                raise
            found = _check("info", f"This could not be checked: {err}")
            job.log("warn", f"{title}: {err}")
        results.append({"title": title, **found})
        job.show(list(results))
    return results


def check_broken_apex(job):
    """Asks Salesforce to compile the Apex it marked as invalid. Needs API 68 and the permission Author Apex."""
    job.progress(10, "Salesforce is compiling the invalid Apex")
    answer = job.client.compile()
    broken = [r for r in answer.get("results") or [] if r.get("success") is False]
    rows = [[f"{r['namespace']}__{r['name']}" if r.get("namespace") else r.get("name") or "", p.get("line") if p.get("line") is not None else "", p.get("message") or "No details from Salesforce"]
            for r in broken for p in r.get("problems") or [{}]]
    fine = answer.get("status") == "OK" and not rows
    return {"title": "Broken Apex", **_check("good" if fine else "bad", "All Apex classes and triggers compile." if fine else f"{count(len(broken), 'class or trigger does', 'classes and triggers do')} not compile.",
                                             ["Name", "Line", "Problem"], rows)}


def save_health(path, results, org):
    return write_excel(path, [sheet("Overview", f"Health check of {org}", f"Export Date: {now_text()}", ["Check", "Result", "Details"], [[r["title"], TONES[r["tone"]], r["text"]] for r in results])]
                       + [sheet(r["title"], r["title"], r["text"], r["headers"], r["rows"]) for r in results if r["rows"]])
