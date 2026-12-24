"""Java Edition's page, PLAY, KILL and what closing the window does (#460).

Mojang's launcher is played here by a stand-in for javaedition.play() that
stays open until it is told to stop: nothing is downloaded or started.
"""
# SPDX-License-Identifier: MIT

import threading
import time
import unittest
from unittest import mock

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication  # noqa: E402

from bol import gui, javaedition, xodus  # noqa: E402
from tests.guiharness import headless_window, qt_app  # noqa: E402

pytestmark = pytest.mark.gui

BUILDS = [
    {"tag": "1.26.65.1", "beta": False, "edition": xodus.edition("release"),
     "installed": True, "build": None, "source": None},
    {"tag": "current", "beta": False, "edition": dict(javaedition.EDITION),
     "installed": False, "build": None, "source": "mojang"},
]


def _until(condition, seconds=10):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.005)
    return condition()


class _FakeLauncher:
    """Mojang's launcher: up at once, there until stopped or closed."""

    def __init__(self, error=None):
        self.error = error
        self.closed = threading.Event()
        self.stopped = False

    def __call__(self, on_started=None, stopped=None, attach=False):
        assert attach       # a window opened again follows what is running
        if self.error:
            raise self.error
        on_started()
        while not self.closed.wait(0.01):
            if stopped():
                self.stopped = True
                return


