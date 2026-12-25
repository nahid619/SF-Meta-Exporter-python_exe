"""Download the old Attachments of the chosen objects."""

import os
import re
import threading

from ..core.job import result
from ..core.util import Cancelled, count, dig, is_fatal, pool, readable_size
from ..files.csvs import write_csv
from ..files.names import long_path, safe_name, unique

HEADERS = ["Id", "Name", "ParentId", "ParentType", "ParentName", "ContentType", "BodyLength (Bytes)", "IsPrivate", "Description", "OwnerId", "OwnerName",
           "CreatedById", "CreatedDate", "LastModifiedById", "LastModifiedDate", "PathInFolder", "DownloadStatus", "FailureReason"]
FOLDER = "Attachments"


def file_name(name, record_id):
    """"Invoice.pdf" + Id → "Invoice_00P….pdf\""""
    base, ending = re.match(r"^(.+?)(\.[A-Za-z0-9]{1,10})?$", name or "untitled", re.S).groups()
    return safe_name(base, f"_{record_id}{ending or ''}")


def download_attachments(job, path, objects, at_once=5):
    """path: the CSV. The files go into the folder "Attachments" beside it."""
    client = job.client
    folder = os.path.join(os.path.dirname(os.path.abspath(path)), FOLDER)
    table = [{"name": o, "found": None, "ok": 0, "bad": 0, "size": 0, "problem": ""} for o in objects]
    show = lambda: job.show({"headers": ["Object", "Found", "Downloaded", "Failed", "Size"],
                             "rows": [[t["name"], t["problem"] or ("…" if t["found"] is None else f"{t['found']:,}"), t["ok"], t["bad"], readable_size(t["size"])] for t in table]})
    rows, used, lock, ended = [], set(), threading.Lock(), None
    show()

    for i, line in enumerate(table):
        if job.cancel.is_set() or ended:
            break
        name, start = line["name"], i / len(objects) * 96
        job.progress(start, f"Looking for attachments of {name}")
        try:
            found = client.query("SELECT Id, Name, ParentId, Parent.Type, Parent.Name, ContentType, BodyLength, IsPrivate, Description, OwnerId, Owner.Name, CreatedById, CreatedDate, "
                                 f"LastModifiedById, LastModifiedDate FROM Attachment WHERE Parent.Type = '{name}' ORDER BY CreatedDate DESC")
        except Cancelled:
            break
        except Exception as err:
            if is_fatal(err):
                raise
            line.update(found=0, problem="Not possible")
            job.log("error", f"{name}: {err}")
            show()
            continue
        line["found"] = len(found)
        job.log("info", f"{name}: {count(len(found), 'attachment')}")
        if found:
            os.makedirs(folder, exist_ok=True)
        steps = [{"a": a, "file": unique(used, file_name(a["Name"], a["Id"])), "state": None} for a in found]

        def one(s):
            if job.cancel.is_set():
                return
            size = 0
            try:
                size = client.download(f"/sobjects/Attachment/{s['a']['Id']}/Body", long_path(os.path.join(folder, s["file"])))
                s["state"] = ""
            except Cancelled:
                return
            except Exception as err:
                if is_fatal(err) or isinstance(err, OSError) and getattr(err, "errno", None) == 28:
                    raise
                s["state"] = str(err)
                job.log("error", f"{s['a']['Name']}: {err}")
            with lock:
                line["bad" if s["state"] else "ok"] += 1
                line["size"] += size
                done = line["bad"] + line["ok"]
                show()
            job.progress(start + done / len(found) * 96 / len(objects), f"{name}: {done:,} of {count(len(found), 'attachment')}")
        try:
            pool(steps, at_once, one)
        except Exception as err:
            ended = err
        for s in (s for s in steps if s["state"] is not None):
            a = s["a"]
            rows.append([a["Id"], a["Name"], a.get("ParentId"), dig(a, "Parent", "Type", default=name), dig(a, "Parent", "Name"), a.get("ContentType"), a.get("BodyLength") or 0,
                         "TRUE" if a.get("IsPrivate") else "FALSE", a.get("Description"), a.get("OwnerId"), dig(a, "Owner", "Name"), a.get("CreatedById"), a.get("CreatedDate"),
                         a.get("LastModifiedById"), a.get("LastModifiedDate"), f"{FOLDER}/{s['file']}", "Failed" if s["state"] else "Success", s["state"]])
    show()

    add = lambda key: sum(t[key] for t in table)
    stopped, unread = job.cancel.is_set(), sum(1 for t in table if t["problem"])
    if stopped and not rows:
        raise Cancelled()
    saved = [write_csv(path, HEADERS, rows)] + ([folder] if rows else [])
    if not rows:
        return result("bad" if unread else "warn", "The attachments could not be read" if unread else "No attachments found",
                      notes=["Newer orgs keep files in Salesforce Files. Try the page \"Files\"."], files=saved)
    bad = add("bad")
    title = "Stopped. The finished files are saved" if stopped else "The download ended early" if ended else f"{count(bad, 'attachment')} could not be downloaded" if bad else \
        f"Finished, but {count(unread, 'object')} could not be read" if unread else "Your attachments are ready"
    return result("warn" if bad or unread or stopped or ended else "good", title, [("Downloaded", add("ok")), ("Failed", bad), ("Size", readable_size(add("size")))],
                  [ended and str(ended), f"The files are in the folder \"{FOLDER}\". The CSV beside it lists every attachment and its record."], saved)
