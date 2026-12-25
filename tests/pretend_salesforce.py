"""
A small pretend Salesforce for the automatic tests. No internet, no real org.

It takes the place of the network under `requests`, so the app's real code runs: login, retries, pages and
downloads. It understands simple SOQL and refuses unknown fields like the real one, so a wrong field name
in a tool makes a test fail. The records are in sample_org.json.
"""

import copy
import io
import json
import os
import re
import zipfile
from email import message_from_bytes
from urllib.parse import parse_qs, urlsplit
from xml.sax.saxutils import escape

import requests
from openpyxl import Workbook
from requests.adapters import BaseAdapter
from urllib3 import HTTPResponse

HOME = "acme.my.salesforce.com"
SANDBOX = "acme--dev.sandbox.my.salesforce.com"
SAMPLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sample_org.json")
TOKENS = re.compile(r"'(?:[^'\\]|\\.)*'|[<>!]=|[<>=(),]|[\w.:+-]+")


class Refused(Exception):
    def __init__(self, message, status=400, code="INVALID_FIELD"):
        super().__init__(message)
        self.status, self.code = status, code


def get(record, path):
    for key in path.split("."):
        if record is None:
            return None
        found = next((k for k in record if k.lower() == key.lower()), None)
        record = record[found] if found else None
    return record


def literal(token):
    if token[0] == "'":
        return re.sub(r"\\(.)", lambda m: "\\" + m[1] if m[1] in "%_" else m[1], token[1:-1])
    low = token.lower()
    if low in ("true", "false", "null"):
        return {"true": True, "false": False, "null": None}[low]
    try:
        return float(token)
    except ValueError:
        return token


def same(a, b):
    return a.lower() == b.lower() if isinstance(a, str) and isinstance(b, str) else a == b


