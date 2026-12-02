"""The Markdown viewer window, offscreen, with the rich text preview.

The web engine is switched off here: it needs AA_ShareOpenGLContexts before
the QApplication, which the shared test application does not set, and its
pages are checked by screenshot instead (see the verification notes).
"""

import gc
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings, Qt, QUrl                # noqa: E402
from PyQt6.QtWidgets import QApplication, QMessageBox      # noqa: E402

from ksyssupervisor import mdwindow                        # noqa: E402

NOTE = """---
tags: [one]
---
# Title

- [ ] first task
- [x] second task

> [!tip] Tip
> body

See [[Other]] and [[Missing]] and [x](sub/third.md).
"""


class WindowCase(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        patch = mock.patch.object(mdwindow, "USE_ENGINE", False)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(mdwindow, "fit_on_screen",
                                  lambda w, a, b, fraction=0.9: (a, b))
        patch.start()
        self.addCleanup(patch.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.settings = QSettings(os.path.join(self.tmp.name, "s.ini"),
                                  QSettings.Format.IniFormat)
        self.root = os.path.join(self.tmp.name, "vault")
        os.makedirs(os.path.join(self.root, ".obsidian"))
        os.makedirs(os.path.join(self.root, "sub"))
        self.note = self.write("note.md", NOTE)
        self.write("sub/Other.md", "# Other\n\nOther text.")
        self.write("sub/third.md", "# Third")
        self.answers = []
        self.asked = []
        self.windows = []
        self.addCleanup(gc.collect)
        self.addCleanup(self.close_all)

    def write(self, name, text):
        path = os.path.join(self.root, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        return path

    def read(self, path):
        with open(path, encoding="utf-8") as handle:
            return handle.read()

    def window(self, path=None, mode="view"):
        window = mdwindow.MarkdownWindow(path, settings=self.settings, mode=mode)

        def ask(box):
            if isinstance(box, mdwindow.SandboxDialog):
                self.asked.append(box.windowTitle())
                answer = self.answers.pop(0)
                return answer(box) if callable(answer) else answer
            # Every message box must be plain text: its words often come
            # from a note or a file name.
            self.assertEqual(box.textFormat(), Qt.TextFormat.PlainText)
            self.asked.append(box.text())
            return self.answers.pop(0)
        window.ask = ask
        self.windows.append(window)
        return window

    def close_all(self):
        for window in self.windows:
            window.editor.document().setModified(False)
            window.close()
        self.windows.clear()

    def shown(self, window):
        return window.preview.toPlainText()


class OpenTest(WindowCase):

    def test_opens_and_renders(self):
        window = self.window(self.note)
        self.assertEqual(window.path, self.note)
        self.assertFalse(window.editor.document().isModified())
        text = self.shown(window)
        self.assertIn("Title", text)
        self.assertIn("first task", text)
        self.assertNotIn("[!tip]", text)
        self.assertIn("note.md", window.windowTitle())
        self.assertIsInstance(window.preview, mdwindow.RichPreview)

    def test_no_file_shows_the_welcome(self):
        window = self.window()
        self.assertIn("Markdown Viewer", self.shown(window))
        self.assertIsNone(window.path)

    def test_a_binary_file_is_refused(self):
        path = self.write("x.md", "a\0b")
        window = self.window()
        self.answers.append(QMessageBox.StandardButton.Ok)
        self.assertFalse(window.open_path(path))
        self.assertEqual(self.answers, [])
        self.assertIn("not a text file", self.asked[-1])

    def test_wikilinks_resolve_in_the_vault(self):
        window = self.window(self.note)
        html = window._doc.html
        self.assertIn(QUrl.fromLocalFile(os.path.join(self.root, "sub", "Other.md"))
                      .toString().replace(" ", "%20"), html)
        self.assertIn("kss-wikilink:Missing", html)

    def test_modes(self):
        window = self.window(self.note)
        window.show()
        self.assertFalse(window.editor.isVisible())
        self.assertTrue(window.preview.isVisible())
        window.set_mode("edit")
        # Editing is the text on the left and its preview on the right.
        self.assertTrue(window.editor.isVisible() and window.preview.isVisible())
        self.assertEqual(window.splitter.indexOf(window.editor), 0)
        self.assertEqual(window.splitter.indexOf(window.preview), 1)
        window.toggle_mode()
        self.assertEqual(window.mode, "view")
        window.toggle_mode()
        self.assertEqual(window.mode, "edit")
        self.assertEqual(self.settings.value("markdown/mode"), "edit")

    def test_the_old_split_mode_is_editing(self):
        self.settings.setValue("markdown/mode", "split")
        window = self.window(self.note, mode=None)
        self.assertEqual(window.mode, "edit")

    def test_the_preview_keeps_up_with_typing(self):
        window = self.window(self.note, mode="edit")
        window.render()
        self.assertLessEqual(window._render_timer.interval(), 100)

    def test_typing_updates_the_preview_after_a_pause(self):
        window = self.window(self.note, mode="split")
        window.editor.appendPlainText("\nfreshly typed words")
        self.assertTrue(window._render_timer.isActive())
        self.assertNotIn("freshly typed", self.shown(window))
        window._render_timer.timeout.emit()
        self.assertIn("freshly typed", self.shown(window))
        self.assertTrue(window.isWindowModified())


class LinkTest(WindowCase):

    def test_markdown_link_opens_here_with_history(self):
        window = self.window(self.note)
        third = os.path.join(self.root, "sub", "third.md")
        window._link(QUrl.fromLocalFile(third).toString())
        self.assertEqual(window.path, third)
        self.assertTrue(window.back_action.isEnabled())
        window.back()
        self.assertEqual(window.path, self.note)
        window.forward()
        self.assertEqual(window.path, third)

    def test_web_links_go_to_the_desktop(self):
        window = self.window(self.note)
        with mock.patch.object(mdwindow.QDesktopServices, "openUrl") as opened:
            window._link("https://example.com/")
        opened.assert_called_once()

    def test_missing_note_can_be_created(self):
        window = self.window(self.note)
        self.answers.append(QMessageBox.StandardButton.Yes)
        window._link("kss-wikilink:New%20one")
        created = os.path.join(self.root, "New one.md")
        self.assertTrue(os.path.isfile(created))
        self.assertEqual(window.path, created)

    def test_tag_opens_find(self):
        window = self.window(self.note)
        window._link("kss-tag:one")
        self.assertFalse(window.find_bar.isHidden())
        self.assertEqual(window.find_bar.field.text(), "#one")


class LinkSafetyTest(WindowCase):
    """Where a link in a note may lead, and where it may not."""

    def setUp(self):
        super().setUp()
        self.opened = []
        patch = mock.patch.object(mdwindow.QDesktopServices, "openUrl",
                                  lambda url: self.opened.append(url.toString()))
        patch.start()
        self.addCleanup(patch.stop)

    def link(self, window, path):
        window._link(QUrl.fromLocalFile(path).toString())

    def test_a_script_is_never_started(self):
        script = self.write("tool.sh", "#!/bin/sh\necho hi\n")
        window = self.window(self.note)
        self.answers.append(QMessageBox.StandardButton.Ok)
        self.link(window, script)
        self.assertEqual(self.opened, [])
        self.assertIn("program or a script", self.asked[-1])

    def test_programs_are_known_by_name_bit_and_content(self):
        desktop = self.write("x.desktop", "[Desktop Entry]\nExec=true\n")
        shebang = self.write("innocent.txt", "#!/usr/bin/env python3\n")
        executable = self.write("report.pdf", "%PDF")
        os.chmod(executable, 0o755)
        plain = self.write("data.csv", "a,b\n")
        for path in (desktop, shebang, executable, "/usr/bin/env"):
            self.assertTrue(mdwindow.is_program(path), path)
        self.assertFalse(mdwindow.is_program(plain))

    def test_a_document_in_the_vault_opens(self):
        document = self.write("sub/data.csv", "a,b\n")
        window = self.window(self.note)
        self.link(window, document)
        self.assertEqual(len(self.opened), 1)
        self.assertEqual(self.asked, [])

    def test_a_document_outside_the_vault_is_asked_about(self):
        outside = os.path.join(self.tmp.name, "outside.csv")
        with open(outside, "w") as handle:
            handle.write("a,b\n")
        window = self.window(self.note)
        self.answers.append(QMessageBox.StandardButton.No)
        self.link(window, outside)
        self.assertEqual(self.opened, [])
        self.answers.append(QMessageBox.StandardButton.Yes)
        self.link(window, outside)
        self.assertEqual(len(self.opened), 1)

    def test_other_schemes_go_nowhere(self):
        window = self.window(self.note)
        for href in ("smb://host/share", "ssh://host", "javascript:alert(1)",
                     "vscode://x", "file://otherhost/etc/passwd", "ftp://h/f"):
            window._link(href)
        self.assertEqual(self.opened, [])
        self.assertEqual(self.asked, [])

    def test_a_new_note_cannot_be_put_elsewhere(self):
        window = self.window(self.note)
        for name in ("..%2F..%2Fpwned", "%2Ftmp%2Fpwned", ".hidden", "a%00b",
                     "sub%2Fnote", "x" * 300, "a%0Ab"):
            window._link("kss-wikilink:" + name)
        self.assertEqual(self.asked, [])
        self.assertEqual(sorted(os.listdir(self.root)),
                         [".obsidian", "note.md", "sub"])

    def test_a_note_cannot_forge_the_viewers_own_links(self):
        self.write("forge.md", "- [ ] task\n\n[a](kss-task:0) "
                   '<a href="kss-task:0">b</a> [c](kss-wikilink:x)')
        window = self.window(os.path.join(self.root, "forge.md"))
        html = window._doc.html
        self.assertEqual(html.count("kss-task:0"), 1)       # the real box
        self.assertNotIn("kss-wikilink", html)

    def test_links_do_not_leave_the_vault(self):
        secret = os.path.join(self.tmp.name, "secret.md")
        with open(secret, "w") as handle:
            handle.write("TOP SECRET")
        self.write("leak.md", "![[../secret]] [[../secret]]")
        window = self.window(os.path.join(self.root, "leak.md"))
        self.assertNotIn("TOP SECRET", self.shown(window))
        self.assertNotIn("secret.md", window._doc.html)

    def test_a_link_out_of_the_vault_through_a_symlink_is_refused(self):
        secret = os.path.join(self.tmp.name, "secret.md")
        with open(secret, "w") as handle:
            handle.write("TOP SECRET")
        os.symlink(secret, os.path.join(self.root, "inside.md"))
        self.write("leak.md", "![[inside]]")
        window = self.window(os.path.join(self.root, "leak.md"))
        self.assertNotIn("TOP SECRET", self.shown(window))

    def test_a_pipe_is_not_read_as_a_note_or_a_picture(self):
        pipe = os.path.join(self.root, "pipe.md")
        os.mkfifo(pipe)
        window = self.window(self.note)
        self.answers.append(QMessageBox.StandardButton.Ok)
        self.assertFalse(window.open_path(pipe))
        self.write("pic.md", "![x](pipe.md)")
        self.assertTrue(window.open_path(os.path.join(self.root, "pic.md")))

    def test_a_file_name_is_shown_as_text(self):
        path = self.write("<b>bold<img src=x>.md", "x")
        window = self.window(path)
        self.assertEqual(window.path_label.textFormat(), Qt.TextFormat.PlainText)

    def test_saving_does_not_write_through_a_planted_link(self):
        victim = os.path.join(self.tmp.name, "victim.txt")
        with open(victim, "w") as handle:
            handle.write("untouched")
        os.symlink(victim, os.path.join(self.root, ".note.md.kss-save"))
        window = self.window(self.note, mode="edit")
        window.editor.appendPlainText("more")
        self.assertTrue(window.save())
        with open(victim) as handle:
            self.assertEqual(handle.read(), "untouched")


class TaskTest(WindowCase):

    def test_ticking_in_view_mode_saves(self):
        window = self.window(self.note)
        line = NOTE.split("\n").index("- [ ] first task")
        window._link("kss-task:%d" % line)
        self.assertIn("- [x] first task", self.read(self.note))
        self.assertFalse(window.editor.document().isModified())

    def test_unticking(self):
        window = self.window(self.note)
        line = NOTE.split("\n").index("- [x] second task")
        window.toggle_task(line)
        self.assertIn("- [ ] second task", self.read(self.note))

    def test_ticking_while_editing_only_edits(self):
        window = self.window(self.note, mode="split")
        line = NOTE.split("\n").index("- [ ] first task")
        window.toggle_task(line)
        self.assertIn("- [x] first task", window.editor.toPlainText())
        self.assertIn("- [ ] first task", self.read(self.note))
        self.assertTrue(window.editor.document().isModified())

    def test_a_line_without_a_task_is_left_alone(self):
        window = self.window(self.note)
        window.toggle_task(3)
        self.assertEqual(window.editor.toPlainText(), NOTE)


class SaveTest(WindowCase):

    def test_save_writes_and_keeps_the_mode(self):
        os.chmod(self.note, 0o640)
        window = self.window(self.note, mode="edit")
        window.editor.appendPlainText("added")
        self.assertTrue(window.save())
        self.assertTrue(self.read(self.note).endswith("added"))
        self.assertEqual(os.stat(self.note).st_mode & 0o777, 0o640)
        self.assertEqual([n for n in os.listdir(self.root) if "kss-save" in n], [])

    def test_unsaved_edits_are_asked_about(self):
        window = self.window(self.note, mode="edit")
        window.editor.appendPlainText("pending")
        self.answers.append(QMessageBox.StandardButton.Cancel)
        self.assertFalse(window.open_path(os.path.join(self.root, "sub", "third.md")))
        self.assertEqual(window.path, self.note)
        self.answers.append(QMessageBox.StandardButton.Discard)
        self.assertTrue(window.open_path(os.path.join(self.root, "sub", "third.md")))
        self.assertNotIn("pending", self.read(self.note))

    def test_close_can_save(self):
        window = self.window(self.note, mode="edit")
        window.editor.appendPlainText("on close")
        self.answers.append(QMessageBox.StandardButton.Save)
        self.assertTrue(window.close())
        self.assertTrue(self.read(self.note).endswith("on close"))
        self.windows.remove(window)

    def test_outside_change_is_followed(self):
        window = self.window(self.note)
        self.write("note.md", NOTE + "\nfrom elsewhere\n")
        window._check_disk()
        self.assertIn("from elsewhere", window.editor.toPlainText())
        self.assertFalse(window.editor.document().isModified())

    def test_outside_change_with_local_edits_asks(self):
        window = self.window(self.note, mode="edit")
        window.editor.appendPlainText("mine")
        self.write("note.md", "theirs")
        self.answers.append(QMessageBox.StandardButton.Ignore)
        window._check_disk()
        window._check_disk()                # the same change is asked about once
        self.assertEqual(len(self.asked), 1)
        self.assertIn("mine", window.editor.toPlainText())

    def test_our_own_save_is_not_an_outside_change(self):
        window = self.window(self.note, mode="edit")
        window.editor.appendPlainText("x")
        window.save()
        window._check_disk()
        self.assertEqual(self.asked, [])


class EditorTest(WindowCase):

    def type_enter(self, window, text):
        window.editor.setPlainText(text)
        cursor = window.editor.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        window.editor.setTextCursor(cursor)
        return window.editor.continue_list()

    def test_enter_continues_a_list(self):
        window = self.window(mode="edit")
        self.assertTrue(self.type_enter(window, "- [x] done"))
        self.assertEqual(window.editor.toPlainText(), "- [x] done\n- [ ] ")
        self.assertTrue(self.type_enter(window, "  9. nine"))
        self.assertEqual(window.editor.toPlainText(), "  9. nine\n  10. ")

    def test_enter_on_an_empty_item_ends_the_list(self):
        window = self.window(mode="edit")
        self.assertTrue(self.type_enter(window, "- a\n- "))
        self.assertEqual(window.editor.toPlainText(), "- a\n")

    def test_enter_elsewhere_is_ordinary(self):
        window = self.window(mode="edit")
        self.assertFalse(self.type_enter(window, "plain"))

    def test_bold(self):
        window = self.window(mode="edit")
        window.editor.setPlainText("word")
        window.editor.selectAll()
        window.editor.wrap_selection("**")
        self.assertEqual(window.editor.toPlainText(), "**word**")

    def test_a_fresh_window_has_nothing_unsaved(self):
        self.assertFalse(self.window().editor.document().isModified())


class EngineNoteTest(WindowCase):

    def test_missing_engine_is_explained_once(self):
        window = self.window(self.note)
        self.assertIsNotNone(window.info_bar)
        window.info_bar._dismiss()
        self.assertIsNone(self.window(self.note).info_bar)

    def test_no_sandbox_means_no_engine_rather_than_a_crash(self):
        switch = os.path.join(self.tmp.name, "restrict")
        with open(switch, "w") as handle:
            handle.write("1\n")
        with mock.patch.object(mdwindow, "SANDBOX_SWITCHES", ((switch, "1"),)), \
                mock.patch.dict(os.environ):
            os.environ.pop("QTWEBENGINE_DISABLE_SANDBOX", None)
            self.assertTrue(mdwindow.sandbox_unavailable())
            with mock.patch.object(mdwindow, "USE_ENGINE", None), \
                    mock.patch.object(mdwindow, "_ENGINE", None):
                self.assertIsNone(mdwindow.engine_modules())
                self.assertIn("sandbox", mdwindow.engine_status())
            os.environ["QTWEBENGINE_DISABLE_SANDBOX"] = "1"
            self.assertFalse(mdwindow.sandbox_unavailable())
        with open(switch, "w") as handle:
            handle.write("0\n")
        with mock.patch.object(mdwindow, "SANDBOX_SWITCHES", ((switch, "1"),)):
            self.assertFalse(mdwindow.sandbox_unavailable())

    def restricted(self):
        """This system, as one that forbids the sandbox."""
        switch = os.path.join(self.tmp.name, "restrict")
        with open(switch, "w") as handle:
            handle.write("1\n")
        for patch in (mock.patch.object(mdwindow, "SANDBOX_SWITCHES", ((switch, "1"),)),
                      mock.patch.dict(os.environ),
                      mock.patch.object(mdwindow, "WITHOUT_SANDBOX", False)):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("QTWEBENGINE_DISABLE_SANDBOX", None)

    def test_without_the_sandbox_only_when_the_user_said_so(self):
        self.restricted()
        self.assertFalse(mdwindow.prepare_sandbox(False))
        self.assertNotIn("QTWEBENGINE_DISABLE_SANDBOX", os.environ)
        self.assertTrue(mdwindow.prepare_sandbox(True))
        self.assertEqual(os.environ["QTWEBENGINE_DISABLE_SANDBOX"], "1")
        self.assertTrue(mdwindow.WITHOUT_SANDBOX)

    def test_where_the_sandbox_works_nothing_is_changed(self):
        switch = os.path.join(self.tmp.name, "restrict")
        with open(switch, "w") as handle:
            handle.write("0\n")
        with mock.patch.object(mdwindow, "SANDBOX_SWITCHES", ((switch, "1"),)), \
                mock.patch.dict(os.environ):
            os.environ.pop("QTWEBENGINE_DISABLE_SANDBOX", None)
            self.assertTrue(mdwindow.prepare_sandbox(True))
            self.assertNotIn("QTWEBENGINE_DISABLE_SANDBOX", os.environ)

    def test_the_risk_has_to_be_ticked_before_it_can_be_accepted(self):
        dialog = mdwindow.SandboxDialog()
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.accept_button.isEnabled())
        self.assertFalse(dialog.understood.isChecked())
        dialog._accept()
        self.assertNotEqual(dialog.result(), mdwindow.QDialog.DialogCode.Accepted)
        dialog.understood.setChecked(True)
        self.assertTrue(dialog.accept_button.isEnabled())
        self.assertIn("could do anything you can", dialog.text.text())

    def test_saying_no_changes_nothing(self):
        self.restricted()
        window = self.window(self.note)
        self.answers.append(mdwindow.QDialog.DialogCode.Rejected)
        self.assertFalse(window.ask_without_sandbox())
        self.assertFalse(self.settings.value("markdown/engine_without_sandbox",
                                             False, type=bool))
        self.assertNotIn("QTWEBENGINE_DISABLE_SANDBOX", os.environ)

    def test_saying_yes_is_remembered_and_can_be_taken_back(self):
        self.restricted()
        window = self.window(self.note)
        self.assertTrue(window.sandbox_action.isVisible())

        def tick_and_accept(dialog):
            dialog.understood.setChecked(True)
            return mdwindow.QDialog.DialogCode.Accepted
        self.answers.append(tick_and_accept)
        with mock.patch.object(window, "_swap_preview") as swap:
            self.assertTrue(window.ask_without_sandbox())
        swap.assert_called_once()
        self.assertTrue(self.settings.value("markdown/engine_without_sandbox",
                                            False, type=bool))
        self.assertTrue(window.sandbox_action.isChecked())
        window._sandbox_toggled(False)
        self.assertFalse(self.settings.value("markdown/engine_without_sandbox",
                                             False, type=bool))

    def test_the_menu_item_is_only_where_the_sandbox_is_forbidden(self):
        switch = os.path.join(self.tmp.name, "restrict")
        with open(switch, "w") as handle:
            handle.write("0\n")
        with mock.patch.object(mdwindow, "SANDBOX_SWITCHES", ((switch, "1"),)):
            self.assertFalse(self.window(self.note).sandbox_action.isVisible())

    def test_status_names_the_rich_preview(self):
        self.assertIn("rich text", mdwindow.engine_status())


if __name__ == "__main__":
    unittest.main()
