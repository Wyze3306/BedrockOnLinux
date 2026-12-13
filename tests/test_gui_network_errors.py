"""Offline, What's new, the engine list in Settings and PLAY's notice say
which host could not be reached and why, not "<urlopen error [Errno -3]
Temporary failure in name resolution>" (bol.neterrors). The Mods page has
its own test in test_gui_mods."""
# SPDX-License-Identifier: MIT

import socket
import time
import unittest
import urllib.error
from unittest import mock

from PySide6.QtCore import QCoreApplication

from bol import gui, log, neterrors, winegdk
from bol.xodus import XodusError
from tests.guiharness import headless_window, qt_app


def _offline(url):
    return neterrors.note_host(urllib.error.URLError(socket.gaierror(
        socket.EAI_AGAIN, "Temporary failure in name resolution")), url)


def _settle(window, *slots):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        workers = [window._workers.get(slot) for slot in slots]
        if all(w is None or w.isFinished() for w in workers):
            break
        time.sleep(0.01)
    for _ in range(20):
        QCoreApplication.processEvents()


class OfflineSentenceTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        qt_app()

    def setUp(self):
        quiet = mock.patch.object(log, "_print")
        quiet.start()
        self.addCleanup(quiet.stop)

    def test_whats_new_names_the_host_out_of_reach(self):
        with headless_window() as window, \
                mock.patch.object(gui, "mc_releases", side_effect=_offline(
                    "https://feedback.minecraft.net/api/v2/articles.json")), \
                mock.patch.object(gui, "gh_releases", side_effect=_offline(
                    "https://api.github.com/repos/a/b/releases")):
            _ = window.changelog_page   # the views build lazily
            window.load_changelogs(force=True)
            rid = window._changelog_req_id
            _settle(window, f"changelog-game-{rid}",
                    f"changelog-launcher-{rid}")
            game = window.game_changelog_view.toPlainText()
            launcher = window.launcher_changelog_view.toPlainText()
        self.assertIn("feedback.minecraft.net could not be found, so this "
                      "computer looks offline.", game)
        self.assertIn("api.github.com could not be found", launcher)
        for text in (game, launcher):
            self.assertNotIn("urlopen", text)
            self.assertNotIn("Errno", text)

    def test_the_engine_list_names_the_host_out_of_reach(self):
        with headless_window() as window, \
                mock.patch.object(winegdk, "published_engines",
                                  side_effect=_offline(
                                      "https://api.github.com/repos/a/b")):
            _ = window.settings_page    # the settings tabs build lazily
            window._find_engines()
            _settle(window, "engine-list")
            said = window.engine_find_note.text()
        self.assertIn("api.github.com could not be found, so this computer "
                      "looks offline.", said)
        self.assertNotIn("urlopen", said)

    def test_plays_notice_says_why_in_plain_words(self):
        def list_versions(edition_id, ignore_cache=False):
            try:
                raise _offline("https://raw.githubusercontent.com/gdk.json")
            except urllib.error.URLError as exc:
                raise XodusError("Could not read the list of Minecraft "
                                 f"builds ({exc}).") from exc

        with mock.patch.dict(gui._VERSION_LIST_ERRORS, clear=True), \
                mock.patch.object(gui, "list_versions", list_versions), \
                mock.patch.object(gui.log, "_LOG_SINK", lambda _line: None):
            gui.MainWindow._fetch_edition_versions(
                {"id": "release", "beta": False})
            why = gui._VERSION_LIST_ERRORS["release"]
            with headless_window() as window, \
                    mock.patch.object(window, "warn_box") as box, \
                    mock.patch.object(gui, "LaunchWorker"):
                window.do_play()
        self.assertEqual(why, "raw.githubusercontent.com could not be "
                              "found, so this computer looks offline.")
        _title, text = box.call_args.args[:2]
        self.assertIn(why, text)
        self.assertNotIn("urlopen", text)


if __name__ == "__main__":
    unittest.main()
