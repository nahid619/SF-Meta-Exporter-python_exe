"""Run a query and turn Salesforce's nested answer into a flat table."""

import json
import re

from ..core.job import result
from ..core.util import OrgError, count
from ..files.csvs import write_csv
from ..files.excel import sheet, write_excel
from ..core.util import now_text


def _outside(text, wanted):
    """Positions of `wanted` that are not inside brackets or quotes."""
    depth, quoted, i = 0, False, 0
    while i < len(text):
        c = text[i]
        if quoted:
            if c == "\\":
                i += 1
            elif c == "'":
                quoted = False
        elif c == "'":
            quoted = True
        elif not depth and text[i:i + len(wanted)].lower() == wanted:
            yield i
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        i += 1


def main_object(soql):
    """The object after the outer FROM, also when there is a sub-query before it."""
    text = re.sub(r"\s+", " ", soql or "")
    for at in _outside(text, " from "):
        found = re.match(r" from ([A-Za-z]\w*)", text[at:], re.I)
        if found:
            return found[1]
    found = re.search(r"\bfrom\s+([A-Za-z]\w*)", text, re.I)
    return found[1] if found else None


def selected_columns(soql):
    """The columns a query asks for, in the order they were written. Unknown forms are skipped."""
    text = re.sub(r"\s+", " ", soql or "").strip()
    if not text.lower().startswith("select "):
        return []
    end = next(_outside(text, " from "), None)
    if end is None:
        return []
    inner = text[7:end]
    cuts = [-1, *_outside(inner, ","), len(inner)]
    columns = []
    for part in (inner[a + 1:b].strip() for a, b in zip(cuts, cuts[1:])):
        alias = re.match(r"^\w+\s*\(.*\)\s+(\w+)$", part)
        if re.match(r"^\(\s*select ", part, re.I):
            columns += re.findall(r" from (\w+)", part, re.I)[:1]
        elif part.lower().startswith("typeof "):
            columns.append(part.split(" ")[1])
        elif alias:
            columns.append(alias[1])
        elif re.match(r"^[\w.]+$", part):
            columns.append(part)
    return columns


def flatten(record, prefix="", out=None):
    """Account → Owner → Name becomes one column "Owner.Name"."""
    out = {} if out is None else out
    for key, value in record.items():
        if key == "attributes":
            continue
        if isinstance(value, dict):
            if isinstance(value.get("records"), list):
                out[prefix + key] = json.dumps([flatten(r) for r in value["records"]], ensure_ascii=False)
            elif "attributes" in value:
                flatten(value, f"{prefix}{key}.", out)
            else:
                out[prefix + key] = json.dumps(value, ensure_ascii=False)
        else:
            out[prefix + key] = value
    return out


def table_columns(soql, rows):
    """
    Which columns to show. All records count, not only the first one: when the first Contact has no
    Account, "Account.Name" must still be there.
    """
    found, columns = {}, []  # found: small letters → the name as Salesforce writes it
    for row in rows:
        for key in row:
            found.setdefault(key.lower(), key)
    for wanted in selected_columns(soql):
        low = wanted.lower()
        if low in found:
            columns.append(found.pop(low))
            continue
        inside = [k for k in found if k.startswith(low + ".")]
        if inside:
            columns += [found.pop(k) for k in inside]
        elif "." in wanted and low not in (c.lower() for c in columns):
            columns.append(wanted)  # empty on every line
    # "Account: empty" is only there because this line has no Account
    parents = {".".join(c.lower().split(".")[:n]) for c in columns for n in range(1, c.count(".") + 1)}
    return columns + [name for low, name in found.items() if low not in parents]


def format_soql(soql):
    """Main words on their own line. Texts in quotes stay as they are."""
    parts = re.split(r"('(?:[^'\\]|\\.)*')", (soql or "").strip())
    for i in range(0, len(parts), 2):
        text = re.sub(r"\s+", " ", parts[i])
        text = re.sub(r" ?\b(FROM|WHERE|ORDER BY|GROUP BY|HAVING|LIMIT|OFFSET)\b", lambda m: "\n" + m[1].upper(), text, flags=re.I)
        parts[i] = re.sub(r" ?\b(AND|OR)\b", lambda m: "\n  " + m[1].upper(), text, flags=re.I)
    return "".join(parts).lstrip("\n")


def run_query(job, soql, tooling=False):
    """Everything Salesforce accepts works. Stop keeps the rows that are already here."""
    soql = soql.strip().rstrip(";").strip()
    if not re.match(r"select\b", soql, re.I):
        raise OrgError("A query starts with SELECT.")
    rows, total, stopped = [], 0, False
    job.progress(5, "Asking Salesforce")
    for records, total in job.client.pages(soql, tooling):
        rows += [flatten(r) for r in records]
        job.progress(min(99, len(rows) / max(1, total) * 100), f"{len(rows):,} of {count(total, 'row')}")
        if job.cancel.is_set():
            stopped = len(rows) < total
            break
    # SELECT COUNT() gives no records, only the number
    if not rows and re.match(r"select\s+count\s*\(\s*\)", soql, re.I):
        rows = [{"COUNT()": total}]
        return {**result("good", f"Salesforce counted {total:,}"), "rows": rows, "columns": ["COUNT()"], "total": total}
    title = f"Stopped after {count(len(rows), 'row')} of {total:,}" if stopped else f"{count(len(rows), 'row')}"
    return {**result("warn" if stopped else "good", title, stopped=stopped), "rows": rows, "columns": table_columns(soql, rows), "total": total}


def save_rows(path, columns, rows, soql=""):
    """CSV or Excel, depending on the file name."""
    lines = [[r.get(c) for c in columns] for r in rows]
    if path.lower().endswith(".xlsx"):
        return write_excel(path, [sheet("Query Results", "SOQL Query Results", f"{count(len(rows), 'row')} | Export Date: {now_text()} | {' '.join(soql.split())[:500]}", columns, lines)])
    return write_csv(path, columns, lines)
