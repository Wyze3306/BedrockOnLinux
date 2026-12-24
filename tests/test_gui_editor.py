"""Bedrock Editor from the launcher window (#286).

The Editor is the game itself, started with the protocol URI a Windows
shortcut to "minecraft:?Editor=true" hands it, so the window offers it as
PLAY with one flag set rather than as a separate install.
"""
# SPDX-License-Identifier: MIT

import unittest
from unittest import mock

from bol import gui
from tests.guiharness import headless_window, qt_app


class EditorButtonTests(unittest.TestCase):
    def setUp(self):
        self.app = qt_app()

    def test_it_is_beside_the_version_of_the_games_that_have_it(self):
        with headless_window() as window:
            for edition, there in (("preview", True), ("dungeons", False),
                                   ("java", False), ("uwp", False),
                                   ("education", False), ("release", True)):
                with self.subTest(edition=edition):
                    window.select_edition(edition)
                    self.app.processEvents()
                    self.assertEqual(not window.editor_btn.isHidden(), there)
            # Drawn as an icon: its name is what a screen reader says, and
            # the tip has it with what the Editor is.
            self.assertEqual(window.editor_btn.text(), "Open Bedrock Editor")
            self.assertIn("Open Bedrock Editor", window.editor_btn.toolTip())
            self.assertIn("world-building", window.editor_btn.toolTip())

    def test_the_button_plays_with_the_editor_flag(self):
        with headless_window() as window:
            with mock.patch.object(window, "do_play") as play:
                window.editor_btn.click()
            play.assert_called_once_with(editor=True)

    def test_it_waits_while_a_game_runs(self):
        with headless_window() as window:
            window._set_busy(True)
            self.assertFalse(window.editor_btn.isEnabled())
            window._set_busy(False)
            self.assertTrue(window.editor_btn.isEnabled())

    def test_the_launch_thread_carries_the_flag(self):
        worker = gui.LaunchWorker({"edition": "release", "tag": "1"},
                                  editor=True)
        with mock.patch.object(gui, "setup_or_join"), \
                mock.patch.object(gui, "single_window_session",
                                  return_value=False), \
                mock.patch.object(gui, "load_settings", return_value={}), \
                mock.patch.object(gui, "launch") as launch:
            worker.run()
        self.assertTrue(launch.call_args.kwargs["editor"])

    def test_play_stays_a_plain_launch(self):
        # PLAY is connected to clicked(bool); the flag must never be the
        # button's checked state.
        with headless_window() as window:
            with mock.patch.object(gui, "LaunchWorker") as worker, \
                    mock.patch.object(window, "selected_version",
                                      return_value={"edition": {"id": "release"},
                                                    "tag": "1"}), \
                    mock.patch.object(window, "_online_sign_in_settled",
                                      return_value=True), \
                    mock.patch.object(window, "_preview_data_settled",
                                      return_value=True), \
                    mock.patch.object(window, "_start_worker",
                                      return_value=True):
                window.play_btn.click()
            self.assertFalse(worker.call_args.kwargs["editor"])


if __name__ == "__main__":
    unittest.main()
