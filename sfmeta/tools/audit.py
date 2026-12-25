"""Changes that people made in Setup. Salesforce keeps about 180 days."""

from datetime import datetime, timedelta, timezone

from ..core.util import count, dig, local_time
from ..files.excel import sheet, write_excel

MOST = 20_000
HEADERS = ["Date", "Who", "Username", "Section", "What changed", "Logged in as this user", "Package"]


def load_changes(job, days):
    """(items, was it cut)"""
    start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    found = job.client.query("SELECT Id, CreatedDate, CreatedBy.Name, CreatedBy.Username, Section, Display, DelegateUser, ResponsibleNamespacePrefix FROM SetupAuditTrail "
                             f"WHERE CreatedDate >= {start} ORDER BY CreatedDate DESC LIMIT {MOST}",
                             on_page=lambda n, of: job.progress(min(99, n / max(1, of) * 100), f"{count(n, 'change')} loaded"))
    return [{"date": local_time(r["CreatedDate"]), "who": dig(r, "CreatedBy", "Name", default="Salesforce"), "username": dig(r, "CreatedBy", "Username", default=""),
             "section": r.get("Section") or "Other", "what": r.get("Display") or "", "by": r.get("DelegateUser") or "", "package": r.get("ResponsibleNamespacePrefix") or ""} for r in found], len(found) >= MOST


def table(items):
    return [[i["date"], i["who"], i["username"], i["section"], i["what"], i["by"], i["package"]] for i in items]


def save_changes(path, items, org):
    return write_excel(path, [sheet("Setup Changes", f"Setup changes in {org}", count(len(items), "change"), HEADERS, table(items))])
