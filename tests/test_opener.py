"""bol.opener: a folder or a link goes to Qt first, then to xdg-open, and
when nothing takes it the player is told. Nothing raises. Every opener here
is a fake: nothing is opened on the desktop running the suite."""
# SPDX-License-Identifier: MIT

import ast
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

pytest.importorskip("PySide6")

from PySide6.QtGui import QDesktopServices  # noqa: E402

from bol import i18n, opener  # noqa: E402
from tests.guiharness import qt_app  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
LINK = "https://github.com/Wyze3306/BedrockOnLinux"
XDG_OPEN = "/usr/bin/xdg-open"


class OpenTargetTests(unittest.TestCase):
    def setUp(self):
        qt_app()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name) / "logs"
        self.folder.mkdir()
        self.said = []

    def tearDown(self):
        i18n.set_language("en")

    def open(self, target, qt=False, xdg_open=XDG_OPEN, popen=None,
             say=True):
        """Open ``target`` with Qt answering ``qt`` and ``xdg_open`` where
        shutil.which finds it; returns (result, Qt's mock, Popen's mock)."""
        qt_mock = mock.Mock(side_effect=qt) if isinstance(qt, BaseException) \
            else mock.Mock(return_value=qt)
        popen = popen or mock.Mock()
        with mock.patch.object(QDesktopServices, "openUrl", qt_mock), \
                mock.patch.object(opener.shutil, "which",
                                  lambda name: xdg_open
                                  if name == "xdg-open" else None), \
                mock.patch.object(opener.subprocess, "Popen", popen), \
                mock.patch.object(opener, "warn") as warned:
            result = opener.open_target(
                target, say=self.said.append if say else None)
        self.warned = [call.args[0] for call in warned.call_args_list]
        return result, qt_mock, popen

    def test_qt_takes_a_link_and_xdg_open_is_left_alone(self):
        result, qt, popen = self.open(LINK, qt=True)
        self.assertTrue(result)
        self.assertEqual(qt.call_args.args[0].toString(), LINK)
        popen.assert_not_called()
        self.assertEqual(self.said, [])

    def test_qt_gets_a_folder_as_a_local_file(self):
        result, qt, _popen = self.open(self.folder, qt=True)
        self.assertTrue(result)
        url = qt.call_args.args[0]
        self.assertTrue(url.isLocalFile())
        self.assertEqual(url.toLocalFile(), str(self.folder))

    def test_xdg_open_when_qt_has_nothing(self):
        # The offscreen and minimal platforms have no desktop services.
        result, _qt, popen = self.open(str(self.folder))
        self.assertTrue(result)
        self.assertEqual(popen.call_args.args[0], [XDG_OPEN, str(self.folder)])
        options = popen.call_args.kwargs
        self.assertTrue(options["start_new_session"])
        self.assertEqual(options["stdin"], subprocess.DEVNULL)
        self.assertEqual(self.said, [])

    def test_qt_failing_outright_still_leaves_xdg_open(self):
        result, _qt, popen = self.open(LINK, qt=RuntimeError("no platform"))
        self.assertTrue(result)
        self.assertEqual(popen.call_args.args[0], [XDG_OPEN, LINK])

    def test_with_nothing_to_open_a_folder_the_player_gets_its_path(self):
        result, _qt, popen = self.open(self.folder, xdg_open=None)
        self.assertFalse(result)
        popen.assert_not_called()
        self.assertEqual(len(self.said), 1)
        self.assertIn(str(self.folder), self.said[0])
        self.assertIn("Nothing on this computer opens folders", self.said[0])
        self.assertIn("xdg-utils", self.said[0])
        self.assertTrue(any(str(self.folder) in line for line in self.warned))

    def test_with_nothing_to_open_a_link_the_player_gets_it_to_copy(self):
        result, _qt, _popen = self.open(LINK, xdg_open=None)
        self.assertFalse(result)
        self.assertEqual(self.said, [
            "Nothing on this computer opens links. Install xdg-utils, or "
            f"copy this link into a browser: {LINK}"])

    def test_an_xdg_open_that_cannot_start_raises_nothing(self):
        # Gone between which() and the click, or not executable.
        for error in (FileNotFoundError(2, "No such file or directory"),
                      PermissionError(13, "Permission denied")):
            self.said.clear()
            result, _qt, _popen = self.open(
                self.folder, popen=mock.Mock(side_effect=error))
            self.assertFalse(result)
            self.assertEqual(len(self.said), 1, error)
            self.assertIn(str(self.folder), self.said[0])

    def test_a_folder_that_is_not_there_is_named_and_nothing_is_tried(self):
        gone = self.folder / "not-yet"
        result, qt, popen = self.open(gone, qt=True)
        self.assertFalse(result)
        qt.assert_not_called()
        popen.assert_not_called()
        self.assertEqual(self.said, [f"This folder does not exist: {gone}"])

    def test_no_target_does_nothing(self):
        for target in ("", "  ", None):
            result, qt, popen = self.open(target, qt=True)
            self.assertFalse(result)
            qt.assert_not_called()
            popen.assert_not_called()
        self.assertEqual(self.said, [])

    def test_without_a_line_to_say_it_on_the_log_still_hears(self):
        result, _qt, _popen = self.open(self.folder, xdg_open=None,
                                        say=False)
        self.assertFalse(result)
        self.assertTrue(any(str(self.folder) in line for line in self.warned))

    def test_the_sentence_is_in_the_players_language(self):
        i18n.set_language("fr")
        self.open(self.folder, xdg_open=None)
        self.assertEqual(self.said, [
            "Rien sur cet ordinateur n'ouvre les dossiers. Installez "
            "xdg-utils, ou ouvrez ce dossier vous-même\u00a0: "
            f"{self.folder}"])

    def test_links_and_paths(self):
        for target in (LINK, "steam://rungameid/1672970",
                       "file:///home/player"):
            self.assertTrue(opener.is_link(target), target)
        for target in ("/home/player/logs", "relative/folder",
                       Path("/home/player"), "C:/Users", "", None):
            self.assertFalse(opener.is_link(target), target)


class NoOneElseRunsXdgOpenTest(unittest.TestCase):
    # steamlaunch asks for steam:// first and has Steam's own command as a
    # way out; report.open_url serves the command line too.
    ALLOWED = {"opener.py", "steamlaunch.py", "report.py"}

    def test_every_open_button_goes_through_bol_opener(self):
        found = []
        for path in sorted((ROOT / "bol").glob("*.py")):
            if path.name in self.ALLOWED:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            found += [f"{path.name}:{node.lineno}" for node in ast.walk(tree)
                      if isinstance(node, ast.Constant)
                      and node.value == "xdg-open"]
        self.assertEqual(found, [], "use bol.opener.open_target instead")


if __name__ == "__main__":
    unittest.main()
