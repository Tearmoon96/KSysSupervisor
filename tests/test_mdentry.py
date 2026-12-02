"""The Markdown viewer's "Open With" entry and the default for .md files."""

import os
import tempfile
import unittest
from unittest import mock

from ksyssupervisor import installation, mdentry


class EntryTest(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {"HOME": self.tmp.name,
                    "XDG_DATA_HOME": os.path.join(self.tmp.name, "data")}
        patch = mock.patch.object(mdentry, "_update_database", lambda folder: None)
        patch.start()
        self.addCleanup(patch.stop)

    def test_template_names_the_command_and_the_types(self):
        text = mdentry.render(["/opt/my app/run"])
        self.assertIn('Exec="/opt/my app/run" --markdown %F', text)
        self.assertIn("MimeType=text/markdown;text/x-markdown;", text)
        self.assertNotIn("@EXEC@", text)

    def test_install_and_remove(self):
        path = mdentry.install(["/x/KSys.AppImage"], env=self.env)
        self.assertEqual(path, os.path.join(self.tmp.name, "data", "applications",
                                            mdentry.ENTRY_NAME))
        self.assertEqual(mdentry.installed(self.env), "user")
        mdentry.remove(self.env)
        self.assertFalse(os.path.exists(path))
        mdentry.remove(self.env)            # a second time is no error

    def test_refresh_only_for_an_appimage_with_an_entry(self):
        with mock.patch.object(installation, "kind", lambda env=None: installation.USER):
            mdentry.install(["/old"], env=self.env)
            self.assertFalse(mdentry.refresh(self.env))
        with mock.patch.object(installation, "kind",
                               lambda env=None: installation.APPIMAGE), \
                mock.patch.object(mdentry.diskentry, "command",
                                  lambda env=None, app_dir=None: ["/new.AppImage"]):
            self.assertTrue(mdentry.refresh(self.env))
            with open(mdentry.user_entry(self.env)) as handle:
                self.assertIn("Exec=/new.AppImage --markdown", handle.read())
            self.assertFalse(mdentry.refresh(self.env))
            mdentry.remove(self.env)
            self.assertFalse(mdentry.refresh(self.env))
            self.assertIsNone(mdentry.installed(self.env)
                              if not os.path.isfile(mdentry.SYSTEM_ENTRY) else None)

    def test_default(self):
        calls = []

        def runner(command):
            calls.append(command)
            if command[:3] == ["xdg-mime", "query", "default"]:
                return 0, mdentry.ENTRY_NAME + "\n"
            return 0, ""
        self.assertTrue(mdentry.is_default(runner))
        self.assertEqual(mdentry.make_default(runner), (True, ""))
        self.assertIn(["xdg-mime", "default", mdentry.ENTRY_NAME, "text/markdown"],
                      calls)
        self.assertEqual(mdentry.make_default(lambda c: (127, "no xdg-mime")),
                         (False, "no xdg-mime"))
        self.assertIsNone(mdentry.is_default(lambda c: (127, "")))


if __name__ == "__main__":
    unittest.main()
