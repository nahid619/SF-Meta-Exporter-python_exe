"""Login, retries, settings and the small helpers."""

import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import requests

from sfmeta.core import auth, settings, util
from sfmeta.core.client import Client
from sfmeta.core.util import Cancelled, OrgError

from .helpers import OrgTest


class Helpers(unittest.TestCase):
    def test_soql_texts(self):
        self.assertEqual(util.quote("O'Hara\\"), "'O\\'Hara\\\\'")
        self.assertEqual(util.like("50%_a'"), "'%50\\%\\_a\\'%'")

    def test_ids(self):
        self.assertEqual(util.id18("001D000000IqhSL"), "001D000000IqhSLIAZ")

    def test_time(self):
        self.assertEqual(util.parse_time("2026-01-02T03:04:05.000+0000").isoformat(), "2026-01-02T03:04:05+00:00")
        self.assertIsNone(util.parse_time("soon"))

    def test_the_pool_keeps_the_order_and_shows_problems(self):
        self.assertEqual(util.pool(range(20), 4, lambda n: n * 2), [n * 2 for n in range(20)])
        with self.assertRaises(ZeroDivisionError):
            util.pool([1, 0], 2, lambda n: 1 / n)


class LoginAddress(unittest.TestCase):
    def test_typed_addresses(self):
        for text, wanted in {
            "acme": "https://acme.my.salesforce.com", " https://Acme.lightning.force.com/lightning/page ": "https://acme.my.salesforce.com",
            "acme--dev.sandbox.my": "https://acme--dev.sandbox.my.salesforce.com", "acme.my.salesforce.com": "https://acme.my.salesforce.com",
            "acme.my.salesforce.com.evil.example": None, "https://evil.example/acme.my.salesforce.com": None, "https://user@acme.my.salesforce.com": None, "": None, "a b": None,
        }.items():
            with self.subTest(text):
                self.assertEqual(auth.login_url(text), wanted)

    def test_known_problems_get_a_plain_answer(self):
        self.assertIn(auth.CALLBACK, auth.explain("redirect_uri_mismatch", "redirect_uri must match configuration"))
        self.assertIn("Permitted Users", auth.explain("access_denied", "end-user denied authorization"))


class BrowserLogin(OrgTest):
    def setUp(self):
        super().setUp()
        self.swap(auth, "PORT", 48888)  # not the real port: maybe the app is open right now

    def visit(self, **answer):
        """A browser that comes back with this answer."""
        def browser(address):
            asked = {k: v[0] for k, v in parse_qs(urlsplit(address).query).items()}
            self.asked = asked
            query = "&".join(f"{k}={v}" for k, v in {"state": asked["state"], **answer}.items())

            def go():
                try:
                    urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:48888/callback?{query}", timeout=5).read()
                except urllib.error.HTTPError as err:
                    self.refused = err.code
                    attempt.cancel.set()
            threading.Thread(target=go, daemon=True).start()
        attempt = auth.BrowserLogin("KEY", "https://login.salesforce.com")
        return attempt.run(browser)

    def test_login(self):
        login = self.visit(code="abc")
        self.assertEqual((login.title, login.org["kind"], login.user["name"], login.api_version), ("Acme Ltd", "production", "Nahid Hasan", "68.0"))
        self.assertEqual((self.asked["code_challenge_method"], self.asked["redirect_uri"]), ("S256", "http://localhost:8888/callback"))
        self.assertNotIn("client_secret", self.asked)

    def test_a_refused_login(self):
        with self.assertRaisesRegex(OrgError, "Permitted Users"):
            self.visit(error="access_denied")

    def test_a_wrong_state_is_not_taken(self):
        with self.assertRaises(Cancelled):
            self.visit(code="abc", state="other")
        self.assertEqual(self.refused, 404)


class Calls(OrgTest):
    def test_all_pages_are_read(self):
        self.sf.org.page_size = 2
        self.assertEqual(len(self.client.query("SELECT Id FROM Account")), 5)

    def test_an_ended_login_is_renewed_once_for_all(self):
        self.sf.tokens.clear()
        found = util.pool(range(8), 8, lambda n: self.client.query("SELECT Id FROM Account"))
        self.assertEqual([len(f) for f in found], [5] * 8)
        self.assertEqual(self.sf.renewals, 1)

    def test_a_login_that_cannot_be_renewed(self):
        self.sf.tokens.clear()
        self.sf.refresh.clear()
        with self.assertRaises(OrgError) as caught:
            self.client.query("SELECT Id FROM Account")
        self.assertEqual(caught.exception.code, "LOGIN_ENDED")
        self.assertTrue(self.login.ended)

    def test_short_problems_are_tried_again(self):
        self.sf.fail_next = [503, requests.ConnectionError("lost"), 503]
        self.assertEqual(len(self.client.query("SELECT Id FROM Account")), 5)

    def test_a_lost_answer_never_writes_twice(self):
        self.sf.fail_next = [requests.ConnectionError("lost")]
        with self.assertRaises(OrgError) as caught:
            self.client.insert("Account", [{"Name": "x"}])
        self.assertEqual(caught.exception.code, "UNCERTAIN")
        self.assertEqual(sum("composite" in line for line in self.sf.log), 1)

    def test_stop(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            Client(self.login, cancel).query("SELECT Id FROM Account")

    def test_the_problem_of_salesforce_is_shown(self):
        with self.assertRaisesRegex(OrgError, "No such column 'Nam'"):
            self.client.query("SELECT Nam FROM Account")

    def test_log_out(self):
        self.login.log_out()
        self.assertEqual((self.sf.revoked, self.login.access_token, self.login.refresh_token), (2, "", ""))


class Settings(OrgTest):
    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ, {"SFMETA_SETTINGS": self.path("settings")})
        patch.start()
        self.addCleanup(patch.stop)

    def test_kept(self):
        settings.Settings().set(theme="light", folder="C:/নথি")
        self.assertEqual(settings.Settings().get("folder"), "C:/নথি")

    def test_the_key_of_the_old_version_is_taken_over(self):
        with open(self.path("sfmetaexporter_settings.json"), "w") as f:
            json.dump({"oauth_client_id": "3MVGold"}, f)
        with mock.patch.object(settings, "app_folder", lambda: self.folder):
            self.assertEqual(settings.Settings().get("consumer_key"), "3MVGold")

    def test_a_damaged_file_does_not_stop_the_app(self):
        os.makedirs(self.path("settings"))
        with open(self.path("settings/settings.json"), "w") as f:
            f.write("{")
        self.assertEqual(settings.Settings().data, {})
