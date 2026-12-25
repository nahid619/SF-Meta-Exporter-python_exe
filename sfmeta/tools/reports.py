"""Many reports at once, as Excel or CSV, in one ZIP."""

import io
import re
import threading
import time
import zipfile

from ..core.job import result
from ..core.util import Cancelled, OrgError, count, is_fatal, pool
from ..files.csvs import csv_text
from ..files.names import safe_name, saving

ROW_LIMIT = 2000  # Salesforce stops the JSON answer of a report here
FORMATS = {"Tabular": "Tabular", "Summary": "Summary", "Matrix": "Matrix", "MultiBlock": "Joined"}
NO_FOLDER = "Unfiled reports"


def list_reports(client):
    """All reports that this user can see."""
    found = client.query("SELECT Id, Name, DeveloperName, FolderName, Format, LastRunDate FROM Report ORDER BY Name ASC")
    items = [{"id": r["Id"], "name": r["Name"], "api": r.get("DeveloperName") or "", "folder": r.get("FolderName") or NO_FOLDER, "format": r.get("Format") or "Tabular", "last_run": r.get("LastRunDate")} for r in found]
    return sorted(items, key=lambda r: (r["folder"].lower(), r["name"].lower()))


def _cell(cell, kind):
    value = cell.get("value")
    if value is None:
        return ""
    if kind in ("currency", "double", "int", "long", "percent"):
        return value.get("amount", "") if isinstance(value, dict) else value
    if kind == "boolean":
        return "true" if value is True else "false"
    return cell["label"] if cell.get("label") is not None else str(value)


def report_table(data):
    """
    (headers, rows, was it cut). Each line gets its groups in front, so nothing of a summary or matrix
    report is lost.
    """
    meta, more = data.get("reportMetadata") or {}, data.get("reportExtendedMetadata") or {}
    if meta.get("reportFormat") == "MULTI_BLOCK":
        raise OrgError("Joined reports can only be exported as Excel.")
    down, across = meta.get("groupingsDown") or [], meta.get("groupingsAcross") or []

    def paths(tree, depth):
        """All paths of a group tree in order: [("0_1", ["Bangladesh", "Won"])]"""
        found = []

        def walk(groups, labels):
            for g in groups:
                path = labels + [g.get("label")]
                if g.get("groupings"):
                    walk(g["groupings"], path)
                elif len(path) == depth:
                    found.append((g["key"], path))
        walk((tree or {}).get("groupings") or [], [])
        return found if depth else [("T", [])]

    facts = [(a + b, (data.get("factMap") or {}).get(f"{x}!{y}")) for x, a in paths(data.get("groupingsDown"), len(down)) for y, b in paths(data.get("groupingsAcross"), len(across))]
    info = lambda part, name: (more.get(part) or {}).get(name) or {}
    groups = [info("groupingColumnInfo", g["name"]).get("label") or g["name"] for g in down + across]
    columns = [(info("detailColumnInfo", n).get("label") or n, info("detailColumnInfo", n).get("dataType")) for n in meta.get("detailColumns") or []]
    cut = data.get("allData") is False
    if data.get("hasDetailRows") is not False and columns:
        rows = [labels + [_cell(c, columns[i][1] if i < len(columns) else "") for i, c in enumerate(row["dataCells"])] for labels, f in facts if f for row in f.get("rows") or []]
        return groups + [c[0] for c in columns], rows, cut
    sums = [(info("aggregateColumnInfo", n).get("label") or n, info("aggregateColumnInfo", n).get("dataType")) for n in meta.get("aggregates") or []]
    rows = [labels + [_cell(c, sums[i][1] if i < len(sums) else "") for i, c in enumerate(f.get("aggregates") or [])] for labels, f in facts if f]
    return groups + [s[0] for s in sums], rows, cut


def without_footer(text):
    """Salesforce adds the report name, a copyright line and more after the data. Only the end is looked at."""
    lines = text.replace("\r\n", "\n").split("\n")
    for i in range(len(lines) - 1, max(-1, len(lines) - 16), -1):
        if re.match(r'^"?(Copyright \(c\)|© Copyright)', lines[i].strip()):
            if i and lines[i - 1].strip() and (i < 2 or not lines[i - 2].strip()):
                i -= 1  # the report's name
            lines = lines[:i]
            break
    while lines and not lines[-1].strip():
        lines.pop()
    return "\r\n".join(lines) + "\r\n"


