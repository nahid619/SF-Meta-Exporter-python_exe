"""Choose items of the org and get the package.xml for a deployment."""

import re

from ..core import metadata_api
from ..core.metadata_api import xml
from ..core.util import chunk, count, is_fatal

# These types keep their items in folders. The folder list has its own type name.
FOLDER_TYPES = {"Report": "ReportFolder", "Dashboard": "DashboardFolder", "Document": "DocumentFolder", "EmailTemplate": "EmailFolder"}
COMMON = ["CustomObject", "CustomField", "Layout", "ApexClass", "ApexTrigger", "Flow", "PermissionSet", "LightningComponentBundle", "FlexiPage", "ValidationRule", "RecordType", "CustomTab",
          "CustomApplication", "EmailTemplate", "Report"]
NO_STAR = {"Report", "Dashboard", "Document", "EmailTemplate"}  # Salesforce does not accept * for these


def load_types(client):
    """All types of the org. Parts of an object, like CustomField, count as their own type."""
    types = {}
    for t in metadata_api.describe(client):
        types[t["name"]] = {"name": t["name"], "in_folder": t["in_folder"]}
        for child in t["children"]:
            if child:
                types.setdefault(child, {"name": child, "in_folder": False})
    return sorted(types.values(), key=lambda t: t["name"].lower())


def load_items(job, kind):
    """(items, problems)"""
    client, problems = job.client, []
    if kind["in_folder"] and kind["name"] in FOLDER_TYPES:
        folders = metadata_api.list_items(client, [(FOLDER_TYPES[kind["name"]], None)])
        found, parts = list(folders), chunk(folders, 3)
        for i, part in enumerate(parts):
            job.check()
            job.progress(i / len(parts) * 100, f"{kind['name']}: folder {i * 3 + 1} of {len(folders)}")
            try:
                found += metadata_api.list_items(client, [(kind["name"], f["name"]) for f in part])
            except Exception as err:
                if is_fatal(err):
                    raise
                problems.append(f"Folder {', '.join(f['name'] for f in part)}: {err}")
    else:
        found = metadata_api.list_items(client, [(kind["name"], None)])
    items = {}
    for i in found:
        if i["name"]:
            # state "installed…" = part of an installed package that you cannot change
            managed = bool(re.match(r"installed(?!Editable)", i["state"])) or (bool(i["namespace"]) and not i["state"].endswith("Editable"))
            items.setdefault(i["name"], {"name": i["name"], "managed": managed, "changed": i["changed"], "by": i["by"]})
    return sorted(items.values(), key=lambda i: i["name"].lower()), problems


def package_xml(chosen, version):
    """chosen: {type: set of names, or {"*"} for all}"""
    parts = []
    for kind in sorted((k for k in chosen if chosen[k]), key=str.lower):
        names = ["*"] if "*" in chosen[kind] else sorted(chosen[kind])
        parts.append("    <types>\n" + "".join(f"        <members>{xml(n)}</members>\n" for n in names) + f"        <name>{xml(kind)}</name>\n    </types>\n")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<Package xmlns="http://soap.sforce.com/2006/04/metadata">\n' + "".join(parts) + f"    <version>{version}</version>\n</Package>\n")


def chosen_text(chosen):
    types = [names for names in chosen.values() if names]
    return f"{count(sum(map(len, types)), 'item')} in {count(len(types), 'type')}" if types else "Nothing chosen yet"
