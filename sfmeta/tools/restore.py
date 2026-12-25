"""
Restore: put a backup into the connected org.

  read_backup()    read the ZIP
  check_restore()  the preview: only reads, says what will happen
  run_restore()    inserts the records

A lookup can point to a record that is not inserted yet: a parent Account further down the same file, or two
objects that point at each other. Those lookups are left empty first and filled in at the end.
"""

import csv
import io
import json
import re
import zipfile

from ..core.job import result
from ..core.util import ID, Cancelled, OrgError, chunk, count, id15, in_list, is_fatal
from .metadata import is_required

BATCH_ROWS = 200  # Salesforce's limit for one call
BATCH_BYTES = 5_000_000
NUMBERS = {"int", "double", "currency", "percent", "long"}
NOT_OURS = "This ZIP is not a backup from this app: metadata.json is missing or damaged."

csv.field_size_limit(2 ** 31 - 1)


def read_backup(path):
    """{"metadata", "tables": {object: {"headers", "rows", "id"}}, "missing"}. "id" is the column of the Id, or -1."""
    try:
        box = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as err:
        raise OrgError("This file is not a ZIP or it is damaged.") from err
    with box:
        def find(name):
            return next((n for n in box.namelist() if n == name), None) or next((n for n in box.namelist() if n.endswith("/" + name)), None)
        try:
            metadata = json.loads(box.read(find("metadata.json")).decode("utf-8-sig"))
            if not isinstance(metadata.get("objects"), dict):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError, zipfile.BadZipFile) as err:
            raise OrgError(NOT_OURS) from err
        tables, missing = {}, []
        for name in metadata["objects"]:
            file = re.match(r"^[A-Za-z]\w*$", name) and find(f"{name}.csv")
            if not file:
                missing.append(name)
                continue
            try:
                with box.open(file) as raw:
                    rows = [r for r in csv.reader(io.TextIOWrapper(raw, "utf-8-sig", newline=""))]
            except (zipfile.BadZipFile, UnicodeDecodeError, csv.Error) as err:
                raise OrgError(f"{name}.csv in this ZIP is damaged ({err}).") from err
            headers = rows[0] if rows else []
            tables[name] = {"headers": headers, "rows": [r for r in rows[1:] if any(r)], "id": headers.index("Id") if "Id" in headers else -1}
    if not tables:
        raise OrgError("This backup has no CSV files.")
    return {"metadata": metadata, "tables": tables, "missing": missing}


def sort_by_dependency(objects, relationships):
    """Parents before children. Objects in a circle go last."""
    needs = {n: set() for n in objects}
    for name, links in (relationships or {}).items():
        if name in needs and isinstance(links, list):
            needs[name] |= {link["references"] for link in links if link.get("references") in needs and link["references"] != name}
    order, ready = [], sorted(n for n in objects if not needs[n])
    while ready:
        node = ready.pop(0)
        order.append(node)
        for name, wanted in needs.items():
            if node in wanted:
                wanted.discard(node)
                if not wanted:
                    ready.append(name)
    return order + [n for n in objects if n not in order]


def _at(row, c):
    return row[c] if c < len(row) else ""


def _all_ids(tables):
    return {row[t["id"]] for t in tables.values() if t["id"] >= 0 for row in t["rows"] if _at(row, t["id"])}


