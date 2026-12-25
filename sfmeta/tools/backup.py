"""Save the records of the chosen objects as one ZIP with a CSV per object. The web version reads the same ZIP."""

import csv
import io
import json
import zipfile
from datetime import datetime, timezone

from ..core.job import result
from ..core.util import chunk, count, in_list, is_fatal
from ..files.csvs import cell
from ..files.names import saving

LEAVE_OUT = {"address", "location", "base64"}  # addresses come again as single fields; files would make the backup huge
MAX_QUERY = 12_000  # characters; Salesforce refuses longer addresses


def field_groups(names, most=MAX_QUERY):
    """Objects with very many fields need several queries. Each one has the Id, to put the lines together again."""
    groups, size = [[]], 0
    for name in names:
        if name == "Id":
            continue
        if size + len(name) + 1 > most:
            groups.append([])
            size = 0
        groups[-1].append(name)
        size += len(name) + 1
    return [["Id", *g] for g in groups]


def _optional(work):
    try:
        return work()
    except Exception as err:
        if is_fatal(err):
            raise
        return {}


def make_backup(job, path, objects):
    client = job.client
    info, user_ids = {"objects": {}, "relationships": {}}, set()
    table = [[name, "…", ""] for name in objects]
    show = lambda: job.show({"headers": ["Object", "Records", "Result"], "rows": [list(r) for r in table]})
    failed, total = 0, 0
    show()

    with saving(path) as out:
        with zipfile.ZipFile(out.temp, "w", zipfile.ZIP_DEFLATED) as box:
            for i, name in enumerate(objects):
                job.check()
                start, share = i / len(objects) * 92, 92 / len(objects)
                job.progress(start, f"{name} ({i + 1} of {len(objects)})")
                try:
                    fields = [f for f in client.describe(name)["fields"] if not f.get("deprecatedAndHidden") and f["type"] not in LEAVE_OUT]
                    groups = field_groups([f["name"] for f in fields])
                    names = groups[0] + [n for g in groups[1:] for n in g[1:]]
                    people = [names.index(f["name"]) for f in fields if f["type"] == "reference" and f.get("createable") and "User" in (f.get("referenceTo") or [])]
                    records, says = 0, lambda n, of: job.progress(start + share * min(0.95, n / max(1, of)), f"{name}: {count(n, 'record')}")
                    # Written page by page into the ZIP, so a large object does not fill the memory.
                    with box.open(f"{name}.csv", "w", force_zip64=True) as raw, io.TextIOWrapper(raw, "utf-8", newline="") as text:
                        writer = csv.writer(text)
                        writer.writerow(names)

                        def write(row):
                            user_ids.update(row[u] for u in people if str(row[u]).startswith("005"))
                            writer.writerow(row)
                        if len(groups) == 1:
                            for part, of in client.pages(f"SELECT {','.join(names)} FROM {name}"):
                                for r in part:
                                    write([cell(r.get(n)) for n in names])
                                records += len(part)
                                says(records, of)
                        else:
                            rows = {}
                            for g, group in enumerate(groups):
                                for r in client.query(f"SELECT {','.join(group)} FROM {name}", on_page=says):
                                    if g == 0:
                                        rows[r["Id"]] = [cell(r.get(n)) for n in group]
                                    elif r["Id"] in rows:
                                        rows[r["Id"]] += [cell(r.get(n)) for n in group[1:]]
                            for row in rows.values():  # a record that was deleted between two queries is left out
                                if len(row) == len(names):
                                    write(row)
                                    records += 1
                    info["objects"][name] = {"fields": names, "record_count": records, "file": f"{name}.csv"}
                    links = [{"field": f["name"], "references": to, "relationship_name": f.get("relationshipName")} for f in fields if f["type"] == "reference"
                             for to in f.get("referenceTo") or [] if to in objects and to != name]
                    if links:
                        info["relationships"][name] = links
                    total += records
                    table[i] = [name, f"{records:,}", "Done"]
                    job.log("success", f"{name}: {count(records, 'record')}, {count(len(names), 'field')}")
                except Exception as err:
                    if is_fatal(err) or isinstance(err, OSError):
                        raise
                    failed += 1
                    table[i] = [name, "", f"Failed: {err}"]
                    job.log("error", f"{name}: {err}")
                show()

            saved = list(info["objects"])
            if saved:
                # Names of record types and users, so a restore into another org can find the matching ones
                job.progress(94, "Saving record types and users")
                record_types = _optional(lambda: {r["Id"]: {"object": r["SobjectType"], "name": f"{r['NamespacePrefix'] + '__' if r.get('NamespacePrefix') else ''}{r['DeveloperName']}"}
                                                  for r in client.query(f"SELECT Id, SobjectType, DeveloperName, NamespacePrefix FROM RecordType WHERE SobjectType IN {in_list(saved)}")})
                users = _optional(lambda: {u["Id"]: u["Username"] for part in chunk(sorted(user_ids), 200) for u in client.query(f"SELECT Id, Username FROM User WHERE Id IN {in_list(part)}")})
                when = datetime.now()
                box.writestr("metadata.json", json.dumps({
                    "backup_name": f"backup_{when:%Y-%m-%d_%H-%M-%S}", "timestamp": f"{when:%Y-%m-%d_%H-%M-%S}", "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "org_instance": client.login.instance_url, **info, "record_types": record_types, "users": users}, indent=2, ensure_ascii=False))
        if not saved:
            return result("bad", "Nothing could be backed up", notes=["The details below say why."])
    return result("warn" if failed else "good", f"Backup made, but {count(failed, 'object')} failed" if failed else "Your backup is ready",
                  [("Objects", len(saved)), ("Records", total), ("Failed objects", failed)],
                  ["Keep the ZIP as it is. Restore needs all files in it.", "Files and attachments are not part of a backup. Use the page \"Files\" for them."], [out.path])