class Org:
    """Objects, records and settings of one pretend org."""

    def __init__(self, host, name="Acme Ltd", sandbox=False):
        with open(SAMPLE, encoding="utf-8") as f:
            data = json.load(f)
        self.host, self.page_size, self.next, self.cursors, self.deploys = host, 2000, 0, {}, {}
        self.objects, self.rows, self.metadata = data["objects"], data["rows"], data["metadata"]
        self.files, self.reports, self.limits, self.compile = set(data["files"]), data["reports"], data["limits"], data["compile"]
        self.types, self.items = data["types"], data["items"]
        self.schema = {part: {k: {f.lower() for f in v.split()} for k, v in kinds.items()} for part, kinds in data["schema"].items()}
        self.rows["data"]["Organization"] = [{"Name": name, "IsSandbox": sandbox, "OrganizationType": "Enterprise Edition"}]
        self.refuse = lambda name, record: None  # a test can refuse records here
        self.excel_rows = 5
        self.queries = []

    # ── SOQL ─────────────────────────────────────────────────────────────────

    def select(self, soql, part):
        words = TOKENS.findall(soql)
        low = [w.lower() for w in words]

        def at(word):
            depth = 0
            for i, w in enumerate(low):
                depth += (w == "(") - (w == ")")
                if not depth and w == word:
                    return i
            return -1
        start = at("from")
        name = words[start + 1]
        rows = self.rows[part].get(name)
        known = self.schema[part].get(name) or (part == "data" and name in self.objects and {f["name"].lower() for f in self.objects[name]["fields"]})
        if not known:
            raise Refused(f"sObject type '{name}' is not supported.", code="INVALID_TYPE")

        def check(path):
            if path.lower() not in known and path.lower() != "id" and not (name in self.objects and "." in path):
                raise Refused(f"No such column '{path}' on entity '{name}'.")
            return path
        columns, i = [], 1
        while i < start:
            if low[i] == "count":
                close = low.index(")", i)
                alias = close + 1 < start and words[close + 1] != ","
                columns.append(("count", words[close + 1] if alias else "expr0", words[i + 2] if close > i + 2 else None))
                i = close + alias
            elif words[i] != ",":
                columns.append(("field", check(words[i]), None))
            i += 1
        ends = [e for e in map(at, ("order", "group", "limit", "offset")) if e > 0]
        found = rows or []
        if at("where") > 0:
            test = self._where(words[at("where") + 1:min(ends, default=len(words))], check, part)
            found = [r for r in found if test(r)]
        if at("group") > 0:
            groups = {}
            for r in found:
                key = get(r, words[at("group") + 2])
                groups[key] = groups.get(key, 0) + 1
            return [{c[1]: n if c[0] == "count" else key for c in columns} for key, n in groups.items()], len(groups)
        if columns[0][0] == "count" and not columns[0][2]:
            return [], len(found)
        if at("order") > 0:
            field = words[at("order") + 2]
            found = sorted(found, key=lambda r: str(get(r, field) or ""), reverse=low[at("order") + 3:at("order") + 4] == ["desc"])
        skip = int(words[at("offset") + 1]) if at("offset") > 0 else 0
        if skip > 2000:
            raise Refused("Maximum SOQL offset allowed is 2000", code="NUMBER_OUTSIDE_VALID_RANGE")
        found = found[skip:skip + int(words[at("limit") + 1]) if at("limit") > 0 else None]
        return [self._pick(r, [c[1] for c in columns], name) for r in found], len(found)

    def _where(self, t, check, part):
        i = 0

        def word():
            return t[i].lower() if i < len(t) else ""

        def joined(kind, inner):
            nonlocal i
            tests = [inner()]
            while word() == kind:
                i += 1
                tests.append(inner())
            return lambda r: (any if kind == "or" else all)(test(r) for test in tests)

        def one():
            nonlocal i
            if t[i] == "(":
                i += 1
                inner = either()
                i += 1
                return inner
            path, op = check(t[i]), t[i + 1].lower()
            i += 2
            if op == "in":
                i += 1
                begin, depth = i, 1
                while depth:
                    depth += (t[i] == "(") - (t[i] == ")")
                    i += 1
                inside = t[begin:i - 1]
                if inside[0].lower() == "select":
                    values = {r["Id"] for r in self.select(" ".join(inside), part)[0]}
                else:
                    values = {str(literal(v)) for v in inside if v != ","}
                return lambda r: str(get(r, path)) in values or str(get(r, path))[:15] in values
            value = literal(t[i])
            i += 1
            if op == "like":
                pattern = re.sub(r"\\([%_])|%|_|[^\w\s]", lambda m: m[1] or {"%": ".*", "_": "."}.get(m[0]) or re.escape(m[0]), value)
                return lambda r: bool(re.fullmatch(pattern, get(r, path) or "", re.I | re.S))
            if op in ("=", "!="):
                return lambda r: same(get(r, path), value) == (op == "=")
            compare = {">": lambda a, b: a > b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b}[op]
            return lambda r: get(r, path) is not None and compare(get(r, path), value)

        def both():
            return joined("and", one)

        def either():
            return joined("or", both)
        test = either()
        if i < len(t):
            raise Refused(f"unexpected token: {t[i]}", code="MALFORMED_QUERY")
        return test

    @staticmethod
    def _pick(row, fields, name):
        out = {"attributes": {"type": name}}
        for field in fields:
            *parents, last = field.split(".")
            source, target = row, out
            for p in parents:
                source = get(source, p)
                if source is None:
                    target.setdefault(p, None)
                    target = None
                    break
                target = target.setdefault(p, {"attributes": {}})
            if target is not None:
                target[last] = get(source, last)
        return out

    def page(self, soql, part, cursor):
        if cursor:
            rows, total, begin = self.cursors[cursor]
        else:
            self.queries.append(soql)
            (rows, total), begin = self.select(soql, part), 0
        end = begin + self.page_size
        answer = {"totalSize": total, "done": end >= len(rows), "records": rows[begin:end]}
        if end < len(rows):
            self.next += 1
            key = f"01gFAKE{self.next}-{end}"
            self.cursors[key] = (rows, total, end)
            answer["nextRecordsUrl"] = f"/services/data/v68.0/{'tooling/' if part == 'tooling' else ''}query/{key}"
        return answer

    # ── Changes ──────────────────────────────────────────────────────────────

    def _bad_link(self, fields, record):
        for f in fields:
            value = record.get(f["name"])
            if f["type"] == "reference" and value and not any(r.get("Id") == value for rows in self.rows["data"].values() for r in rows):
                return f"invalid cross reference id: {value}"
        return ""

    def insert(self, name, records):
        fields, answers = self.objects[name]["fields"], []
        for record in records:
            record = {k: v for k, v in record.items() if k != "attributes"}
            strange = [k for k in record if not any(f["name"] == k and f["createable"] for f in fields)]
            missing = [f["name"] for f in fields if f["createable"] and not f["nillable"] and not f["defaultedOnCreate"] and f["type"] != "boolean" and record.get(f["name"]) is None]
            problem = (f"Unable to create/update fields: {strange[0]}" if strange else f"Required fields are missing: {missing}" if missing
                       else self._bad_link(fields, record) or self.refuse(name, record))
            if problem:
                answers.append(problem if isinstance(problem, dict) else {"success": False, "errors": [{"statusCode": "CUSTOM", "message": problem}]})
                continue
            self.next += 1
            new = f"{self.objects[name]['prefix'] or 'a00'}NEW{self.next:09d}AAA"
            self.rows["data"][name].append({"Id": new, **record})
            answers.append({"id": new, "success": True, "errors": []})
        return answers

    def update(self, name, records):
        answers = []
        for record in records:
            values = {k: v for k, v in record.items() if k not in ("attributes", "id", "Id")}
            row = next((r for r in self.rows["data"][name] if r["Id"] == (record.get("id") or record.get("Id"))), None)
            problem = self._bad_link(self.objects[name]["fields"], values) if row else "invalid cross reference id"
            if not problem:
                row.update(values)
            answers.append({"id": row and row["Id"], "success": not problem, "errors": [{"message": problem}] if problem else []})
        return answers

    def tooling_row(self, kind, record_id):
        row = next((r for r in self.rows["tooling"].get(kind, []) if r.get("Id") == record_id), None)
        if not row:
            raise Refused("The requested resource does not exist", 404, "NOT_FOUND")
        return row

    def tooling_record(self, kind, record_id):
        row = {**self.tooling_row(kind, record_id), "Metadata": self.metadata.get(record_id)}
        if kind == "FlowDefinition":
            on = next((f for f in self.rows["tooling"]["Flow"] if f["Id"] == row["ActiveVersionId"]), None)
            row["Metadata"] = {"activeVersionNumber": on["VersionNumber"] if on else 0}
        return row

    def change_tooling(self, kind, record_id, data):
        row = self.tooling_row(kind, record_id)
        if kind == "FlowDefinition":
            version = next((f for f in self.rows["tooling"]["Flow"] if f["DefinitionId"] == record_id and f["VersionNumber"] == data["activeVersionNumber"]), None)
            row["ActiveVersionId"] = version and version["Id"]
            return
        self.metadata[record_id] = data
        if "Active" in row:
            row["Active"] = data["active"]


