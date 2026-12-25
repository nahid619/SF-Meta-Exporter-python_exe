"""Everything that only reads Salesforce."""

import os
import threading

from sfmeta.core.util import Cancelled, OrgError
from sfmeta.tools import attachments, audit, automation, compare, files, health, metadata, package_xml, permissions, picklist, reports, soql

from .helpers import OrgTest, book, lines, names_in, read_in
from .pretend_salesforce import SANDBOX

OBJECTS = ["Account", "Contact", "Invoice__c"]


class Picklists(OrgTest):
    def test_all_values(self):
        r = picklist.export_picklists(self.job(), self.path("p.xlsx"), OBJECTS)
        self.assertEqual(r["tone"], "good")
        rows = book(r["files"][0])["Picklist Data"][3:]
        values = {(row[2], row[4]): row[5] for row in rows}
        self.assertEqual(values["Rating__c", "Hot"], "Active")
        self.assertEqual(values["Rating__c", "Cold"], "Inactive")  # only the Tooling API knows inactive values
        self.assertEqual(values["Region__c", "Old"], "Inactive")  # from a global value set
        self.assertIn("ঢাকা", [row[3] for row in rows])

    def test_every_layout(self):
        for layout, as_csv, name in (("single", False, "a.xlsx"), ("tabs", False, "b.xlsx"), ("files", False, "c.zip"), ("single", True, "d.csv"), ("files", True, "e.zip")):
            with self.subTest(name):
                r = picklist.export_picklists(self.job(), self.path(name), OBJECTS, layout, as_csv)
                self.assertTrue(os.path.getsize(r["files"][0]) > 100)

    def test_stop_leaves_no_file(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(Cancelled):
            picklist.export_picklists(self.job(cancel), self.path("p.xlsx"), OBJECTS)
        self.assertEqual(os.listdir(self.folder), [])


class Fields(OrgTest):
    def rows(self, **options):
        r = metadata.export_metadata(self.job(), self.path("m.xlsx"), OBJECTS, "tabs", **options)
        self.data = book(r["files"][0])
        return {name: {row[headers.index("API Name")]: dict(zip(headers, row)) for row in rows[3:]}
                for name, rows in self.data.items() for headers in [rows[2]] if "API Name" in headers}

    def test_fields(self):
        rows = self.rows()
        amount = rows["Invoice"]["Amount__c"]
        self.assertEqual(amount["Description"], "Total with tax")
        self.assertEqual(rows["Account"]["Rating__c"]["Description"], "How important")

    def test_where_a_field_is_used(self):
        """In a formula, a flow, code and a component, but not only because the same letters are there."""
        rows = self.rows()
        usage = [h for h in rows["Account"]["Rating__c"] if "sage" in h or "sed" in h][0]
        self.assertIn("Name_Needed", rows["Account"]["Rating__c"][usage])
        self.assertIn("Rating Card", rows["Account"]["Rating__c"][usage])
        self.assertIn("Account After", rows["Account"]["Industry"][usage])
        self.assertNotIn("Name_Needed", rows["Account"]["Industry"][usage])  # there it is only a text in quotes
        self.assertIn("Billing", rows["Invoice"]["Amount__c"][usage])

    def test_page_setup_and_classification(self):
        rows = self.rows(classification=True, pages=True)
        self.assertEqual(rows["Account"]["Rating__c"]["Data Sensitivity"], "Internal")
        self.assertEqual(rows["Account"]["Rating__c"]["Data Owner"], "নাহিদ হাসান")
        for name in ("Record Types", "Page Layouts", "Layout Fields", "Lightning Pages"):
            self.assertEqual(len(self.data[name]), 4, name)

    def test_csv(self):
        r = metadata.export_metadata(self.job(), self.path("m.zip"), OBJECTS, "files", True)
        self.assertGreaterEqual(len([n for n in names_in(r["files"][0]) if n.endswith(".csv")]), 3)


class Reports(OrgTest):
    def test_the_website_export_is_complete(self):
        all_reports = reports.list_reports(self.client)
        r = reports.export_reports(self.job(), self.path("r.zip"), all_reports)
        self.assertEqual(names_in(r["files"][0]), ["Both.xlsx", "Pipeline.csv", "Pipeline_2.csv", "_EXPORT_SUMMARY.txt"])
        text = read_in(r["files"][0], "Pipeline.csv")
        self.assertIn('"Deal, A"', text)
        self.assertNotIn("Copyright", text)

    def test_with_the_identity_check_the_reports_api_is_used(self):
        self.sf.identity_check = True
        r = reports.export_reports(self.job(), self.path("r.zip"), reports.list_reports(self.client))
        self.assertEqual(dict(r["numbers"])["Failed"], 0)
        self.assertNotIn("<html", read_in(r["files"][0], "Pipeline.csv").lower())

    def test_excel_in_folders(self):
        r = reports.export_reports(self.job(), self.path("r.zip"), reports.list_reports(self.client), "xlsx", folders=True)
        self.assertIn("Sales/Pipeline.xlsx", names_in(r["files"][0]))

    def test_one_broken_report_does_not_stop_the_others(self):
        found = reports.list_reports(self.client)
        self.sf.identity_check = True
        broken = next(r for r in found if r["name"] == "Pipeline")
        del self.sf.org.reports[broken["id"]]
        self.sf.org.reports = Missing(self.sf.org.reports)
        r = reports.export_reports(self.job(), self.path("r.zip"), found)
        self.assertEqual((r["tone"], dict(r["numbers"])["Failed"]), ("warn", 1))


class Missing(dict):
    def __missing__(self, key):
        from .pretend_salesforce import Refused
        raise Refused("The report is gone", 404, "NOT_FOUND")


class FilesAndAttachments(OrgTest):
    def test_all_versions(self):
        r = files.download_files(self.job(), self.path("files.csv"))
        self.assertEqual(r["tone"], "good")
        saved = os.listdir(self.path("Documents"))
        self.assertEqual(len(saved), 3)
        table = lines(self.path("files.csv"))
        column = table[0].index("PathOnClient")
        self.assertEqual(sorted(os.path.basename(row[column].replace("\\", "/")) for row in table[1:]), sorted(saved))

    def test_newest_version_of_the_files_of_an_object(self):
        files.download_files(self.job(), self.path("files.csv"), ["Account"], latest_only=True)
        self.assertEqual(len(os.listdir(self.path("Documents"))), 1)

    def test_a_missing_file_is_reported(self):
        self.sf.org.files.discard("068000000000001AAA")
        r = files.download_files(self.job(), self.path("files.csv"))
        self.assertEqual(r["tone"], "warn")
        self.assertEqual(len(os.listdir(self.path("Documents"))), 2)

    def test_filters(self):
        self.assertTrue(files.is_date("2026-12-31") and not files.is_date("31.12.2026") and not files.is_date("2026-02-30"))
        self.assertEqual(files.conditions({"title": "50%", "file_extension": ".pdf", "is_archived": "false"}), ["FileExtension LIKE '%pdf%'", "Title LIKE '%50\\%%'", "IsArchived = false"])

    def test_attachments(self):
        r = attachments.download_attachments(self.job(), self.path("a.csv"), ["Account", "Contact"])
        self.assertEqual(len(os.listdir(self.path("Attachments"))), 2)
        self.assertEqual(len(lines(r["files"][0])), 3)


class Queries(OrgTest):
    def test_columns_keep_the_written_order(self):
        r = soql.run_query(self.job(), "SELECT Name, Id, Owner.Name FROM Account ORDER BY Name")
        self.assertEqual((r["columns"], r["total"]), (["Name", "Id", "Owner.Name"], 5))
        soql.save_rows(self.path("q.csv"), r["columns"], r["rows"])
        self.assertEqual(lines(self.path("q.csv"))[1][:2], ["Account 1", "001000000000001AAA"])

    def test_count(self):
        self.assertEqual(soql.run_query(self.job(), "select count() from Account")["rows"], [{"COUNT()": 5}])

    def test_the_main_object(self):
        self.assertEqual(soql.main_object("SELECT Id, (SELECT Id FROM Contacts) FROM Account WHERE Name = ' from x'"), "Account")

    def test_format_does_not_touch_texts(self):
        self.assertEqual(soql.format_soql("select Id from Account where Name='x from y' and Id!=null"), "select Id\nFROM Account\nWHERE Name='x from y'\n  AND Id!=null")


class Org(OrgTest):
    def test_permissions(self):
        r = permissions.export_permissions(self.job(), self.path("p.xlsx"), ["Account", "Contact"])
        self.assertEqual(len(book(r["files"][0])["Object Permissions"][3:]), 3)
        used = book(permissions.export_permissions(self.job(), self.path("p2.xlsx"), ["Account", "Contact"], only_used=True)["files"][0])
        self.assertEqual(len(used["Object Permissions"][3:]), 1)  # only the profile has an active user

    def test_automation(self):
        items, problems = automation.list_automation(self.job())
        self.assertEqual(problems, [])
        self.assertIn(("Account", "AccountTrigger", "before insert"), [(i["object"], i["name"], i["when"]) for i in items])
        self.assertIn(("Invoice__c", "Old Alert"), [(i["object"], i["name"]) for i in items])  # custom objects are stored as an Id
        automation.save_automation(self.path("a.xlsx"), items, "Acme")
        self.assertTrue(os.path.exists(self.path("a.xlsx")))

    def test_health(self):
        found = {c["title"]: c["tone"] for c in health.check_health(self.job())}
        self.assertEqual(len(found), 5)
        self.assertEqual(found["Several triggers on one object"], "warn")
        self.assertEqual(health.check_broken_apex(self.job())["tone"], "bad")

    def test_one_missing_permission_does_not_stop_the_check(self):
        del self.sf.org.schema["tooling"]["ApexOrgWideCoverage"]
        found = {c["title"]: c["tone"] for c in health.check_health(self.job())}
        self.assertEqual((found["Test coverage"], found["Old automation"]), ("info", "warn"))

    def test_setup_changes(self):
        items, _ = audit.load_changes(self.job(), 36_500)
        self.assertGreaterEqual(len(items), 1)

    def test_package_xml(self):
        types = package_xml.load_types(self.client)
        items, _ = package_xml.load_items(self.job(), next(t for t in types if t["name"] == "ApexClass"))
        self.assertEqual([(i["name"], i["managed"]) for i in items], [("Billing", False), ("pkg__Hidden", True)])
        text = package_xml.package_xml({"Report": {"A&B/x"}, "ApexClass": {"*"}, "Flow": set()}, "68.0")
        self.assertIn("<members>A&amp;B/x</members>", text)
        self.assertNotIn("Flow", text)

    def test_compare(self):
        from sfmeta.core.client import Client
        other = self.sf.orgs[SANDBOX]
        other.objects["Account"]["fields"] = [f for f in other.objects["Account"]["fields"] if f["name"] != "Notes__c"]
        found = compare.compare_orgs(self.job(), OBJECTS, Client(self.log_in(SANDBOX)))
        self.assertEqual([(r[0], r[2]) if isinstance(r, list) else (r["object"], r["name"]) for r in found["rows"]], [("Account", "Notes__c")])
        self.assertEqual(sorted(found["same"]), ["Contact", "Invoice__c"])

    def test_joined_reports_say_what_to_do(self):
        with self.assertRaisesRegex(OrgError, "only be exported as Excel"):
            reports.report_table({"reportMetadata": {"reportFormat": "MULTI_BLOCK"}})
