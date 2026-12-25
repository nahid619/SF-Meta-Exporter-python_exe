"""Who can see and change what: profiles, permission sets and permission set groups."""

from ..core.job import result
from ..core.util import count, dig, in_list, is_fatal, now_text, yes
from ..files.excel import sheet, write_excel

PARENT = "Parent.Id, Parent.Label, Parent.Name, Parent.IsOwnedByProfile, Parent.Profile.Name, Parent.Type"


def _holder(parent, users):
    if parent.get("IsOwnedByProfile"):
        kind, name = "Profile", dig(parent, "Profile", "Name") or parent["Name"]
    else:
        kind, name = "Permission Set Group" if parent.get("Type") == "Group" else "Permission Set", parent.get("Label") or parent["Name"]
    return {"id": parent["Id"], "kind": kind, "name": name, "users": users.get(parent["Id"], 0)}


def export_permissions(job, path, objects, fields=True, only_used=False):
    """only_used: leave out profiles and permission sets that no active user has"""
    client, objects = job.client, sorted(objects)
    job.progress(2, "Counting users")
    users, users_known = {}, True
    try:
        # A profile is stored as a hidden permission set, so this one question covers both.
        for r in client.query("SELECT PermissionSetId, COUNT(Id) n FROM PermissionSetAssignment WHERE Assignee.IsActive = true GROUP BY PermissionSetId"):
            users[r["PermissionSetId"]] = r["n"]
    except Exception as err:
        if is_fatal(err):
            raise
        users_known = False
        job.log("warn", f"The number of users could not be read ({err})")
    keep = lambda h: not only_used or not users_known or h["users"] > 0

    job.progress(8, "Reading object permissions")
    ask = lambda more: client.query(f"SELECT {PARENT}, SobjectType, PermissionsRead, PermissionsCreate, PermissionsEdit, PermissionsDelete, PermissionsViewAllRecords, "
                                    f"PermissionsModifyAllRecords{more} FROM ObjectPermissions WHERE SobjectType IN {in_list(objects)} ORDER BY SobjectType")
    view_all = True
    try:
        found = ask(", PermissionsViewAllFields")
    except Exception as err:
        if is_fatal(err):
            raise
        view_all, found = False, ask("")  # an org without "View All Fields"
    lines = [(r, _holder(r["Parent"], users)) for r in found]
    lines = sorted(((r, h) for r, h in lines if keep(h)), key=lambda x: (x[0]["SobjectType"], x[1]["kind"], x[1]["name"].lower()))
    job.log("success", f"Object permissions: {len(lines)}")
    now = now_text()
    rights = ["PermissionsRead", "PermissionsCreate", "PermissionsEdit", "PermissionsDelete", "PermissionsViewAllRecords", "PermissionsModifyAllRecords"] + (["PermissionsViewAllFields"] if view_all else [])
    sheets = [sheet("Object Permissions", "Who can use these objects", f"Profiles, permission sets and permission set groups | Export Date: {now}",
                    ["Object", "Type", "Name"] + (["Active Users"] if users_known else []) + ["Read", "Create", "Edit", "Delete", "View All", "Modify All"] + (["View All Fields"] if view_all else []),
                    [[r["SobjectType"], h["kind"], h["name"]] + ([h["users"]] if users_known else []) + [yes(r.get(k)) for k in rights] for r, h in lines])]

    failed, field_count = 0, 0
    strong = sum(1 for r, _ in lines if r.get("PermissionsModifyAllRecords"))
    for i, name in enumerate(objects if fields else []):
        job.check()
        job.progress(15 + i / len(objects) * 75, f"Field permissions of {name}")
        try:
            described = client.describe(name)
            found = client.query(f"SELECT {PARENT}, Field, PermissionsRead, PermissionsEdit FROM FieldPermissions WHERE SobjectType = '{name}'")
            holders, cells, has_rules = {}, {}, set()
            for r in found:
                field, h = r["Field"].split(".")[-1].lower(), _holder(r["Parent"], users)
                has_rules.add(field)
                if keep(h):
                    holders[h["id"]] = h
                    cells[field, h["id"]] = "Edit" if r["PermissionsEdit"] else "Read" if r["PermissionsRead"] else ""
            columns = sorted(holders.values(), key=lambda h: (h["kind"], h["name"].lower()))
            rows = []
            for f in described["fields"]:
                key = f["name"].lower()
                fixed = not f.get("permissionable") and key not in has_rules
                rows.append([f.get("label"), f["name"], "No field permission: follows the object" if fixed else ""] + [cells.get((key, h["id"]), "") for h in columns])
            field_count += len(rows)
            sheets.append(sheet(name, f"Fields of {name}: who can read or edit them", "Edit = can read and change | Read = can only read | empty = no access",
                                ["Field Label", "Field", "Note"] + [f"{h['name']} ({h['kind']})" for h in columns], rows))
            job.log("success", f"{name}: {count(len(rows), 'field')}, {count(len(columns), 'profile or permission set', 'profiles and permission sets')}")
        except Exception as err:
            if is_fatal(err):
                raise
            failed += 1
            job.log("error", f"{name}: {err}")

    job.progress(94, "Making the file")
    sheets.append(sheet("Summary", "Permissions export", f"{job.org} | Export Date: {now}", ["About", "Details"], [
        ["Objects", ", ".join(objects)], ["Good to know", "A user gets everything from the profile and all permission sets together."],
        ["Good to know", "Sharing rules and record access are not in this file. A muting permission set in a group can take rights away; the group line already shows the result."]]))
    saved = write_excel(path, sheets)
    return result("warn" if failed else "good", f"Finished, but {count(failed, 'object')} failed" if failed else "Your permissions list is ready",
                  [("Objects", len(objects)), ("Profiles and sets", len({h["id"] for _, h in lines}))] + ([("Fields", field_count)] if fields else []) + [("Can modify all", strong)],
                  [strong and "\"Can modify all\" counts the profiles and permission sets that can change and delete every record of an object. Keep this number small.",
                   "Sharing rules are not included. They decide which records a user sees."], [saved])
