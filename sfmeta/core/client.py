"""
How the app talks to a Salesforce org. Every tool uses this one class, so these things
work the same everywhere:
  - results that come in pages are always read to the end
  - short Salesforce or network problems are tried again automatically
  - an ended login is renewed once, then the step is repeated
  - Stop works between two steps and in the middle of a download
"""

import json
import os
import re
import threading

import requests
from requests.adapters import HTTPAdapter

from .util import Cancelled, OrgError

FALLBACK_VERSION = "68.0"
WAITS = (1, 3, 8)  # seconds before each new try
TRY_AGAIN = {429, 502, 503, 504}
TRY_AGAIN_CODES = {"SERVER_UNAVAILABLE", "NETWORK", "TIMEOUT"}
EXCEL = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def new_session():
    session = requests.Session()
    session.mount("https://", HTTPAdapter(pool_connections=4, pool_maxsize=20))
    return session


class Login:
    """The login to one org. It stays in memory and is gone when the app closes."""

    def __init__(self, instance_url, access_token, refresh_token="", client_id="", login_url=""):
        self.instance_url = instance_url.rstrip("/")
        self.access_token, self.refresh_token = access_token, refresh_token
        self.client_id, self.login_url = client_id, login_url or self.instance_url
        self.http = new_session()
        self.api_version = FALLBACK_VERSION
        self.org = {"name": "", "kind": "unknown"}
        self.user = {"name": "", "username": ""}
        self.usage = None  # (used, allowed) API requests of the last 24 hours
        self.ended = False
        self._lock = threading.Lock()

    @property
    def host(self):
        return self.instance_url.replace("https://", "")

    @property
    def title(self):
        return self.org["name"] or self.host

    def renew(self, old_token):
        """Get a new access token. Many downloads can notice the end at once: only the first one asks."""
        with self._lock:
            if self.access_token != old_token:
                return True
            if self.ended or not self.refresh_token:
                self.ended = True
                return False
            try:
                res = self.http.post(f"{self.login_url}/services/oauth2/token", timeout=60, data={
                    "grant_type": "refresh_token", "client_id": self.client_id, "refresh_token": self.refresh_token})
            except requests.RequestException as err:
                raise OrgError("The connection was lost.", "NETWORK") from err
            data = _json(res)
            if res.ok and data.get("access_token"):
                self.access_token = data["access_token"]
                # New apps get a new refresh token each time; the old one stops working at once.
                self.refresh_token = data.get("refresh_token") or self.refresh_token
                return True
            if res.status_code >= 500 or res.status_code == 429:
                raise OrgError("Salesforce could not renew the login right now.", "NETWORK", res.status_code)
            self.ended = True
            return False

    def log_out(self):
        """Tell Salesforce to forget this login."""
        for token in filter(None, (self.refresh_token, self.access_token)):
            try:
                self.http.post(f"{self.instance_url}/services/oauth2/revoke", data={"token": token}, timeout=5)
            except requests.RequestException:
                pass
        self.access_token = self.refresh_token = ""
        self.ended = True

    def read_details(self):
        """The newest API version, the kind of org and the person's name."""
        try:
            versions = [v["version"] for v in _json(self.http.get(f"{self.instance_url}/services/data/", timeout=20), [])]
            versions = [v for v in versions if re.match(r"^\d+\.\d$", v)]
            self.api_version = max(versions, key=float, default=FALLBACK_VERSION)
        except (requests.RequestException, KeyError, TypeError):
            pass
        client = Client(self)
        try:
            org = client.query("SELECT Name, IsSandbox, OrganizationType FROM Organization LIMIT 1")[0]
            kind = "sandbox" if org["IsSandbox"] else "developer" if "developer" in (org.get("OrganizationType") or "").lower() else "production"
            self.org = {"name": org.get("Name") or "", "kind": kind}
        except (OrgError, LookupError):
            pass
        try:
            user = client.call("GET", "/services/oauth2/userinfo")
            self.user = {"name": user.get("name") or "", "username": user.get("preferred_username") or user.get("email") or ""}
        except OrgError:
            pass
        return self


def _json(res, default=None):
    try:
        return res.json()
    except ValueError:
        return {} if default is None else default


def read_error(res):
    """Turn a refused Salesforce answer into one clear error."""
    data = _json(res)
    first = data[0] if isinstance(data, list) and data else data if isinstance(data, dict) else {}
    code = first.get("errorCode") or first.get("error") or ""
    message = first.get("message") or first.get("error_description") or first.get("error") or f"Salesforce answered with HTTP {res.status_code}"
    if res.status_code == 401 or code == "INVALID_SESSION_ID":
        return OrgError("Your Salesforce login has ended.", "SESSION_EXPIRED", 401, True)
    return OrgError(message, code or "SALESFORCE_ERROR", res.status_code, True)


