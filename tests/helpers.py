"""What every test needs: a login to the pretend org, an empty folder and easy ways to read the results."""

import csv
import os
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

import openpyxl

from sfmeta.core import auth, client
from sfmeta.core.job import Job

from .pretend_salesforce import HOME, Salesforce


class OrgTest(unittest.TestCase):
    def setUp(self):
        self.sf = Salesforce()
        for part in (client, auth):
            self.swap(part, "new_session", self.sf)
        self.swap(client, "WAITS", (0, 0, 0))
        self.folder = tempfile.mkdtemp(prefix="sfmeta-")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.login = self.log_in()
        self.client = client.Client(self.login)

    def swap(self, place, name, value):
        patch = mock.patch.object(place, name, value)
        patch.start()
        self.addCleanup(patch.stop)

    def log_in(self, host=HOME):
        t = self.sf.new_login(host)
        return client.Login(t["instance_url"], t["access_token"], t["refresh_token"], "KEY", "https://login.salesforce.com").read_details()

    def job(self, cancel=None):
        self.last = Job(self.client, "Acme Ltd", cancel=cancel)
        return self.last

    def path(self, name):
        return os.path.join(self.folder, name)

    def logs(self, *kinds):
        return [text for what, data in list(self.last.messages.queue) if what == "log" for kind, text in [data] if not kinds or kind in kinds]

    def set_rows(self, name, rows):
        self.sf.org.rows["data"][name] = rows


def book(path):
    """{sheet: [rows]}, empty cells as ''."""
    found = openpyxl.load_workbook(path)
    try:
        return {s.title: [["" if v is None else v for v in row] for row in s.iter_rows(values_only=True)] for s in found}
    finally:
        found.close()


def lines(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.reader(f))


def names_in(path):
    with zipfile.ZipFile(path) as box:
        return sorted(box.namelist())


def read_in(path, name):
    with zipfile.ZipFile(path) as box:
        return box.read(name).decode("utf-8-sig")
