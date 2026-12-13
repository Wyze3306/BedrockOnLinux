"""BOL_DEBUG_STALL arms a watchdog that names what froze the event loop.

A timer on the UI thread can only report a stall once it is over; the
watchdog's own thread dumps the stack while the blocking call is still on
it, which is the only version that says *what* froze the window.
"""
# SPDX-License-Identifier: MIT

import io
import os
import time
import unittest
from unittest import mock

from PySide6.QtCore import QTimer, qWarning

from bol import gui
from tests.guiharness import qt_app


class StallWatchdogTests(unittest.TestCase):
    def setUp(self):
        self.app = qt_app()
        self.out = io.StringIO()

    def _watchdog(self, threshold_s):
        dog = gui._StallWatchdog(self.app, threshold_s, stream=self.out)
        dog.start()
        self.addCleanup(dog.stop)
        return dog

    def test_a_block_is_reported_while_it_is_on_the_stack(self):
        self._watchdog(threshold_s=0.08)

        def freeze_ui():
            time.sleep(0.4)

        QTimer.singleShot(20, freeze_ui)
        QTimer.singleShot(900, self.app.quit)
        self.app.exec()
        text = self.out.getvalue()
        self.assertIn("UI thread silent", text)
        # The blocking call is still running when the dump is taken, so the
        # report names it rather than only measuring the lateness it left.
        self.assertIn("freeze_ui", text)
        self.assertIn("UI thread answered", text)

    def test_a_quiet_loop_reports_nothing(self):
        self._watchdog(threshold_s=0.3)
        QTimer.singleShot(400, self.app.quit)
        self.app.exec()
        self.assertNotIn("UI thread silent", self.out.getvalue())

    def test_painter_warnings_are_reported_with_their_stack(self):
        # Qt's "active painter" warning never names the painter; the watch
        # answers with the stacks that were live when it fired.
        self._paint_handler = gui._install_qt_paint_watch(
            time.monotonic(), stream=self.out)
        self.addCleanup(gui.qInstallMessageHandler, None)
        qWarning("QBackingStore::endPaint() called with active painter")
        text = self.out.getvalue()
        self.assertIn("BOL-PAINT", text)
        self.assertIn("active painter", text)
        self.assertIn("<== UI", text)
        # Other Qt chatter is passed through, not intercepted.
        qWarning("ordinary warning")
        self.assertNotIn("ordinary warning", text)

    def test_stop_waits_for_its_thread_to_end(self):
        # The thread holds the watchdog through its target. Still running
        # once stop() returned, it could free the watchdog's QTimer and
        # signal receivers off the UI thread: CI on 1a86a0b hung in
        # test_armed_only_by_the_env (f60d8a9's hang stopped in the same
        # stretch of tests), and that test run 400 times in one process
        # crashed one run in two.
        dog = gui._StallWatchdog(self.app, 0.3, stream=self.out)
        dog.start()
        dog.stop()
        self.assertFalse(dog._thread.is_alive())

    def test_armed_only_by_the_env(self):
        # Uninstalled first (cleanups run last first): Qt does not own the
        # handler, and _STALL_WATCH is what keeps it alive.
        self.addCleanup(gui._STALL_WATCH.clear)
        self.addCleanup(gui.qInstallMessageHandler, None)
        env = {k: v for k, v in os.environ.items()
               if k != gui._DEBUG_STALL_ENV}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertIsNone(gui._stall_watch_start(self.app))
        for raw, want in (("90", 0.09), ("junk", 0.12), ("1", 0.04)):
            with mock.patch.dict(os.environ, {gui._DEBUG_STALL_ENV: raw}):
                dog = gui._stall_watch_start(self.app)
                self.assertIsNotNone(dog)
                self.assertAlmostEqual(dog._threshold, want)
                dog.stop()


if __name__ == "__main__":
    unittest.main()
