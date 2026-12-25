"""
Login with the person's own browser (OAuth 2.0 with PKCE, as Salesforce recommends).

The browser can use passkeys, security keys and single sign-on. A small window inside an app often
cannot, and Salesforce now requires a passkey or security key for admins.

How it works: the app waits on http://localhost:8888/callback. Salesforce sends the browser
there after the login, with a code that only this app can turn into a login.
"""

import base64
import hashlib
import html
import os
import re
import secrets
import socket
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import requests

from .client import Login, _json, new_session
from .util import Cancelled, OrgError

PORT = 8888
CALLBACK = f"http://localhost:{PORT}/callback"  # the same address as in older versions, so old Consumer Keys still work
TIMEOUT = 300  # seconds
ALLOWED = (".salesforce.com", ".force.com", ".salesforce.mil")


def is_salesforce_host(host):
    """The check looks at how the name ENDS, so x.salesforce.com.evil.example is refused."""
    return bool(re.match(r"^(?=.{1,253}$)[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$", host or "")) and host.endswith(ALLOWED)


def login_url(text):
    """
    What a person types → the login address, or None when it is not a Salesforce address.
      mycompany                                  → https://mycompany.my.salesforce.com
      https://mycompany.lightning.force.com/...  → https://mycompany.my.salesforce.com
    """
    text = (text or "").strip().lower()
    if not text:
        return None
    try:
        parts = urlsplit(text if "://" in text else f"https://{text}")
        host = parts.hostname or ""
        if parts.scheme not in ("https", "http") or parts.port or parts.username or parts.password:
            return None
    except ValueError:
        return None
    if re.match(r"^[a-z0-9-]+$", host):
        host += ".my.salesforce.com"
    elif re.match(r"^[a-z0-9-]+(\.(sandbox|develop|scratch|trailblaze|demo|patch|free))?\.my$", host):
        host += ".salesforce.com"
    elif host.endswith(".lightning.force.com"):
        host = host[:-len(".lightning.force.com")] + ".my.salesforce.com"
    return f"https://{host}" if is_salesforce_host(host) else None


PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><title>SF Meta Exporter</title>
<style>body{{font:18px/1.6 "Segoe UI",system-ui,sans-serif;background:#0b1322;color:#f2f6fd;display:grid;place-items:center;min-height:100vh;margin:0}}
main{{max-width:480px;padding:40px;background:#15213a;border:1px solid #344768;border-radius:16px}}h1{{font-size:24px;margin:0 0 10px}}p{{margin:0;color:#c9d4e6}}</style>
<main><h1>{title}</h1><p>{text}</p></main></html>"""


class _Server(HTTPServer):
    # On Mac and Linux a second login right after the first needs this. On Windows it would let two programs share the port.
    allow_reuse_address = os.name != "nt"


class _Server6(_Server):
    address_family = socket.AF_INET6


class BrowserLogin:
    """One attempt to log in. run() waits for the browser and gives a Login."""

    def __init__(self, client_id, url, force=True):
        self.client_id, self.url = (client_id or "").strip(), url
        self.state = secrets.token_urlsafe(24)
        self.verifier = secrets.token_urlsafe(64)
        self.cancel = threading.Event()
        self.answer = None
        self._answered = threading.Event()
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest()).rstrip(b"=").decode()
        params = {"response_type": "code", "client_id": self.client_id, "redirect_uri": CALLBACK, "state": self.state,
                  "code_challenge": challenge, "code_challenge_method": "S256"}
        if force:
            params["prompt"] = "login"  # always ask, or the browser would take the org it used last
        self.address = f"{url}/services/oauth2/authorize?{urlencode(params)}"

    def _servers(self):
        """"localhost" can mean IPv4 or IPv6, depending on the browser. Listen to both when possible."""
        login = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 10

            def do_GET(self):
                parts = urlsplit(self.path)
                data = {k: v[0] for k, v in parse_qs(parts.query).items()}
                if parts.path != "/callback" or not secrets.compare_digest(data.get("state", "").encode(), login.state.encode()):
                    return self._page(404, "This page is not part of a login", "Go back to SF Meta Exporter and start again.")
                login.answer = data
                if "code" in data:
                    self._page(200, "You are logged in", "You can close this tab and go back to SF Meta Exporter.")
                else:
                    self._page(200, "The login did not work", html.escape(data.get("error_description") or data.get("error") or "No details from Salesforce."))
                login._answered.set()

            def _page(self, status, title, text):
                body = PAGE.format(title=title, text=text).encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        try:
            servers = [_Server(("127.0.0.1", PORT), Handler)]
        except OSError as err:
            raise OrgError(f"Another program on this computer uses port {PORT}, which the login needs. Often this is Jupyter or a second copy of this app. Close it and try again.", "PORT") from err
        try:
            servers.append(_Server6(("::1", PORT), Handler))
        except OSError:
            pass
        return servers

    def run(self, open_browser=webbrowser.open):
        if not self.client_id:
            raise OrgError("Enter your Consumer Key first.", "NO_KEY")
        servers = self._servers()
        for s in servers:
            threading.Thread(target=s.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
        try:
            open_browser(self.address)
            for _ in range(TIMEOUT * 5):
                if self._answered.wait(0.2) or self.cancel.is_set():
                    break
        finally:
            for s in servers:
                s.shutdown()
                s.server_close()
        if self.cancel.is_set():
            raise Cancelled()
        if not self.answer:
            raise OrgError("The login took longer than 5 minutes. Start again.", "TIMEOUT")
        if "code" not in self.answer:
            raise OrgError(explain(self.answer.get("error", ""), self.answer.get("error_description", "")), self.answer.get("error", "ERROR"))
        return self._exchange(self.answer["code"])

    def _exchange(self, code):
        try:
            res = new_session().post(f"{self.url}/services/oauth2/token", timeout=60, data={
                "grant_type": "authorization_code", "code": code, "client_id": self.client_id, "redirect_uri": CALLBACK, "code_verifier": self.verifier})
        except requests.RequestException as err:
            raise OrgError("Could not reach Salesforce. Check your internet connection.", "NETWORK") from err
        data = _json(res)
        if not res.ok or not data.get("access_token"):
            raise OrgError(explain(data.get("error", ""), data.get("error_description", "") or f"HTTP {res.status_code}"), data.get("error", "ERROR"))
        parts = urlsplit(data.get("instance_url", ""))
        if parts.scheme != "https" or not is_salesforce_host(parts.hostname):
            raise OrgError("Salesforce sent an address that does not belong to Salesforce.")
        return Login(data["instance_url"], data["access_token"], data.get("refresh_token", ""), self.client_id, self.url).read_details()


HELP = [
    (r"app_not_found|client identifier invalid|invalid_client_id", "This Consumer Key does not belong to this org. Check the org type, or create the app in this org with the setup guide."),
    (r"redirect_uri", f"The callback address is missing in your External Client App. Add {CALLBACK} there, then wait 2 to 10 minutes."),
    (r"access_denied|user denied", "Salesforce refused the login. You clicked Deny, or your user may not use this app. Set Permitted Users to \"All users can self-authorize\"."),
    (r"invalid client credentials|client_secret|consumer secret", "Turn off \"Require secret for Web Server Flow\" in your External Client App. This app never uses the secret."),
    (r"ip restricted|ip_restricted", "Your IP address is not allowed. Set IP Relaxation to \"Relax IP restrictions\" in the app's policies."),
    (r"inactive|not_approved|not admin approved", "An admin must allow this app for your user first."),
    (r"expired authorization code|invalid_grant", "The login code was too old or already used. Start again."),
]


def explain(error, description):
    text = f"{error} {description}".strip()
    for pattern, answer in HELP:
        if re.search(pattern, text, re.I):
            return f"{answer}\n\nSalesforce said: {text}"
    return text or "The login did not work."