class Salesforce(BaseAdapter):
    """The network. Every request of the app ends here."""

    def __init__(self):
        super().__init__()
        self.orgs = {HOME: Org(HOME), SANDBOX: Org(SANDBOX, "Acme Dev", True)}
        self.tokens, self.refresh, self.count = {}, {}, 0
        self.log, self.renewals, self.revoked = [], 0, 0
        self.identity_check = False  # Salesforce's website asks who you are, before it exports a report
        self.fail_next = []  # statuses or exceptions for the next requests
        self.rotate = True  # each refresh token works once, as in new External Client Apps

    def __call__(self):
        """Used instead of client.new_session()."""
        session = requests.Session()
        session.trust_env = False
        session.mount("https://", self)
        return session

    def close(self):
        pass

    @property
    def org(self):
        return self.orgs[HOME]

    def new_login(self, host=HOME):
        self.count += 1
        token, refresh = f"token{self.count}", f"refresh{self.count}"
        self.tokens[token], self.refresh[refresh] = host, host
        return {"access_token": token, "refresh_token": refresh, "instance_url": f"https://{host}"}

    def send(self, request, stream=False, timeout=None, verify=True, cert=None, proxies=None):
        parts = urlsplit(request.url)
        body = request.body or b""
        body = body.encode() if isinstance(body, str) else body
        self.log.append(f"{request.method} {parts.path}")
        problem = self.fail_next.pop(0) if self.fail_next and parts.path.startswith("/services/data/v") else None
        if isinstance(problem, Exception):
            raise problem
        if problem:
            status, data = problem, [{"errorCode": "SERVER_UNAVAILABLE", "message": "Server too busy"}]
        else:
            try:
                status, data = self.answer(request, parts.hostname, parts.path, {k: v[0] for k, v in parse_qs(parts.query).items()}, body)
            except Refused as err:
                status, data = err.status, [{"errorCode": err.code, "message": str(err)}]
        kind = "application/octet-stream"
        if isinstance(data, str):
            kind, data = "text/html" if data.lstrip()[:1] == "<" and "xml" not in data[:9] else "text/csv", data.encode()
        elif not isinstance(data, bytes):
            kind, data = "application/json", json.dumps(copy.deepcopy(data)).encode()
        response = requests.Response()
        response.status_code, response.url, response.request = status, request.url, request
        response.headers.update({"Content-Type": kind, "Content-Length": str(len(data)), "Sforce-Limit-Info": "api-usage=10/15000"})
        response.raw = HTTPResponse(body=io.BytesIO(data), status=status, headers=dict(response.headers), preload_content=False)
        return response

    def answer(self, request, host, path, query, body):
        if path == "/services/oauth2/token":
            return self.token(host, {k: v[0] for k, v in parse_qs(body.decode()).items()})
        if path == "/services/oauth2/revoke":
            self.revoked += 1
            return 200, {}
        if path == "/services/data/":
            return 200, [{"version": "67.0"}, {"version": "68.0"}, {"version": "9.0"}]
        if path.startswith("/services/Soap/m/"):
            return self.soap(body.decode())
        if query.get("export"):
            sid = (re.search(r"sid=([^;]+)", request.headers.get("Cookie", "")) or [0, ""])[1]
            if self.identity_check or sid not in self.tokens:
                return 200, "<!DOCTYPE html><html><body>Verify your identity</body></html>"
            return 200, '"Name","Amount"\n"Deal, A","1"\n\n\n"Pipeline"\n"Copyright (c) 2026 Acme"\n'
        token = request.headers.get("Authorization", "").replace("Bearer ", "")
        if self.tokens.get(token) != host:
            return 401, [{"errorCode": "INVALID_SESSION_ID", "message": "Session expired or invalid"}]
        if path == "/services/oauth2/userinfo":
            return 200, {"name": "Nahid Hasan", "preferred_username": "nahid@acme.test"}
        return self.rest(self.orgs[host], request, re.sub(r"^/services/data/v68\.0", "", path), query, body)

    def token(self, host, form):
        if "client_secret" in form:
            return 400, {"error": "invalid_request", "error_description": "the app must never send a secret"}
        if form["grant_type"] == "refresh_token":
            self.renewals += 1
            owner = self.refresh.pop(form["refresh_token"], None) if self.rotate else self.refresh.get(form["refresh_token"])
            return (200, self.new_login(owner)) if owner else (400, {"error": "invalid_grant", "error_description": "expired access/refresh token"})
        if not form.get("code_verifier"):
            return 400, {"error": "invalid_grant", "error_description": "code verifier missing"}
        return 200, self.new_login(SANDBOX if host.startswith("test.") else HOME)

    def soap(self, body):
        org = self.orgs.get(self.tokens.get(re.search(r"<met:sessionId>(.*?)<", body)[1]))
        if not org:
            return 500, '<?xml version="1.0"?><e><soapenv:Fault><faultstring>INVALID_SESSION_ID: Invalid Session ID</faultstring></soapenv:Fault></e>'
        if "describeMetadata" in body:
            found = "".join(f"<metadataObjects>{''.join(f'<childXmlNames>{c}</childXmlNames>' for c in t['children'])}<inFolder>{str(t['inFolder']).lower()}</inFolder><xmlName>{t['name']}</xmlName></metadataObjects>"
                            for t in org.types)
        else:
            asks = re.findall(r"<met:queries>(?:<met:folder>(.*?)</met:folder>)?<met:type>(.*?)</met:type>", body)
            items = [i for folder, kind in asks for i in org.items.get(f"{kind}/{folder}" if folder else kind, [])]
            found = "".join(f"<result><fullName>{escape(i['fullName'])}</fullName><namespacePrefix>{i.get('namespace') or ''}</namespacePrefix><manageableState>{i.get('state') or ''}</manageableState></result>"
                            for i in items)
        return 200, f'<?xml version="1.0"?><e>{found}</e>'

    def rest(self, org, request, path, query, body):
        method = request.method
        found = re.match(r"^(/tooling)?/query/?(.*)$", path)
        if found:
            if len(request.url) > 16_000:
                return 414, [{"errorCode": "URI_TOO_LONG", "message": "too long"}]
            return 200, org.page(query.get("q"), "tooling" if found[1] else "data", found[2])
        if path == "/sobjects":
            return 200, {"sobjects": [{"name": o["name"], "label": o["label"], "custom": o["custom"], "createable": o["createable"], "keyPrefix": o["prefix"], "queryable": True,
                                       "deprecatedAndHidden": False} for o in org.objects.values()]}
        found = re.match(r"^/sobjects/(\w+)/describe$", path)
        if found:
            if found[1] not in org.objects:
                raise Refused("The requested resource does not exist", 404, "NOT_FOUND")
            return 200, org.objects[found[1]]
        found = re.match(r"^/sobjects/\w+/(\w+)/(VersionData|Body)$", path)
        if found:
            if found[1] not in org.files:
                raise Refused("The file is gone", 404, "NOT_FOUND")
            return 200, b"hello " + found[1].encode()
        if path == "/composite/sobjects":
            records = json.loads(body)["records"]
            return 200, (org.insert if method == "POST" else org.update)(records[0]["attributes"]["type"], records)
        if path == "/limits":
            return 200, org.limits
        if path == "/tooling/apexCompileResults/":
            return 200, org.compile
        found = re.match(r"^/analytics/reports/(\w+)$", path)
        if found:
            if "spreadsheet" not in request.headers.get("Accept", ""):
                return 200, org.reports[found[1]]
            book, out = Workbook(), io.BytesIO()
            for n in range(org.excel_rows):
                book.active.append([n])
            book.save(out)
            return 200, out.getvalue()
        found = re.match(r"^/tooling/sobjects/(\w+)/(\w+)$", path)
        if found:
            if method == "PATCH":
                org.change_tooling(found[1], found[2], json.loads(body)["Metadata"])
                return 204, b""
            return 200, org.tooling_record(found[1], found[2])
        if path == "/metadata/deployRequest":
            return 201, self.deploy(org, request, body)
        found = re.match(r"^/metadata/deployRequest/(\w+)$", path)
        if found:
            return 200, {"deployResult": self.deploy_result(org, org.deploys[found[1]], method)}
        raise Refused(f"not in the pretend org: {path}", 404, "NOT_FOUND")

    @staticmethod
    def deploy(org, request, body):
        message = message_from_bytes(b"Content-Type: " + request.headers["Content-Type"].encode() + b"\r\n\r\n" + body)
        options, archive = (part.get_payload(decode=True) for part in message.get_payload())
        with zipfile.ZipFile(io.BytesIO(archive)) as box:
            files = {n: box.read(n).decode() for n in box.namelist()}
        org.next += 1
        key = f"0Af{org.next:012d}AAA"
        org.deploys[key] = {"files": files, "options": json.loads(options)["deployOptions"], "polls": 0, "fails": getattr(org, "tests_fail", False), "canceled": False}
        return {"id": key}

    @staticmethod
    def deploy_result(org, d, method):
        if method == "PATCH":
            d["canceled"] = True
        d["polls"] += 1
        if d["canceled"]:
            return {"done": True, "success": False, "status": "Canceled"}
        if d["polls"] < 2:
            return {"done": False, "status": "InProgress", "numberTestsCompleted": 1, "numberTestsTotal": 4}
        if d["fails"]:
            return {"done": True, "success": False, "status": "Failed", "details": {"runTestResult": {"failures": {"name": "AccountTest", "methodName": "works", "message": "Assertion failed"}}}}
        for name, text in d["files"].items():
            if name.endswith("-meta.xml"):
                row = next(t for t in org.rows["tooling"]["ApexTrigger"] if name == f"triggers/{t['Name']}.trigger-meta.xml")
                row["Status"] = "Active" if "<status>Active<" in text else "Inactive"
        return {"done": True, "success": True, "status": "Succeeded"}
