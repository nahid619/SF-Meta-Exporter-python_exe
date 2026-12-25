"""Names, safe saving, Excel and CSV."""

import os
import shutil
import tempfile
import unittest
from unittest import mock

from sfmeta.files import excel, names
from sfmeta.files.csvs import write_csv

from .helpers import book, lines


class Files(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="sfmeta-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def path(self, name):
        return os.path.join(self.folder, name)

    def test_names_work_on_windows(self):
        self.assertEqual(names.safe_name('a/b:c*"d"', ".pdf"), "a_b_c__d_.pdf")
        self.assertEqual(names.safe_name("CON"), "_CON")
        self.assertEqual(names.safe_name("nul", ".txt"), "_nul.txt")
        self.assertEqual(names.safe_name("  end. . "), "end")
        self.assertEqual(names.safe_name("", ".pdf"), "untitled.pdf")

    def test_a_long_bangla_name_keeps_its_ending(self):
        name = names.safe_name("চালান" * 100, "_068000000000001AAA_v2.pdf")
        self.assertTrue(name.endswith("_068000000000001AAA_v2.pdf"))
        self.assertLessEqual(len(name.encode()), 180)

    def test_no_name_is_used_twice(self):
        used = set()
        self.assertEqual([names.unique(used, n) for n in ("A.csv", "a.csv", "A.csv")], ["A.csv", "a_2.csv", "A_3.csv"])

    def test_a_failed_save_leaves_the_old_file_alone(self):
        path = self.path("x.csv")
        write_csv(path, ["A"], [["old"]])
        with self.assertRaises(ValueError), names.saving(path) as out:
            with open(out.temp, "w") as f:
                f.write("half")
            raise ValueError
        self.assertEqual(lines(path), [["A"], ["old"]])
        self.assertEqual(os.listdir(self.folder), ["x.csv"])

    def test_a_file_open_in_excel_gets_another_name(self):
        path, real = self.path("x.csv"), os.replace
        write_csv(path, ["A"], [["old"]])

        def locked(source, target):
            if target == path:
                raise PermissionError
            real(source, target)
        with mock.patch.object(names.os, "replace", locked):
            saved = write_csv(path, ["A"], [["new"]])
        self.assertEqual(os.path.basename(saved), "x (2).csv")
        self.assertEqual(lines(saved)[1], ["new"])

    def test_csv(self):
        path = write_csv(self.path("x.csv"), ["নাম", "B"], [['রহিম, "ঢাকা"', True], [None, {"a": 1}], ["line 1\nline 2", 0]])
        self.assertEqual(lines(path), [["নাম", "B"], ['রহিম, "ঢাকা"', "true"], ["", '{"a": 1}'], ["line 1\nline 2", "0"]])
        with open(path, "rb") as f:
            self.assertEqual(f.read(3), b"\xef\xbb\xbf")  # Excel needs this for Bangla

    def test_excel(self):
        long = "x" * 40_000
        path = excel.write_excel(self.path("x.xlsx"), [
            excel.sheet("A very long object name that is too long", "Title", "Info", ["Name", "Formula"], [["নাহিদ", "=1+1"], ["bad \x0b letter", long]], ["Sum", 2]),
            excel.sheet("A very long object name that is too long", "Title", "Info", ["Name"], [])])
        data = book(path)
        self.assertEqual([len(n) <= 31 for n in data], [True, True])
        first = list(data.values())[0]
        self.assertEqual(first[0][0], "Title")
        self.assertEqual(first[2:4], [["Name", "Formula"], ["নাহিদ", "=1+1"]])
        self.assertEqual(first[4][0], "bad  letter")
        self.assertEqual(len(first[4][1]), 32_767)
        self.assertEqual(first[5], ["Sum", 2])

    def test_a_formula_from_salesforce_stays_a_text(self):
        import openpyxl
        path = excel.write_excel(self.path("x.xlsx"), [excel.sheet("S", "T", "I", ["A"], [["=HYPERLINK(\"http://evil\")"]])])
        self.assertEqual(openpyxl.load_workbook(path)["S"]["A4"].data_type, "s")
