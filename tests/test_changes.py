"""Everything that writes to Salesforce: SF Switch and Restore. And the backup it needs."""

import json
import threading

from sfmeta.core.client import Client
from sfmeta.core.util import OrgError
from sfmeta.tools import backup, restore, switch

from .helpers import OrgTest, names_in, read_in
from .pretend_salesforce import SANDBOX

OBJECTS = ["Account", "Contact", "Invoice__c"]


class Switch(OrgTest):
    def change(self, *names, cancel=None):
        items, self.problems = switch.load_items(self.job())
        chosen = [{**i, "active": not i["active"]} for i in items if i["name"] in names]
        self.assertEqual(len(chosen), len(names))
        r = switch.deploy_changes(self.job(cancel), chosen, pause=0)
        return r, {i["name"]: r["done"].get(i["id"], "not tried") for i in chosen}

    def states(self):
        items, _ = switch.load_items(self.job())
        return {i["name"]: i["active"] for i in items}

    def test_every_kind_and_back(self):
        names = ("Name_Needed", "Old Alert", "Account After", "AccountTrigger", "InvoiceTrigger")
        before = self.states()
        r, done = self.change(*names)
        self.assertEqual((r["tone"], set(done.values())), ("good", {""}))
        self.assertEqual({n: self.states()[n] for n in names}, {n: not before[n] for n in names})
        self.change(*names)
        self.assertEqual(self.states(), before)

    def test_the_rest_of_a_rule_stays(self):
        self.change("Name_Needed")
        rule = next(r for r in self.sf.org.rows["tooling"]["ValidationRule"] if r["ValidationName"] == "Name_Needed")
        kept = self.sf.org.metadata[rule["Id"]]
        self.assertEqual((kept["active"], kept["errorDisplayField"]), (False, "Rating__c"))
        self.assertIn("ISBLANK", kept["errorConditionFormula"])

    def test_the_deployment_is_all_or_nothing_and_keeps_the_code(self):
        self.change("AccountTrigger")
        d = list(self.sf.org.deploys.values())[0]
        self.assertTrue(d["options"]["rollbackOnError"])
        self.assertNotIn("testLevel", d["options"])
        self.assertIn("Trigger.new", d["files"]["triggers/AccountTrigger.trigger"])
        self.assertIn("<apiVersion>38.0</apiVersion>", d["files"]["triggers/AccountTrigger.trigger-meta.xml"])

    def test_failed_tests_are_shown_and_nothing_changes(self):
        self.sf.org.tests_fail = True
        r, done = self.change("AccountTrigger", "Name_Needed")
        self.assertEqual((r["tone"], done["Name_Needed"]), ("warn", ""))
        self.assertIn("Assertion failed", done["AccountTrigger"])
        self.assertTrue(self.states()["AccountTrigger"])

    def test_items_of_packages_are_locked(self):
        items, _ = switch.load_items(self.job())
        self.assertTrue(next(i for i in items if "Locked" in i["name"])["locked"])

    def test_stop_before_the_first_change(self):
        cancel = threading.Event()
        cancel.set()
        before = self.states()
        self.change("Name_Needed", "AccountTrigger", cancel=cancel)
        self.assertEqual(self.states(), before)


class BackupAndRestore(OrgTest):
    def setUp(self):
        super().setUp()
        backup.make_backup(self.job(), self.path("b.zip"), OBJECTS)
        self.saved = restore.read_backup(self.path("b.zip"))

    def into_sandbox(self):
        """An empty sandbox, where the user and the record type have other Ids."""
        self.target = self.sf.orgs[SANDBOX]
        for name in OBJECTS:
            self.target.rows["data"][name] = []
        self.target.rows["data"]["User"] = [{"Id": "005000000000009AAA", "Name": "N", "Username": "nahid@acme.test.dev", "IsActive": True}]
        self.target.rows["data"]["RecordType"][0]["Id"] = "012000000000077AAA"
        self.client = Client(self.log_in(SANDBOX))
        self.plan = restore.check_restore(self.job(), self.saved)
        return restore.run_restore(self.job(), self.saved, self.plan)

    def test_the_zip(self):
        self.assertEqual(names_in(self.path("b.zip")), ["Account.csv", "Contact.csv", "Invoice__c.csv", "metadata.json"])
        self.assertIn("রহিম ট্রেডার্স", read_in(self.path("b.zip"), "Account.csv"))
        self.assertIn("relationships", json.loads(read_in(self.path("b.zip"), "metadata.json")))

    def test_the_preview_writes_nothing(self):
        before = len(self.sf.log)
        plan = restore.check_restore(self.job(), self.saved)
        self.assertTrue(plan["same_org"] and plan["still_there"])
        self.assertFalse([line for line in self.sf.log[before:] if "composite" in line])

    def test_restore_into_another_org(self):
        r = self.into_sandbox()
        self.assertEqual((r["tone"], dict(r["numbers"])["Inserted"], dict(r["numbers"])["Failed"]), ("good", 9, 0))
        rows = self.target.rows["data"]
        accounts = {a["Name"]: a for a in rows["Account"]}
        first, third = accounts["Account 1"], accounts["Account 3"]
        self.assertEqual(first["ParentId"], third["Id"])  # a parent of the same object
        contact = next(c for c in rows["Contact"] if c["Id"] == first["Main_Contact__c"])  # a circle: Account → Contact → Account
        self.assertEqual(contact["AccountId"], first["Id"])
        self.assertEqual(rows["Invoice__c"][0]["Account__c"], first["Id"])
        self.assertEqual({a["RecordTypeId"] for a in rows["Account"]}, {"012000000000077AAA"})
        self.assertEqual(first["Notes__c"], "line 1\nline 2")

    def test_a_refused_record_is_counted(self):
        self.sf.orgs[SANDBOX].refuse = lambda name, record: "Validation rule: no" if record.get("Name") == "Account 5" else None
        r = self.into_sandbox()
        self.assertEqual((r["tone"], dict(r["numbers"])["Failed"]), ("warn", 1))

    def test_other_files_are_refused(self):
        with open(self.path("x.zip"), "w") as f:
            f.write("no zip")
        with self.assertRaises(OrgError):
            restore.read_backup(self.path("x.zip"))

    def test_parents_come_first(self):
        links = {"C": [{"references": "B"}], "B": [{"references": "A"}], "A": [{"references": "A"}]}
        self.assertEqual(restore.sort_by_dependency(["C", "B", "A"], links), ["A", "B", "C"])
