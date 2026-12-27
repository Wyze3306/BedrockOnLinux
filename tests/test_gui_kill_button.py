"""KILL says STOPPING… until what it stops has ended, and can be pressed again.

Stopping Wine takes seconds, and the button used to answer with nothing: it
froze the window meanwhile, or got pressed again.
"""
# SPDX-License-Identifier: MIT

import threading
import unittest
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QPushButton

from bol import gui, prefix
from tests.guiharness import headless_window, qt_app


class KillButtonTests(unittest.TestCase):
    def setUp(self):
        self.app = qt_app()
        context = headless_window()
        self.window = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.button = self.window.play_btn

    def kill(self, **kwargs):
        patch = mock.patch.object(gui, "kill_wine", **kwargs)
        self.addCleanup(patch.stop)
        return patch.start()

    def until(self, reached):
        for _ in range(300):
            self.app.processEvents()
            if reached():
                return True
            QTest.qWait(10)
        return False

    def focus_kill(self):
        self.window.show()
        self.window.activateWindow()
        self.window._set_busy(True)
        self.app.processEvents()
        self.button.setFocus(Qt.TabFocusReason)
        self.assertTrue(self.until(self.button.hasFocus))

    def assertStopping(self):
        self.assertEqual(self.button.text(), "STOPPING…")
        self.assertFalse(self.button.isEnabled())
        self.assertTrue(self.button._sunk)
        self.assertTrue(self.window._kill_retry_timer.isActive())

    def assertReady(self, text):
        self.assertEqual(self.button.text(), text)
        self.assertTrue(self.button.isEnabled())
        self.assertFalse(self.button._sunk)
        self.assertFalse(self.window._kill_retry_timer.isActive())

    def test_it_says_stopping_until_the_game_has_ended(self):
        self.kill(return_value=3)
        self.window._set_busy(True)
        self.assertReady("KILL")
        self.button.click()
        self.assertStopping()
        self.assertEqual(self.window._kill_retry_timer.interval(), 10_000)
        QTest.qWait(50)
        self.assertStopping()
        self.window._set_busy(False)
        self.assertReady("PLAY")

    def test_it_can_be_pressed_again_when_the_end_does_not_come(self):
        killed = self.kill(return_value=3)
        self.window._set_busy(True)
        self.button.click()
        self.window._on_kill_retry_timeout()
        self.assertReady("KILL")
        self.button.click()
        self.assertStopping()
        self.assertTrue(self.until(lambda: killed.call_count == 2))

    def test_nothing_running_gives_kill_back_at_once(self):
        # Pressed while the launch still prepares, before Wine starts.
        self.kill(return_value=0)
        self.window._set_busy(True)
        self.button.click()
        self.assertStopping()
        self.assertTrue(self.until(self.button.isEnabled))
        self.assertReady("KILL")

    def test_a_kill_that_fails_gives_the_button_back(self):
        self.kill(side_effect=OSError("no /proc"))
        self.window._set_busy(True)
        with mock.patch.object(gui, "warn") as warned:
            self.button.click()
            self.assertTrue(self.until(self.button.isEnabled))
        self.assertReady("KILL")
        warned.assert_called_once()

    def test_the_window_does_not_wait_for_wine(self):
        ended = threading.Event()
        self.addCleanup(ended.set)
        self.kill(side_effect=lambda: ended.wait(5) and 1)
        self.window._set_busy(True)
        self.button.click()
        self.assertFalse(ended.is_set())
        self.assertStopping()

    def test_force_stop_does_not_make_the_window_wait_either(self):
        # In a Flatpak it may ask another sandbox, which can take seconds.
        ended, ran_on = threading.Event(), []
        self.addCleanup(ended.set)

        def stop():
            ran_on.append(threading.current_thread())
            ended.wait(5)
            return 1

        self.kill(side_effect=stop)
        self.window.toggle_settings()
        row = next(button for button in self.window.findChildren(QPushButton)
                   if button.text() == "Force stop Minecraft")
        row.click()
        self.assertTrue(self.until(lambda: ran_on))
        self.assertIsNot(ran_on[0], threading.main_thread())

    def test_the_keyboard_stays_on_the_button(self):
        self.kill(return_value=3)
        self.focus_kill()
        self.button.click()
        # Not on the profile next to it, which Qt would pick.
        self.assertFalse(self.window.prof_card.hasFocus())
        self.window._set_busy(False)
        self.assertIs(self.window.focusWidget(), self.button)

    def test_the_focus_is_not_taken_back_from_elsewhere(self):
        self.kill(return_value=3)
        self.focus_kill()
        self.button.click()
        self.window.ver_field.setFocus(Qt.TabFocusReason)
        self.window._set_busy(False)
        self.assertIs(self.window.focusWidget(), self.window.ver_field)


class KillWineTests(unittest.TestCase):
    def test_it_says_how_many_processes_it_stopped(self):
        for stopped in (0, 4):
            with self.subTest(stopped=stopped), \
                    mock.patch.object(prefix, "WINE_UWP_PREFIX") as uwp, \
                    mock.patch.object(prefix, "stop_prefix_procs",
                                      return_value=(stopped, 0)):
                uwp.is_dir.return_value = False
                self.assertEqual(prefix.kill_wine(), stopped)


if __name__ == "__main__":
    unittest.main()
