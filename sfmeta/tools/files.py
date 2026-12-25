"""Download Salesforce Files, with a CSV that Data Loader can use for a move to another org."""

import os
import threading
from datetime import datetime, timezone

from ..core.job import result
from ..core.util import Cancelled, chunk, count, dig, in_list, is_fatal, like, pool, readable_size
from ..files.csvs import write_csv
from ..files.names import long_path, safe_name, unique

HEADERS = ["Title", "PathOnClient", "ContentDocumentId", "FirstPublishLocationId", "Description", "Origin", "VersionNumber", "IsLatestVersion", "Total_Versions_Available",
           "FileExtension", "FileType", "ContentSize (Bytes)", "CreatedDate", "LastModifiedDate", "OwnerId", "LinkedObjectNames", "LinkedRecordIds"]
FAILED_HEADERS = ["Filename", "ContentDocumentId", "VersionNumber", "Error Reason"]
FOLDER = "Documents"


def _day(date, end=False):
    """The start or end of a day in the time zone of this computer, the way Salesforce wants it."""
    day = datetime.strptime(date, "%Y-%m-%d")
    if end:
        day = day.replace(hour=23, minute=59, second=59)
    return day.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_date(text):
    try:
        datetime.strptime(text, "%Y-%m-%d")
        return len(text) == 10
    except ValueError:
        return False


def conditions(f):
    """The filters of the page → parts of a WHERE."""
    f = {k: str(v).strip() for k, v in (f or {}).items() if v}
    parts = []
    for name, field in (("created", "CreatedDate"), ("modified", "LastModifiedDate")):
        if f.get(name + "_from"):
            parts.append(f"{field} >= {_day(f[name + '_from'])}")
        if f.get(name + "_to"):
            parts.append(f"{field} <= {_day(f[name + '_to'], True)}")
    for name, field in (("file_type", "FileType"), ("file_extension", "FileExtension"), ("title", "Title")):
        if f.get(name):
            parts.append(f"{field} LIKE {like(f[name].lstrip('.') if name == 'file_extension' else f[name])}")
    if f.get("is_archived", "").lower() in ("true", "false"):
        parts.append(f"IsArchived = {f['is_archived'].lower()}")
    return parts


def _linked_ids(client, name):
    """Files of one object. Some objects do not allow the short way, then the records are asked in parts."""
    try:
        found = client.query(f"SELECT ContentDocumentId FROM ContentDocumentLink WHERE LinkedEntityId IN (SELECT Id FROM {name})")
        return [r["ContentDocumentId"] for r in found]
    except Exception as err:
        if is_fatal(err):
            raise
    records = [r["Id"] for r in client.query(f"SELECT Id FROM {name}")]
    return [r["ContentDocumentId"] for part in chunk(records, 200) for r in client.query(f"SELECT ContentDocumentId FROM ContentDocumentLink WHERE LinkedEntityId IN {in_list(part)}")]


def _documents(job, objects, where):
    client = job.client

    def ask(more=()):
        parts = [*where, *more]
        return client.query("SELECT Id, Title, FileExtension, FileType, ContentSize, CreatedDate, LastModifiedDate, OwnerId, Description FROM ContentDocument"
                            + (" WHERE " + " AND ".join(parts) if parts else "") + " ORDER BY CreatedDate DESC", on_page=lambda n, _: job.progress(4, f"Found {count(n, 'file')} so far"))
    if not objects:
        return ask(), 0
    ids, problems = {}, 0
    for name in objects:
        job.check()
        try:
            found = _linked_ids(client, name)
            ids.update(dict.fromkeys(found))
            job.log("info", f"{name}: {count(len(found), 'linked file')}")
        except Exception as err:
            if is_fatal(err):
                raise
            problems += 1
            job.log("error", f"{name}: Salesforce does not let us search files by this object ({err})")
    found = [d for part in chunk(ids, 400) for d in ask([f"Id IN {in_list(part)}"])]
    return sorted(found, key=lambda d: d.get("CreatedDate") or "", reverse=True), problems


