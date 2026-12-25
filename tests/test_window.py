"""The window: log in, open every page, export once. It is skipped on a computer without a screen."""

import os
import time
import tkinter
import unittest
from unittest import mock

from .helpers import OrgTest, book


class Window(OrgTest):
    def setUp(self):
        super().setUp()
        from sfmeta.ui.app import App
        patch = mock.patch.dict(os.environ, {"SFMETA_SETTINGS": self.path("settings")})
        patch.start()
        self.addCleanup(patch.stop)
        self.problems = []
        try:
            self.app = App()
        except tkinter.TclError as err:
            self.skipTest(f"no screen: {err}")
        self.app.report_callback_exception = lambda kind, error, trace: self.problems.append(repr(error))
        self.addCleanup(self.app.destroy)
        self.app.logged_in(self.login)
        self.wait(lambda: self.app.objects is not None)

    def wait(self, until, most=20):
        end = time.time() + most
        while not until():
            self.assertLess(time.time(), end, "waited too long")
            self.app.update()
            time.sleep(0.01)
        self.app.update()

    def test_the_window(self):
        """One test, because a program can have only one main window."""
        self.every_page_opens_in_both_themes()
        self.an_export_works()

    def every_page_opens_in_both_themes(self):
        from sfmeta.ui.pages import PAGES
        import customtkinter
        for theme in ("dark", "light"):
            customtkinter.set_appearance_mode(theme)
            for page in PAGES:
                self.app.show(page)
                self.app.update()
        self.assertEqual(self.problems, [])

    def an_export_works(self):
        self.app.show("picklist")
        self.app.chosen.update(["Account", "Invoice__c"])
        self.app.choice_changed(None)
        page, path = self.app.page, self.path("p.xlsx")
        with mock.patch("tkinter.filedialog.asksaveasfilename", return_value=path):
            page.go.invoke()
            self.wait(lambda: page.work.result and not page.work.running)
        self.assertEqual(page.work.result["tone"], "good")
        self.assertIn("Picklist Data", book(path))
        self.assertEqual(self.problems, [])


if __name__ == "__main__":
    unittest.main()
