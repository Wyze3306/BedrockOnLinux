"""The window's buttons that open a folder or a link, on a computer where
nothing can: no xdg-open on PATH and Qt refusing, as under a bare window
manager. The click raises nothing, and the player reads what it was, under
the title bar, with a button that copies it. Nothing is opened on the
desktop running the suite."""
# SPDX-License-Identifier: MIT

import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtGui import QDesktopServices  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from bol import catalog, gui, gui_content, gui_mods  # noqa: E402
from tests.guiharness import headless_window, qt_app  # noqa: E402

pytestmark = pytest.mark.gui

GITHUB = "https://github.com/Wyze3306/BedrockOnLinux"


@contextmanager
def nothing_opens():
    """No xdg-open anywhere on PATH, and Qt with nothing to hand it to."""
    with tempfile.TemporaryDirectory() as empty, \
            mock.patch.dict(os.environ, {"PATH": empty}), \
            mock.patch.object(QDesktopServices, "openUrl",
                              return_value=False):
        yield


def _button(parent, text):
    return next(b for b in parent.findChildren(QPushButton)
                if b.text() == text)


class WindowCase(unittest.TestCase):
    def setUp(self):
        qt_app()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name) / "My Games" / "logs"
        self.folder.mkdir(parents=True)
        self.window_cm = headless_window()
        self.window = self.window_cm.__enter__()
        self.addCleanup(self.window_cm.__exit__, None, None, None)

    def strip(self):
        """The text of the "nothing could open it" strip, or None."""
        bar = getattr(self.window, "_unopened_bar", None)
        if not gui._alive(bar) or bar.parentWidget() is None:
            return None
        return bar.findChild(QLabel).text()

    def assertSaid(self, target):
        text = self.strip()
        self.assertIsNotNone(text, "nothing told the player")
        self.assertIn(str(target), text)
        return text


class WindowButtonTests(WindowCase):
    def test_storage_folder(self):
        _ = self.window.settings_page
        self.window.loc_label.setText(str(self.folder))
        with nothing_opens():
            self.window._open_install_folder()
        self.assertIn("Nothing on this computer opens folders",
                      self.assertSaid(self.folder))

    def test_tools_minecraft_and_logs_folders(self):
        page = self.window.settings_page
        for text, patch in (
                ("Open logs folder",
                 mock.patch.object(gui, "LOGS", self.folder)),
                ("Open Minecraft folder",
                 mock.patch.object(gui, "game_content_dir",
                                   return_value=self.folder))):
            self.window._unopened_bar = None
            with nothing_opens(), patch:
                _button(page, text).click()
            self.assertSaid(self.folder)

    def open_build_folder(self, path):
        """Folder on the build's row of the Installations page."""
        page = self.window.installations_page
        page.set_builds([{"name": "Minecraft", "version": "1.26.60.5",
                          "path": path, "size": 0, "managed": True}], "")
        _button(page, gui.tr("Folder")).click()

    def test_build_and_backup_folders(self):
        with nothing_opens():
            self.open_build_folder(self.folder)
        self.assertSaid(self.folder)
        backup = self.folder.parent / "backup-2026-12-13"
        backup.mkdir()
        with nothing_opens():
            self.window._open_folder(backup)
        self.assertSaid(backup)

    def test_github_link(self):
        with nothing_opens():
            self.window._open_github()
        self.assertIn("copy this link into a browser", self.assertSaid(GITHUB))

    def test_incident_notice_link(self):
        notice = {"id": "status", "title": "Xbox sign-in is down",
                  "url": "https://example.org/status"}
        with mock.patch.object(gui.feed, "notices", return_value=[notice]):
            self.window._show_notices()
        title = next(label for label in self.window.findChildren(QLabel)
                     if label.text() == notice["title"])
        with nothing_opens():
            _button(title.parentWidget(), "Open").click()
        self.assertSaid(notice["url"])

    def test_a_folder_that_is_gone_is_named(self):
        gone = self.folder / "removed build"
        with nothing_opens():
            self.open_build_folder(gone)
        self.assertEqual(self.strip(), f"This folder does not exist: {gone}")

    def test_the_strip_copies_and_closes_and_a_new_one_replaces_it(self):
        with nothing_opens():
            self.window._open_folder(self.folder)
            self.window._open_github()
        strips = [label for label in self.window.findChildren(QLabel)
                  if label.text().startswith("Nothing on this computer")
                  and label.isVisibleTo(self.window)]
        self.assertEqual(len(strips), 1)
        self.assertSaid(GITHUB)
        bar = self.window._unopened_bar
        # The sentence can be selected, and Copy takes the link alone.
        self.assertTrue(bar.findChild(QLabel).textInteractionFlags())
        QApplication.clipboard().setText("")
        _button(bar, "Copy").click()
        self.assertEqual(QApplication.clipboard().text(), GITHUB)
        self.assertEqual(_button(bar, "Copied").text(), "Copied")
        _button(bar, "Close").click()
        self.assertIsNone(self.strip())

    def test_a_target_that_opens_says_nothing(self):
        with mock.patch.object(QDesktopServices, "openUrl",
                               return_value=True) as qt:
            self.assertTrue(self.window.open_target(self.folder))
        self.assertEqual(qt.call_args.args[0].toLocalFile(), str(self.folder))
        self.assertIsNone(self.strip())


class SignInDialogTests(WindowCase):
    def test_the_dialog_gives_the_link_itself(self):
        # The dialog covers the window, and with it the strip.
        self.window._code_dialog("https://www.microsoft.com/link", "AB12CD34")
        dialog = self.window._auth_dialog
        self.addCleanup(dialog.close)
        said = self.window._signin_unopened
        self.assertTrue(said.isHidden())
        with nothing_opens():
            _button(dialog, "Open Microsoft sign-in ↗").click()
        self.assertFalse(said.isHidden())
        self.assertIn("https://login.live.com/oauth20_remoteconnect.srf"
                      "?otc=AB12CD34", said.text())
        self.assertTrue(said.textInteractionFlags())


class PageTests(WindowCase):
    """The Add-ons & Maps and Mods pages ask the window, so their folders
    and links end up on the same strip."""

    def test_content_page_folders_and_links(self):
        empty = {"items": [], "page": 1, "pages": 1, "total": 0}
        with mock.patch.object(catalog, "search", return_value=empty), \
                mock.patch.object(catalog, "library", return_value=[]):
            self.window.open_content()
            QCoreApplication.processEvents()
        page = self.window.content_page
        with nothing_opens():
            page.open_path(self.folder)
        self.assertSaid(self.folder)
        with nothing_opens():
            page.open_url("https://www.curseforge.com/minecraft-bedrock/x")
        self.assertSaid("https://www.curseforge.com/minecraft-bedrock/x")

    def test_mods_page_folders_and_links(self):
        page = SimpleNamespace(win=self.window)
        page.open_path = lambda path: gui_mods.ModsPage.open_path(page, path)
        with nothing_opens():
            page.open_path(self.folder)
        self.assertSaid(self.folder)
        with nothing_opens():
            gui_mods.ModsPage.open_url(page, "https://example.org/mod")
        self.assertSaid("https://example.org/mod")

    def test_content_page_game_folder_and_trash(self):
        page = SimpleNamespace(win=self.window)
        page.open_path = lambda path: gui_content.ContentPage.open_path(
            page, path)
        with nothing_opens(), \
                mock.patch.object(catalog, "TRASH", self.folder / "trash"):
            gui_content.ContentPage._open_trash(page)
        self.assertSaid(self.folder / "trash")


if __name__ == "__main__":
    unittest.main()