def check_restore(job, backup):
    """
    The preview. Reads the target org and changes nothing.
      replace  old Id → Id in this org (record types and users found by name)
      drop     Ids that do not exist here; these links can be left empty
    """
    client, metadata, tables = job.client, backup["metadata"], backup["tables"]
    backup_ids, replace, drop, outside = _all_ids(tables), {}, set(), {}
    prefixes = {o["prefix"]: o["name"] for o in client.objects() if o["prefix"]}
    plan = {"objects": [], "same_org": metadata.get("org_instance") == client.login.instance_url, "still_there": 0, "replace": replace, "drop": drop}

    for i, (name, t) in enumerate(tables.items()):
        job.check()
        job.progress(i / len(tables) * 60, f"Checking {name}")
        headers, rows = t["headers"], t["rows"]
        line = {"name": name, "rows": len(rows), "problem": "", "skipped": [], "required": [], "links": []}
        plan["objects"].append(line)
        try:
            described = client.describe(name)
        except Exception as err:
            if is_fatal(err):
                raise
            line["problem"] = "This object does not exist here, or you cannot see it."
            continue
        if not described.get("createable"):
            line["problem"] = "You cannot create records of this object here."
            continue
        fields = {f["name"]: f for f in described["fields"]}
        filled = [sum(1 for row in rows if _at(row, c)) for c in range(len(headers))]
        line["skipped"] = [h for c, h in enumerate(headers) if h != "Id" and h not in fields and filled[c]]
        for f in filter(is_required, described["fields"]):
            empty = len(rows) - (filled[headers.index(f["name"])] if f["name"] in headers else 0)
            if empty:
                line["required"].append({"field": f["name"], "empty": empty})
        for c, h in enumerate(headers):
            f = fields.get(h)
            if not f or not f.get("createable") or f["type"] != "reference":
                continue
            ids = {_at(row, c) for row in rows} - backup_ids - {""}
            if not ids:
                continue
            line["links"].append({"field": h, "c": c, "can_be_empty": bool(f.get("nillable") or f.get("defaultedOnCreate"))})
            for record_id in ids:
                to = prefixes.get(record_id[:3]) or (f["referenceTo"][0] if len(f.get("referenceTo") or []) == 1 else None)
                if to:
                    outside.setdefault(to, set()).add(record_id)
                else:
                    drop.add(record_id)
        if t["id"] >= 0 and rows:
            try:
                some = [r[t["id"]] for r in rows[:200] if ID.match(_at(r, t["id"]))]
                plan["still_there"] += len(client.query(f"SELECT Id FROM {name} WHERE Id IN {in_list(some)}")) if some else 0
            except Exception as err:
                if is_fatal(err):
                    raise

    # Which of the outside records exist here?
    for i, (name, ids) in enumerate(outside.items()):
        job.progress(60 + i / len(outside) * 35, f"Checking links to {name}")
        here = set()
        for part in chunk(sorted(x for x in ids if ID.match(x)), 200):
            try:
                here |= {id15(r["Id"]) for r in client.query(f"SELECT Id FROM {name} WHERE Id IN {in_list(part)}")}
            except Exception as err:
                if is_fatal(err):
                    raise
        gone = sorted(x for x in ids if id15(x) not in here)
        if not gone:
            continue
        if name == "RecordType" and metadata.get("record_types"):
            by_name = {f"{r['SobjectType']}.{r['NamespacePrefix'] + '__' if r.get('NamespacePrefix') else ''}{r['DeveloperName']}": r["Id"]
                       for r in client.query("SELECT Id, SobjectType, DeveloperName, NamespacePrefix FROM RecordType WHERE IsActive = true")}
            for old_id in gone:
                old = metadata["record_types"].get(old_id)
                hit = old and by_name.get(f"{old['object']}.{old['name']}")
                if hit:
                    replace[old_id] = hit
        if name == "User" and metadata.get("users"):
            for part in chunk([x for x in gone if metadata["users"].get(x)], 50):
                # A sandbox adds its name at the end: anna@acme.com.dev. A backup from a sandbox has it too.
                safe = [metadata["users"][x].replace("\\", "").replace("'", "\\'") for x in part]
                asks = [q for u in safe for q in (f"Username = '{u}'", "Username LIKE '" + re.sub(r"[%_]", lambda m: "\\" + m[0], u) + ".%'")]
                users = [(u["Username"].lower(), u["Id"]) for u in client.query(f"SELECT Id, Username FROM User WHERE IsActive = true AND ({' OR '.join(asks)})")]
                for old_id in part:
                    old = metadata["users"][old_id].lower()
                    hit = next((i for u, i in users if u == old), None) or next((i for u, i in users if u.startswith(old + ".")), None)
                    if hit:
                        replace[old_id] = hit
        drop.update(x for x in gone if x not in replace)

    for line in plan["objects"]:
        rows = tables[line["name"]]["rows"]
        for link in line["links"]:
            c = link.pop("c")
            link["matched"], link["missing"] = sum(1 for r in rows if _at(r, c) in replace), sum(1 for r in rows if _at(r, c) in drop)
        line["links"] = [link for link in line["links"] if link["matched"] or link["missing"]]
    job.progress(100, "Checked")
    return plan


def _field_value(text, kind):
    if kind == "boolean":
        return text.lower() == "true"
    if kind in NUMBERS:
        try:
            return int(text) if re.match(r"^-?\d+$", text) else float(text)
        except ValueError:
            return text
    return text


