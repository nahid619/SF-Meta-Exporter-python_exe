"""Small helpers that all tools share."""

import re
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from datetime import datetime


class OrgError(Exception):
    """A problem with a clear text for the person. `code` says what kind it is."""

    def __init__(self, message, code="ERROR", status=0, refused=False):
        super().__init__(message)
        self.code, self.status, self.refused = code, status, refused


class Cancelled(Exception):
    """The person pressed Stop."""

    def __init__(self):
        super().__init__("Stopped")


def is_fatal(err):
    """These end the whole job. Every other problem belongs to one object or one file."""
    return isinstance(err, Cancelled) or getattr(err, "code", "") == "LOGIN_ENDED"


def chunk(items, size):
    items = list(items)
    return [items[i:i + size] for i in range(0, len(items), size)]


def pool(items, size, work):
    """Run work(item) for all items, a few at the same time. Results keep the order."""
    items = list(items)
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=min(size, len(items))) as runner:
        steps = [runner.submit(work, item) for item in items]
        wait(steps, return_when=FIRST_EXCEPTION)
        failed = next((s.exception() for s in steps if s.done() and s.exception()), None)
        if failed:
            for s in steps:
                s.cancel()
            raise failed
        return [s.result() for s in steps]


# ── SOQL texts ───────────────────────────────────────────────────────────────

def quote(text):
    """Text inside a SOQL '…'."""
    return "'" + str(text).replace("\\", "\\\\").replace("'", "\\'") + "'"


def in_list(values):
    return "(" + ",".join(quote(v) for v in values) + ")"


def like(text):
    """Text inside LIKE '%…%': % and _ are taken as they are written."""
    safe = re.sub(r"[%_]", lambda m: "\\" + m[0], str(text).replace("\\", "\\\\").replace("'", "\\'"))
    return f"'%{safe}%'"


# ── Texts for people ─────────────────────────────────────────────────────────

def count(n, word, many=None):
    n = n or 0
    return f"{n:,} {word if n == 1 else many or word + 's'}"


def yes(value):
    return "Yes" if value else ""


def stamp():
    """20261225_112805, used in file names."""
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def local_time(value):
    """Salesforce's time (UTC) in the time zone of this computer."""
    when = parse_time(value)
    return when.astimezone().strftime("%Y-%m-%d %H:%M") if when else str(value or "")


def parse_time(value):
    text = re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", str(value or "").replace("Z", "+00:00"))
    text = re.sub(r"\.(\d+)", lambda m: "." + m[1][:6].ljust(6, "0"), text)
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def readable_size(size):
    if size < 1024:
        return f"{size} bytes"
    if size < 1024 ** 2:
        return f"{size / 1024:.1f} KB"
    return f"{size / 1024 ** 2:.1f} MB" if size < 1024 ** 3 else f"{size / 1024 ** 3:.2f} GB"


def readable_seconds(seconds):
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} s"
    return f"{seconds // 60} min {seconds % 60:02d} s" if seconds < 3600 else f"{seconds // 3600} h {seconds % 3600 // 60:02d} min"


# ── Object names and Ids ─────────────────────────────────────────────────────

ID = re.compile(r"^[A-Za-z0-9]{15}(?:[A-Za-z0-9]{3})?$")


def id15(value):
    """Ids come with 15 or 18 characters; the first 15 are the same."""
    return str(value or "")[:15]


def id18(value):
    """The 18-character form: three letters are added that say which letters are capitals."""
    short = id15(value)
    if len(short) < 15:
        return value
    extra = ""
    for start in (0, 5, 10):
        bits = sum(1 << i for i in range(5) if "A" <= short[start + i] <= "Z")
        extra += "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345"[bits]
    return short + extra


def table_keys(client, objects):
    """
    Salesforce stores the object of a layout, trigger, custom field … as a name for standard
    objects ("Account") but as an Id for custom objects ("01I…").
    Returns object name → every value to search for.
    """
    keys = {o: [o] for o in objects}
    for part in chunk([o for o in objects if re.search(r"__\w+$", o)], 100):
        for r in client.tooling(f"SELECT DurableId, QualifiedApiName FROM EntityDefinition WHERE QualifiedApiName IN {in_list(part)}"):
            if r.get("DurableId") and r["DurableId"] != r["QualifiedApiName"] and r["QualifiedApiName"] in keys:
                keys[r["QualifiedApiName"]] += [id15(r["DurableId"]), id18(r["DurableId"])]
    return keys


def table_names(client, values):
    """The other way round: a function that turns "Account" or "01I…" into the object's name."""
    ids = list(dict.fromkeys(id15(v) for v in values if re.match(r"^01I\w{12}(\w{3})?$", v or "")))
    names = {}
    for part in chunk(ids, 100):
        both = [x for i in part for x in (i, id18(i))]
        for r in client.tooling(f"SELECT DurableId, QualifiedApiName FROM EntityDefinition WHERE DurableId IN {in_list(both)}"):
            names[id15(r["DurableId"])] = r["QualifiedApiName"]
    return lambda value: names.get(id15(value)) or value or ""


def custom_name(record, ending="__c"):
    """ns__Name__c from the separate parts the Tooling API gives."""
    space = record.get("NamespacePrefix")
    return f"{space + '__' if space else ''}{record['DeveloperName']}{ending}"


def dig(record, *path, default=None):
    """record['a']['b'], also when 'a' is empty."""
    for key in path:
        if not isinstance(record, dict):
            return default
        record = record.get(key)
    return default if record is None else record