class Client:
    def __init__(self, login, cancel=None, on_retry=None, describes=None):
        self.login = login
        self.cancel = cancel or threading.Event()
        self.on_retry = on_retry
        self.describes = {} if describes is None else describes

    def using(self, cancel=None, on_retry=None):
        """The same org, but with another Stop button."""
        return Client(self.login, cancel, on_retry, self.describes)

    @property
    def base(self):
        return f"/services/data/v{self.login.api_version}"

    def check(self):
        if self.cancel.is_set():
            raise Cancelled()

    # ── One step ─────────────────────────────────────────────────────────────

    def call(self, method, path, *, write=False, handle=_json, headers=None, timeout=120, **send):
        """
        write: a change in Salesforce. It is only repeated when Salesforce clearly refused it,
        never when the answer got lost (it could happen twice).
        handle: gets the answer. It runs inside the retry, so a broken download starts again.
        """
        url = self.login.instance_url + (path if path.startswith("/services/") else self.base + path)
        renewed, tries = False, 0
        while True:
            if not write or tries:
                self.check()
            token = self.login.access_token
            try:
                res = self.login.http.request(method, url, timeout=(20, timeout), allow_redirects=False,
                                              headers={"Authorization": f"Bearer {token}", **(headers or {})}, **send)
                with res:
                    if 200 <= res.status_code < 300:
                        usage = re.search(r"api-usage=(\d+)/(\d+)", res.headers.get("Sforce-Limit-Info", ""))
                        if usage:
                            self.login.usage = (int(usage[1]), int(usage[2]))
                        return handle(res)
                    problem = read_error(res)
            except requests.exceptions.SSLError as err:
                raise OrgError("A secure connection was not possible. A company proxy or antivirus may be in between.", "SSL") from err
            except (requests.exceptions.ConnectTimeout, requests.exceptions.ProxyError) as err:
                problem = OrgError(f"Could not reach Salesforce ({type(err).__name__}).", "NETWORK", refused=True)
            except requests.exceptions.ReadTimeout:
                problem = OrgError("Salesforce took too long to answer.", "TIMEOUT")
            except requests.RequestException as err:
                never_sent = "NewConnectionError" in repr(err) or "NameResolutionError" in repr(err)
                problem = OrgError("The connection was lost." if not never_sent else "Could not reach Salesforce. Check your internet connection.", "NETWORK", refused=never_sent)

            if problem.code == "SESSION_EXPIRED":
                if not renewed and self.login.renew(token):
                    renewed = True
                    continue
                self.login.ended = True
                raise OrgError("Your Salesforce login has ended. Log in again, then start once more.", "LOGIN_ENDED", 401)

            can_repeat = problem.status in TRY_AGAIN or problem.code in TRY_AGAIN_CODES
            if not can_repeat or (write and not problem.refused) or tries >= len(WAITS):
                if write and can_repeat and not problem.refused:
                    problem.code = "UNCERTAIN"
                raise problem
            if self.on_retry:
                self.on_retry(f"{problem} Trying again…")
            if self.cancel.wait(WAITS[tries]):
                raise Cancelled()
            tries += 1

    # ── Reading ──────────────────────────────────────────────────────────────

    def pages(self, soql, tooling=False):
        """Page after page: (records, total)."""
        page = self.call("GET", ("/tooling" if tooling else "") + "/query", params={"q": soql})
        while True:
            yield page.get("records") or [], page.get("totalSize", 0)
            if not page.get("nextRecordsUrl"):
                return
            page = self.call("GET", page["nextRecordsUrl"])

    def query(self, soql, tooling=False, on_page=None):
        """All records of a query."""
        records = []
        for part, total in self.pages(soql, tooling):
            records += part
            if on_page:
                on_page(len(records), total)
        return records

    def tooling(self, soql, **options):
        return self.query(soql, tooling=True, **options)

    def record(self, kind, record_id):
        """One Tooling record with its Metadata. Salesforce gives the Metadata of only one record at a time."""
        return self.call("GET", f"/tooling/sobjects/{kind}/{record_id}")

    def describe(self, name):
        """Fields and settings of an object (remembered until you log out or press Reload)."""
        if name not in self.describes:
            self.describes[name] = self.call("GET", f"/sobjects/{name}/describe")
        return self.describes[name]

    def objects(self):
        found = self.call("GET", "/sobjects").get("sobjects", [])
        return sorted(({"name": o["name"], "label": o.get("label") or o["name"], "custom": bool(o.get("custom")), "createable": bool(o.get("createable")),
                        "prefix": o.get("keyPrefix") or ""} for o in found if o.get("queryable") and not o.get("deprecatedAndHidden")),
                      key=lambda o: o["name"].lower())

    def limits(self):
        return self.call("GET", "/limits")

    def compile(self):
        """Asks Salesforce to compile the Apex that it marked as invalid. It does not change any code."""
        if float(self.login.api_version) < 68:
            raise OrgError("This check needs API version 68 or newer.")
        return self.call("POST", "/tooling/apexCompileResults/", json={}, timeout=290)

    def download(self, path, target):
        """Save a file straight to the disk, so large files do not fill the memory. Returns the size."""
        part = target + ".part"

        def save(res):
            expected = None if res.headers.get("Content-Encoding") else res.headers.get("Content-Length")
            size = 0
            with open(part, "wb") as out:
                for piece in res.iter_content(256 * 1024):
                    self.check()
                    out.write(piece)
                    size += len(piece)
            if expected and size != int(expected):
                raise requests.ConnectionError("The download is not complete")
            os.replace(part, target)
            return size
        try:
            return self.call("GET", path, handle=save, stream=True, timeout=300)
        finally:
            if os.path.exists(part):
                os.remove(part)

    # ── Reports ──────────────────────────────────────────────────────────────

    def report_json(self, report_id):
        return self.call("GET", f"/analytics/reports/{report_id}", params={"includeDetails": "true"}, timeout=290)

    def report_excel(self, report_id):
        """The formatted Excel file. Salesforce documents POST for this; older orgs know GET."""
        ask = lambda method: self.call(method, f"/analytics/reports/{report_id}", handle=lambda r: r.content, timeout=590,
                                       headers={"Accept": EXCEL, "Content-Type": "application/json"})
        try:
            data = ask("POST")
            if data[:2] == b"PK":
                return data
        except OrgError as err:
            if err.status not in (400, 405, 415):
                raise
        data = ask("GET")
        if data[:2] != b"PK":
            raise OrgError("Salesforce did not send an Excel file for this report.")
        return data

    def report_page(self, report_id):
        """
        The CSV from the export address of the Salesforce website. It has no row limit, but since July 2026
        most paid orgs ask the person to confirm who they are there. Then this gives None.
        """
        url = f"{self.login.instance_url}/{report_id}?isdtp=p1&export=1&enc=UTF-8&xf=csv"
        self.check()
        try:
            res = self.login.http.get(url, cookies={"sid": self.login.access_token}, timeout=(20, 290))
        except requests.RequestException:
            return None
        finally:
            self.login.http.cookies.clear()  # the token must not travel with later calls
        text = res.content.decode("utf-8", "replace")
        is_page = text.lstrip()[:200].lower().startswith(("<!doctype", "<html", "<script", "<head", "<?xml"))
        return None if not res.ok or is_page or "text/html" in res.headers.get("Content-Type", "") else text

    # ── Changing ─────────────────────────────────────────────────────────────

    def _collection(self, method, name, records):
        body = {"allOrNone": False, "records": [{**r, "attributes": {"type": name}} for r in records]}
        return self.call(method, "/composite/sobjects", write=True, json=body)

    def insert(self, name, records):
        return self._collection("POST", name, records)

    def update(self, name, records):
        return self._collection("PATCH", name, records)

    def switch_item(self, kind, record_id, active, version_number=0):
        """
        Turn one validation rule, workflow rule or flow on or off.
        Salesforce wants the whole Metadata back, so it is read right before the change. Afterwards the
        item is read again: only what Salesforce confirms counts as done.
        """
        path = f"/tooling/sobjects/{kind}/{record_id}"

        def read():
            data = self.call("GET", path).get("Metadata")
            if not data:
                raise OrgError("Salesforce did not give the details of this item. Check your permissions.", status=403)
            return data
        is_flow = kind == "FlowDefinition"
        change = {"activeVersionNumber": version_number if active else 0} if is_flow else {"active": active}
        self.call("PATCH", path, write=True, json={"Metadata": {**read(), **change}})
        after = read()
        is_on = (after.get("activeVersionNumber") or 0) > 0 if is_flow else after.get("active") is True
        if is_on != active:
            raise OrgError(f"Salesforce accepted the change, but the item is still {'on' if is_on else 'off'}.", "NOT_CHANGED")

    def start_deploy(self, zip_bytes):
        options = {"allowMissingFiles": False, "checkOnly": False, "ignoreWarnings": False, "performRetrieve": False,
                   "purgeOnDelete": False, "rollbackOnError": True, "singlePackage": True}
        # No testLevel: Salesforce uses its own default. Production runs all local tests, a sandbox none.
        files = {"json": (None, json.dumps({"deployOptions": options}), "application/json"), "file": ("deploy.zip", zip_bytes, "application/zip")}
        return self.call("POST", "/metadata/deployRequest", write=True, files=files)["id"]

    def deploy_state(self, deploy_id):
        r = self.call("GET", f"/metadata/deployRequest/{deploy_id}", params={"includeDetails": "true"}).get("deployResult") or {}
        many = lambda value: value if isinstance(value, list) else [value] if value else []
        details = r.get("details") or {}
        tests = details.get("runTestResult") or {}
        problems = [(f.get("fullName", ""), f.get("problem", "")) for f in many(details.get("componentFailures"))]
        problems += [(f"Test {f.get('name')}.{f.get('methodName')}", f.get("message", "")) for f in many(tests.get("failures"))]
        problems += [(w.get("name") or "Test coverage", w.get("message", "")) for w in many(tests.get("codeCoverageWarnings"))]
        return {"done": bool(r.get("done")), "success": bool(r.get("success")), "status": r.get("status") or "Pending", "error": r.get("errorMessage") or "",
                "tests_run": r.get("numberTestsCompleted") or 0, "tests_all": r.get("numberTestsTotal") or 0, "problems": problems[:20]}

    def cancel_deploy(self, deploy_id):
        self.call("PATCH", f"/metadata/deployRequest/{deploy_id}", write=True, json={"deployResult": {"status": "Canceling"}})
