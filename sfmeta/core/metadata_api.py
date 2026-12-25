"""
The parts of Salesforce's Metadata API that the app needs: which types exist, which items a type
has, and the ZIP that turns Apex triggers on or off.
"""

import io
import re
import zipfile
from html import unescape
from xml.sax.saxutils import escape

import requests

from .util import OrgError

xml = lambda text: escape(str("" if text is None else text), {'"': "&quot;", "'": "&apos;"})


def tags(text, name):
    """All texts between <name>…</name>. The answers are flat, so no XML library is needed."""
    return re.findall(rf"<(?:\w+:)?{name}(?:\s[^>]*)?>([\s\S]*?)</(?:\w+:)?{name}>", text)


def tag(text, name):
    return unescape((tags(text, name) or [""])[0])


def _soap(client, body):
    """Uses the normal call, but the session goes into the text instead of a header."""
    login = client.login

    def send():
        token = login.access_token
        envelope = ('<?xml version="1.0" encoding="UTF-8"?><soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" xmlns:met="http://soap.sforce.com/2006/04/metadata">'
                    f"<soapenv:Header><met:SessionHeader><met:sessionId>{xml(token)}</met:sessionId></met:SessionHeader></soapenv:Header><soapenv:Body>{body}</soapenv:Body></soapenv:Envelope>")
        try:
            res = login.http.post(f"{login.instance_url}/services/Soap/m/{login.api_version}", data=envelope.encode(), timeout=(20, 120),
                                  headers={"Content-Type": "text/xml; charset=UTF-8", "SOAPAction": '""'}, allow_redirects=False)
        except requests.RequestException as err:
            raise OrgError("Could not reach Salesforce.", "NETWORK") from err
        return token, res.status_code, res.content.decode("utf-8", "replace")

    for attempt in range(3):
        client.check()
        try:
            token, status, text = send()
        except OrgError:
            if attempt == 2:
                raise
            client.cancel.wait(1 + attempt * 2)
            continue
        if status == 200 and not re.search(r"<(?:\w+:)?Fault>", text):
            return text
        if status == 401 or "INVALID_SESSION_ID" in text:
            if attempt < 2 and login.renew(token):
                continue
            raise OrgError("Your Salesforce login has ended. Log in again, then start once more.", "LOGIN_ENDED", 401)
        raise OrgError(re.sub(r"^\w+:\s*", "", tag(text, "faultstring")) or f"Salesforce answered with HTTP {status}", status=400)
    raise OrgError("Salesforce did not answer.", "NETWORK")


def describe(client):
    version = client.login.api_version
    text = _soap(client, f"<met:describeMetadata><met:asOfVersion>{version}</met:asOfVersion></met:describeMetadata>")
    return [{"name": tag(b, "xmlName"), "in_folder": tag(b, "inFolder") == "true", "children": [unescape(c) for c in tags(b, "childXmlNames")]}
            for b in tags(text, "metadataObjects")]


def list_items(client, queries):
    """queries: up to three (type, folder or None). Salesforce allows no more per call."""
    asks = "".join(f"<met:queries>{f'<met:folder>{xml(folder)}</met:folder>' if folder else ''}<met:type>{xml(kind)}</met:type></met:queries>" for kind, folder in queries)
    text = _soap(client, f"<met:listMetadata>{asks}<met:asOfVersion>{client.login.api_version}</met:asOfVersion></met:listMetadata>")
    return [{"name": tag(b, "fullName"), "namespace": tag(b, "namespacePrefix"), "state": tag(b, "manageableState"),
             "changed": tag(b, "lastModifiedDate"), "by": tag(b, "lastModifiedByName")} for b in tags(text, "result")]


def _trigger_meta(record, active):
    """The settings file that belongs to a trigger. Only the status differs from what the org has."""
    data = record.get("Metadata") or {}
    packages = "".join(f"    <packageVersions>\n        <majorNumber>{xml(p.get('majorNumber'))}</majorNumber>\n        <minorNumber>{xml(p.get('minorNumber'))}</minorNumber>\n"
                       f"        <namespace>{xml(p.get('namespace'))}</namespace>\n    </packageVersions>\n" for p in data.get("packageVersions") or [])
    version = float(data.get("apiVersion") or record["ApiVersion"])
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<ApexTrigger xmlns="http://soap.sforce.com/2006/04/metadata">\n'
            f"    <apiVersion>{version:.1f}</apiVersion>\n{packages}    <status>{'Active' if active else 'Inactive'}</status>\n</ApexTrigger>\n")


def trigger_zip(client, changes):
    """changes: [(trigger Id, on or off)]. The newest code is read right now, so later edits are kept."""
    out, names = io.BytesIO(), []
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as box:
        for record_id, active in changes:
            record = client.record("ApexTrigger", record_id)
            if record.get("NamespacePrefix") or not record.get("Body") or record["Body"] == "(hidden)":
                raise OrgError(f"{record.get('Name') or 'This trigger'} belongs to an installed package and cannot be changed.")
            names.append(record["Name"])
            box.writestr(f"triggers/{record['Name']}.trigger", record["Body"])
            box.writestr(f"triggers/{record['Name']}.trigger-meta.xml", _trigger_meta(record, active))
        members = "".join(f"        <members>{xml(n)}</members>\n" for n in names)
        box.writestr("package.xml", '<?xml version="1.0" encoding="UTF-8"?>\n<Package xmlns="http://soap.sforce.com/2006/04/metadata">\n    <types>\n'
                     f"{members}        <name>ApexTrigger</name>\n    </types>\n    <version>{client.login.api_version}</version>\n</Package>\n")
    return out.getvalue()