class _Window(unittest.TestCase):

    def setUp(self):
        qt_app()
        self.problem = None
        for patcher in (
                mock.patch.object(javaedition, "problem",
                                  lambda: self.problem),
                mock.patch.object(javaedition, "choose"),
                mock.patch.object(gui, "single_window_session",
                                  return_value=False)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def open(self, window, launcher=None):
        window._on_versions_loaded([dict(build) for build in BUILDS])
        window._on_edition_rail_clicked("java")
        QCoreApplication.processEvents()


class PageTests(_Window):

    def test_it_is_picked_like_the_other_games(self):
        with headless_window() as window:
            self.assertIn("java", window.rail_edition_buttons)
            self.assertEqual(window.edition_buttons["java"].accessibleName(),
                             "Java Edition")
            window.rail_edition_buttons["java"].click()
            self.assertEqual(window._checked_edition_id(), "java")

    def test_its_page_has_mojangs_launcher_where_a_version_would_be(self):
        with headless_window() as window:
            self.open(window)
            self.assertEqual(window.header_edition_label.text(),
                             "MINECRAFT: JAVA EDITION")
            self.assertEqual(window.ver_sub_label.text(),
                             "Mojang's official launcher")
            self.assertTrue(window.ver_caret.isHidden())
            window.open_picker()
            self.assertFalse(window.version_popup.isVisible())
            # Nothing under the Play bar: the key art goes down to it.
            self.assertTrue(window.edition_info_band.isHidden())
            self.assertTrue(window._hero_fills)
            self.assertEqual(window.status_label.text(), "Ready to play.")
            # And Bedrock's gets its list back.
            window._on_edition_rail_clicked("release")
            self.assertFalse(window.ver_caret.isHidden())

    def test_a_computer_it_does_not_run_on_is_told_on_the_page(self):
        self.problem = "x86-64 computers only, and this one is aarch64"
        with headless_window() as window:
            self.open(window)
            self.assertEqual(window.ver_sub_label.text(),
                             "Not available here")
            self.assertFalse(window.edition_info_band.isHidden())
            self.assertFalse(window._edition_notice.isHidden())
            self.assertEqual(window._edition_notice_title.text(),
                             "Not available here")
            self.assertEqual(window._edition_notice_text.text(), self.problem)
            self.assertTrue(window._steam_card.isHidden())
            # It is about this game, not the next one looked at.
            window._on_edition_rail_clicked("dungeons")
            self.assertTrue(window._edition_notice.isHidden())
            self.open(window)
            self.assertNotEqual(window.status_label.text(), "Ready to play.")


class PlayTests(_Window):

    def test_play_asks_for_no_account_and_no_build(self):
        """Not one of the questions made for a Windows game."""
        started = []
        with headless_window() as window, \
                mock.patch.object(gui, "LaunchWorker") as wine, \
                mock.patch.object(window, "_online_sign_in_settled") as asked, \
                mock.patch.object(window, "warn_box") as warned, \
                mock.patch.object(window, "_start_worker",
                                  side_effect=lambda key, worker, *_a:
                                  started.append((key, worker)) or True):
            window._on_edition_rail_clicked("java")     # with no list read
            window.play_btn.click()
        (key, worker), = started
        self.assertEqual(key, "play")
        self.assertIsInstance(worker, gui.JavaWorker)
        wine.assert_not_called()
        asked.assert_not_called()
        warned.assert_not_called()

    def test_kill_closes_mojangs_launcher_and_leaves_wine_alone(self):
        launcher = _FakeLauncher()
        with headless_window() as window, \
                mock.patch.object(javaedition, "play", launcher), \
                mock.patch.object(gui, "kill_wine", create=True) as wine:
            self.open(window)
            window.play_btn.click()
            self.assertTrue(_until(window._java_open))
            self.assertTrue(_until(lambda: window.status_label.text()
                                   == "Mojang's launcher is open."))
            self.assertEqual(window.play_btn.text(), "KILL")
            window.play_btn.click()
            self.assertEqual(window.status_label.text(),
                             "Closing Java Edition…")
            self.assertTrue(_until(lambda: not window.ui_state["busy"]))
            self.assertTrue(launcher.stopped)
            self.assertFalse(window._java_open())
            self.assertEqual(window.play_btn.text(), "PLAY")
        wine.assert_not_called()
        javaedition.choose.assert_called_once_with()

    def test_its_download_is_named_on_the_bar(self):
        """Mojang's file is reported under the step's name, not as
        Minecraft."""
        from bol.util import progress_step  # noqa: PLC0415
        worker = gui.JavaWorker()
        heard = []
        worker.named_progress.connect(lambda *a: heard.append(a))
        with progress_step(javaedition.STEP):
            worker._download_progress("Mojang's launcher", 512, 1024)
        QCoreApplication.processEvents()
        self.assertEqual([a[0] for a in heard], ["java-launcher"])
        self.assertIn("java-launcher", gui.NAMED_PROGRESS)

    def test_a_failure_is_not_blamed_on_wines_graphics(self):
        ack = mock.Mock(can_acknowledge=True)
        launcher = _FakeLauncher(error=gui.BolError("closed (code 1)"))
        with headless_window() as window, \
                mock.patch.object(javaedition, "play", launcher), \
                mock.patch.object(gui, "gpu_crash_acknowledgement_status",
                                  return_value=ack), \
                mock.patch.object(window, "_offer_gpu_ack") as offered, \
                mock.patch.object(window, "error_box") as told:
            self.open(window)
            window.play_btn.click()
            self.assertTrue(_until(lambda: told.called))
            self.assertFalse(window.ui_state["busy"])
        offered.assert_not_called()
        self.assertIn("closed (code 1)", str(told.call_args))


class CloseTests(_Window):

    def test_the_window_may_go_while_java_edition_is_open(self):
        """Mojang's launcher does without it; a Windows game does not."""
        launcher = _FakeLauncher()
        with headless_window() as window, \
                mock.patch.object(javaedition, "play", launcher), \
                mock.patch.object(gui.QApplication, "quit") as quit_, \
                mock.patch.object(window, "warn_box") as warned:
            self.open(window)
            window.play_btn.click()
            self.assertTrue(_until(window._java_open))
            worker = window._java_worker
            self.assertTrue(window.close())
            warned.assert_not_called()
            self.assertTrue(worker.isRunning())
            quit_.assert_not_called()       # it is still followed
            launcher.closed.set()
            self.assertTrue(_until(lambda: quit_.called))
            worker.wait(5000)
        self.assertFalse(launcher.stopped)


if __name__ == "__main__":
    unittest.main()