def _with_lock_retry(send, records):
    """Another job was changing the same record at that moment. Salesforce saved nothing, so it is safe to repeat."""
    answers = send(records)
    for _ in range(2):
        again = [i for i, r in enumerate(answers) if not r.get("success") and any(e.get("statusCode") == "UNABLE_TO_LOCK_ROW" for e in r.get("errors") or [])]
        if not again:
            break
        try:
            second = send([records[i] for i in again])
        except Exception:  # the first answer is already real, so a problem here must not hide it
            break
        for i, r in zip(again, second):
            answers[i] = r
    return answers


def _problem(r):
    return ((r.get("errors") or [{}])[0]).get("message") or "Unknown error"


def run_restore(job, backup, plan, empty_missing_links=True):
    """
    Inserts the records. It never changes or deletes existing ones.
    empty_missing_links: leave links empty when the record does not exist here
    """
    client, metadata, tables = job.client, backup["metadata"], backup["tables"]
    backup_ids, order = _all_ids(tables), sort_by_dependency(list(tables), metadata.get("relationships"))
    new_ids, drop, tried, later = dict(plan["replace"]), plan["drop"], set(), {}  # tried: old Ids already sent, whether they worked or not
    stats = {"inserted": 0, "failed": 0, "not_tried": 0, "linked": 0, "links_failed": 0, "emptied": 0}
    total = sum(len(tables[n]["rows"]) for n in order)
    lines = [{"name": n, "rows": len(tables[n]["rows"]), "inserted": 0, "failed": 0, "status": "Waiting", "reason": "", "shown": set()} for n in order]
    ended = None  # the error that ended the restore early (login ended)
    stop = lambda: job.cancel.is_set() or ended

    def show(text):
        share = (stats["inserted"] + stats["failed"]) / max(1, total)
        job.progress(min(95, share * 95), text, share)
        job.show({"headers": ["Object", "Records", "Inserted", "Failed", "State", "Reason"],
                  "rows": [[x["name"], f"{x['rows']:,}", x["inserted"], x["failed"], x["status"], x["reason"]] for x in lines]})
    job.log("info", "Order: " + " → ".join(order))

    for line in lines:
        if stop():
            break
        name, t = line["name"], tables[line["name"]]
        headers, rows, id_col = t["headers"], t["rows"], t["id"]
        line["status"] = "Running"
        show(f"{name}: {count(len(rows), 'record')}")
        if not rows:
            line["status"] = "Done"
            continue
        try:
            described = client.describe(name)
            fields = {f["name"]: f for f in described["fields"] if f.get("createable")}
            columns = [(c, fields[h]) for c, h in enumerate(headers) if h in fields]
            if not described.get("createable") or not columns:
                raise OrgError("You cannot create records of this object here.")
        except Cancelled:
            break
        except Exception as err:
            if is_fatal(err):
                ended = err
            line.update(status="Failed", failed=len(rows), reason=str(err))
            stats["failed"] += len(rows)
            job.log("error", f"{name}: {err}")
            continue

        def note(message):
            line["reason"] = line["reason"] or message
            if len(line["shown"]) < 3 and message not in line["shown"]:
                line["shown"].add(message)
                job.log("warn", f"{name}: {message}")

        at = 0
        while at < len(rows) and not stop():
            batch, records, waiting, emptied, size = [], [], [], [], 0  # up to 200 records, fewer when they are very large
            while len(batch) < BATCH_ROWS and at + len(batch) < len(rows):
                row, record, wait, empty = rows[at + len(batch)], {}, {}, 0
                for c, f in columns:
                    text = _at(row, c)
                    if text == "":
                        continue  # let Salesforce use its default
                    if f["type"] != "reference":
                        record[f["name"]] = _field_value(text, f["type"])
                        continue
                    is_later = text in backup_ids and text not in new_ids and text not in tried
                    if is_later and f.get("updateable") and f.get("nillable"):
                        wait[f["name"]] = text
                    elif empty_missing_links and text in drop and (f.get("nillable") or f.get("defaultedOnCreate")):
                        empty += 1
                    else:
                        record[f["name"]] = new_ids.get(text, text)
                weight = len(json.dumps(record, ensure_ascii=False).encode()) + 80
                if batch and size + weight > BATCH_BYTES:
                    break
                size += weight
                batch.append(row)
                records.append(record)
                waiting.append(wait)
                emptied.append(empty)
            try:
                answers = _with_lock_retry(lambda part: client.insert(name, part), records)
            except Cancelled:
                break
            except Exception as err:
                if is_fatal(err):
                    ended = err
                at += len(batch)
                line["failed"] += len(batch)
                stats["failed"] += len(batch)
                note(f"The answer for {count(len(batch), 'record')} got lost. They may be in Salesforce, so check before you try them again." if getattr(err, "code", "") == "UNCERTAIN" else str(err))
                tried.update(r[id_col] for r in batch if id_col >= 0 and _at(r, id_col))
                show(f"{name}: {count(line['inserted'], 'record')} inserted, {line['failed']:,} failed")
                continue
            at += len(batch)
            for row, r, wait, empty in zip(batch, answers, waiting, emptied):
                old_id = _at(row, id_col) if id_col >= 0 else ""
                if old_id:
                    tried.add(old_id)
                if r.get("success"):
                    line["inserted"] += 1
                    stats["inserted"] += 1
                    stats["emptied"] += empty
                    if old_id and r.get("id"):
                        new_ids[old_id] = r["id"]
                    if wait and r.get("id"):
                        later.setdefault(name, []).append((r["id"], wait))
                else:
                    line["failed"] += 1
                    stats["failed"] += 1
                    note(_problem(r))
            show(f"{name}: {count(line['inserted'], 'record')} inserted" + (f", {line['failed']:,} failed" if line["failed"] else ""))
        left = len(rows) - line["inserted"] - line["failed"]
        line["status"] = "Stopped" if left else "Done" if not line["failed"] else "Partly" if line["inserted"] else "Failed"
        job.log("success" if line["status"] == "Done" else "warn", f"{name}: {count(line['inserted'], 'record')} inserted" + (f", {line['failed']:,} failed: {line['reason']}" if line["failed"] else ""))
    for line in lines:
        if line["status"] in ("Waiting", "Running"):
            line["status"] = "Stopped"
        stats["not_tried"] += line["rows"] - line["inserted"] - line["failed"]
    show("Finishing")

    # Fill in the links that had to wait
    for name, waiting in later.items():
        for part in chunk(waiting, BATCH_ROWS):
            if stop():
                stats["links_failed"] += len(part)
                continue
            job.progress(96, f"Connecting {name} records to their parents")
            try:
                answers = _with_lock_retry(lambda p: client.update(name, p), [{"id": i, **{f: new_ids.get(old, old) for f, old in links.items()}} for i, links in part])
                bad = [r for r in answers if not r.get("success")]
                stats["linked"] += len(part) - len(bad)
                stats["links_failed"] += len(bad)
                if bad:
                    job.log("warn", f"{name}: {count(len(bad), 'record')} could not be connected to a parent ({_problem(bad[0])})")
            except Exception as err:
                if is_fatal(err) and not isinstance(err, Cancelled):
                    ended = err
                stats["links_failed"] += len(part)
                job.log("warn", f"{name}: {count(len(part), 'record')} could not be connected to a parent ({err})")

    stopped, problems = job.cancel.is_set(), stats["failed"] + stats["not_tried"] + stats["links_failed"]
    title = "Restore stopped before the end" if stopped else "The restore ended early" if ended else "All records were restored" if not problems else \
        "Some records were not restored" if stats["inserted"] else "Nothing was restored"
    were = lambda n, word: f"{count(n, word)} {'was' if n == 1 else 'were'}"
    return result("good" if not problems and not stopped else "warn" if stats["inserted"] else "bad", title,
                  [("Inserted", stats["inserted"]), ("Failed", stats["failed"]), ("Not tried", stats["not_tried"]), ("In the backup", total)],
                  [ended and str(ended), (stopped or ended) and stats["inserted"] and "The inserted records stay in Salesforce. Restoring again would make them twice.",
                   stats["linked"] and f"{were(stats['linked'], 'record')} connected to their parents after the insert.",
                   stats["links_failed"] and f"{count(stats['links_failed'], 'inserted record')} {'is' if stats['links_failed'] == 1 else 'are'} missing a parent link. Set it by hand in Salesforce.",
                   stats["emptied"] and f"{were(stats['emptied'], 'link')} left empty, because the record does not exist in this org."], stats=stats)