def _excel_lines(data):
    """How many lines an Excel report has."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as box:
            name = next(n for n in box.namelist() if n.endswith("worksheets/sheet1.xml"))
            return len(re.findall(rb"<row[ >]", box.read(name)))
    except (zipfile.BadZipFile, StopIteration):
        return 0


class _Exporter:
    def __init__(self, job):
        self.client, self.job = job.client, job
        self.pages_refused = 0  # the website asked for an identity check
        self.lock = threading.Lock()

    def excel(self, report):
        """[(ending, data)], note"""
        data = self.client.report_excel(report["id"])
        lines = _excel_lines(data)
        # More than 2,000 rows proves that it was not cut there. Exactly around 2,000 looks like the limit.
        cut = ROW_LIMIT <= lines <= ROW_LIMIT + 60 or lines >= 100_000
        return [(".xlsx", data)], "cut" if cut else ""

    def csv(self, report):
        """
        1. The website's export: complete, but most paid orgs now ask the person to confirm who they are.
        2. The Reports API: always allowed, up to 2,000 rows.
        3. When that is not enough, the Excel file comes too, because it can have more rows.
        """
        if report["format"] == "MultiBlock":
            files, note = self.excel(report)
            return files, note or "joined"
        if self.pages_refused < 2:
            text = self.client.report_page(report["id"])
            if text is not None:
                return [(".csv", ("\ufeff" + without_footer(text.lstrip("\ufeff"))).encode())], ""
            with self.lock:
                self.pages_refused += 1
                if self.pages_refused == 2:
                    self.job.log("info", "Your org protects the website export with an identity check. The app uses the Reports API instead.")
        headers, rows, cut = report_table(self.client.report_json(report["id"]))
        files = [(".csv", csv_text(headers, rows).encode())]
        if not cut and len(rows) < ROW_LIMIT:
            return files, ""
        try:
            more, note = self.excel(report)
            if _excel_lines(more[0][1]) > len(rows) + 60:
                return files + more, note or "both"
        except OrgError as err:
            if is_fatal(err):
                raise
        return files, "cut"


def export_reports(job, path, reports, file_format="csv", at_once=None, folders=False):
    """
    path: the ZIP. Salesforce asks to export large Excel reports one at a time, so that is the default.
    Stop keeps the reports that are already finished.
    """
    exporter, used, done = _Exporter(job), set(), {"n": 0}
    good, failed, notes = [], [], {"cut": [], "both": [], "joined": []}
    lock, started = threading.Lock(), time.time()
    work = exporter.csv if file_format == "csv" else exporter.excel

    with saving(path) as out:
        with zipfile.ZipFile(out.temp, "w", zipfile.ZIP_DEFLATED) as box:
            # Names are given before the start, so they do not depend on which report is finished first.
            names = {}
            for r in reports:
                base = (safe_name(r["folder"]) + "/" if folders else "") + safe_name(r["name"], "", 120)
                name, n = base, 1
                while name.lower() in used:
                    n += 1
                    name = f"{base}_{n}"
                used.add(name.lower())
                names[r["id"]] = name

            def one(report):
                if job.cancel.is_set():
                    return
                try:
                    files, note = work(report)
                    with lock:
                        for ending, data in files:
                            box.writestr(names[report["id"]] + ending, data)
                        good.append(report)
                        if note:
                            notes[note].append(report["name"])
                    job.log("success", report["name"])
                except Cancelled:
                    return
                except Exception as err:
                    if is_fatal(err):
                        raise
                    with lock:
                        failed.append((report, str(err)))
                        box.writestr(names[report["id"]] + "_ERROR.txt", f"This report could not be exported.\nReport: {report['name']}\nId: {report['id']}\nType: {FORMATS.get(report['format'], report['format'])}\nProblem: {err}\n\nTry to export it in Salesforce.\n")
                    job.log("error", f"{report['name']}: {err}")
                with lock:
                    done["n"] += 1
                    n = done["n"]
                job.progress(n / len(reports) * 97, f"{n} of {count(len(reports), 'report')}", n / len(reports))
            ended = None
            try:
                pool(reports, at_once or (4 if file_format == "csv" else 1), one)
            except Exception as err:  # the login ended: keep what is finished
                if not good:
                    raise
                ended = err
            stopped = job.cancel.is_set()
            box.writestr("_EXPORT_SUMMARY.txt", _summary(job, reports, good, failed, notes, file_format, stopped or bool(ended), time.time() - started))
        if not good and stopped:
            raise Cancelled()
    if not good:
        return result("bad", "No report could be exported", [("Failed", len(failed))], ["The ZIP has a text file for each report that says why."], [out.path])

    some = lambda items: ", ".join(items[:8]) + (", …" if len(items) > 8 else "")
    left = len(reports) - len(good) - len(failed)
    title = "Stopped, but the finished reports are saved" if stopped else "The export ended early" if ended else \
        f"{count(len(failed), 'report')} could not be exported" if failed else "Ready, but some reports are probably cut off" if notes["cut"] else "Your reports are ready"
    return result("warn" if failed or left or notes["cut"] else "good", title, [("Reports", len(good)), ("Failed", len(failed))] + ([("Not done", left)] if left else []), [
        ended and str(ended),
        notes["cut"] and f"Probably cut by Salesforce: {some(notes['cut'])}. Add a filter to the report, for example one month at a time, or use the SOQL Runner.",
        notes["both"] and f"These have more than {ROW_LIMIT:,} rows. The CSV has the first {ROW_LIMIT:,}, the Excel file beside it has more: {some(notes['both'])}.",
        notes["joined"] and f"Joined reports are only possible as Excel: {some(notes['joined'])}.",
    ], [out.path])


def _summary(job, reports, good, failed, notes, file_format, early, seconds):
    lines = ["SALESFORCE REPORT EXPORT SUMMARY", "=" * 40, f"Export Date: {time.strftime('%Y-%m-%d %H:%M:%S')}", f"Instance: {job.client.login.instance_url}",
             f"API Version: v{job.client.login.api_version}", f"Format: {'CSV' if file_format == 'csv' else 'Excel'}{' (CANCELLED)' if early else ''}", "",
             f"Total Reports: {len(reports)}", f"Successful: {len(good)}", f"Failed: {len(failed)}", f"Seconds: {seconds:.0f}", ""]
    for title, items in (("PROBABLY CUT OFF", notes["cut"]), (f"CSV HAS {ROW_LIMIT:,} ROWS, EXCEL HAS MORE", notes["both"]), ("JOINED REPORTS, SAVED AS EXCEL", notes["joined"])):
        if items:
            lines += [title + ":", "-" * 40, *(f"• {n}" for n in items), ""]
    if failed:
        lines += ["FAILED REPORTS:", "-" * 40]
        for report, problem in failed:
            lines += [f"• {report['name']} ({report['format']})", f"  ID: {report['id']}", f"  Error: {problem}", ""]
    return "\n".join(lines)