def download_files(job, path, objects=(), latest_only=False, filters=None, at_once=5):
    """
    path: the CSV. The files go into the folder "Documents" beside it.
    objects: only files that are linked to records of these objects. Empty = all files.
    """
    client = job.client
    job.progress(1, "Looking for files")
    documents, problems = _documents(job, objects, conditions(filters))
    if not documents:
        saved = write_csv(path, HEADERS, [])
        if problems:
            return result("bad", "The files could not be searched", notes=["Look at the details below. Try it with all files instead."], files=[saved])
        return result("warn", "No files found", notes=["Try fewer filters or other objects. The CSV has only the column names."], files=[saved])
    job.log("info", f"{count(len(documents), 'file')} found")

    versions, links, links_missing = {}, {}, False
    parts = chunk([d["Id"] for d in documents], 200)
    for i, part in enumerate(parts):
        job.progress(5 + i / len(parts) * 5, "Reading versions and links")
        for v in client.query("SELECT Id, ContentDocumentId, VersionNumber, IsLatest, ContentSize, CreatedDate, LastModifiedDate FROM ContentVersion "
                              f"WHERE ContentDocumentId IN {in_list(part)}{' AND IsLatest = true' if latest_only else ''}"):
            versions.setdefault(v["ContentDocumentId"], []).append(v)
        try:
            for link in client.query(f"SELECT ContentDocumentId, LinkedEntityId, LinkedEntity.Type FROM ContentDocumentLink WHERE ContentDocumentId IN {in_list(part)}"):
                links.setdefault(link["ContentDocumentId"], []).append((dig(link, "LinkedEntity", "Type", default="Unknown"), link["LinkedEntityId"]))
        except Exception as err:
            if is_fatal(err):
                raise
            links_missing = True
    if links_missing:
        job.log("warn", "Some links between files and records could not be read, so these columns are partly empty.")

    folder = os.path.join(os.path.dirname(os.path.abspath(path)), FOLDER)
    os.makedirs(folder, exist_ok=True)
    used, steps = set(), []
    for d in documents:
        own = sorted(versions.get(d["Id"], []), key=lambda v: int(v["VersionNumber"]))
        for v in own:
            ending = f"_{d['Id']}_v{v['VersionNumber']}" + (f".{d['FileExtension']}" if d.get("FileExtension") else "")
            steps.append({"doc": d, "version": v, "all": len(own), "name": unique(used, safe_name(d["Title"], ending)), "state": None})

    lock, total, ended = threading.Lock(), {"done": 0, "size": 0}, None

    def one(s):
        if job.cancel.is_set():
            return
        try:
            size = client.download(f"/sobjects/ContentVersion/{s['version']['Id']}/VersionData", long_path(os.path.join(folder, s["name"])))
            s["state"] = ""
        except Cancelled:
            return
        except Exception as err:
            if is_fatal(err) or isinstance(err, OSError) and getattr(err, "errno", None) == 28:  # 28: the disk is full
                raise
            size, s["state"] = 0, str(err)
            job.log("error", f"{s['doc']['Title']}: {err}")
        with lock:
            total["done"] += 1
            total["size"] += size
            text = f"{total['done']:,} of {count(len(steps), 'file')}, {readable_size(total['size'])}"
            share = total["done"] / len(steps)
        job.progress(10 + share * 87, text, share)

    try:
        pool(steps, at_once, one)
    except Exception as err:  # keep the list of what is already on the disk
        ended = err
    good, bad = [s for s in steps if s["state"] == ""], [s for s in steps if s["state"]]
    stopped = job.cancel.is_set()

    job.progress(98, "Writing the list")
    rows = []
    for s in good:
        d, v, linked = s["doc"], s["version"], links.get(s["doc"]["Id"], [])
        rows.append([d.get("Title"), f"{FOLDER}/{s['name']}", d["Id"], "", d.get("Description"), "H", v["VersionNumber"], "TRUE" if v.get("IsLatest") else "FALSE", s["all"],
                     d.get("FileExtension"), d.get("FileType"), v.get("ContentSize") or 0, v.get("CreatedDate"), v.get("LastModifiedDate"), d.get("OwnerId"),
                     " | ".join(t for t, _ in linked), " | ".join(i for _, i in linked)])
    saved = [write_csv(path, HEADERS, rows), folder]
    if bad:
        base, ending = os.path.splitext(path)
        saved.append(write_csv(f"{base}_failed{ending}", FAILED_HEADERS, [[s["name"], s["doc"]["Id"], s["version"]["VersionNumber"], s["state"]] for s in bad]))
    left = len(steps) - len(good) - len(bad)
    title = "Stopped. The finished files are saved" if stopped else "The download ended early" if ended else f"{count(len(bad), 'file')} could not be downloaded" if bad else "Your files are ready"
    return result(("warn" if good else "bad") if bad or left or problems else "good", title,
                  [("Downloaded", len(good)), ("Failed", len(bad)), ("Size", readable_size(total["size"]))] + ([("Not done", left)] if left else []),
                  [ended and str(ended), f"The files are in the folder \"{FOLDER}\". The CSV beside it is ready for Data Loader.",
                   bad and "A second CSV, ending with _failed, lists the files that did not work.",
                   "Salesforce only gives files you may see. To get all files, your user needs the permission \"Query All Files\"."], saved)
