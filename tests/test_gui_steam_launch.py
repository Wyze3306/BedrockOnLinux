"""The "Launch through Steam" switch on a game's page, and PLAY with it (#467)."""
# SPDX-License-Identifier: MIT

import unittest
from unittest import mock

from bol import gui, steamlaunch
from tests.guiharness import headless_window, qt_app


class SteamSwitchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def show(self, window, edition_id):
        window.select_edition(edition_id)
        self.app.processEvents()

    def test_the_switch_is_on_the_pages_of_the_games_steam_sells(self):
        with headless_window() as window:
            for edition_id, number in steamlaunch.APP_IDS.items():
                with self.subTest(edition=edition_id):
                    self.show(window, edition_id)
                    self.assertFalse(window._steam_card.isHidden())
                    self.assertFalse(window._steam_switch.isChecked())
                    # What it means is behind the "?", for that game.
                    self.assertLess(len(window._steam_note.text()), 40)
                    said = window._steam_switch.help_badge.toolTip()
                    self.assertIn(f"steam://rungameid/{number}", said)
                    for promise in ("KILL", "presence", "session",
                                    "not installed"):
                        self.assertIn(promise, said)
                    self.assertTrue(window._edition_notice.isHidden())
            for edition_id in ("education", "release", "uwp"):
                with self.subTest(edition=edition_id):
                    self.show(window, edition_id)
                    self.assertTrue(window.edition_info_band.isHidden())

    def test_turning_it_on_is_saved_for_that_game_alone(self):
        saved = []
        with headless_window() as window, \
                mock.patch.object(gui, "save_settings",
                                  lambda settings: saved.append(
                                      dict(settings))):
            self.show(window, "dungeons2")
            window._steam_switch.switch.setChecked(True)
            self.assertEqual(saved[-1]["steam_launch"], {"dungeons2": True})
            self.assertEqual(window.ver_sub_label.text(), "Through Steam")
            self.show(window, "legends")
            self.assertFalse(window._steam_switch.isChecked())
            self.assertNotEqual(window.ver_sub_label.text(), "Through Steam")
            self.show(window, "dungeons2")
            self.assertTrue(window._steam_switch.isChecked())
            window._steam_switch.switch.setChecked(False)
            self.assertEqual(saved[-1]["steam_launch"], {})

    def test_play_hands_the_game_to_steam_and_starts_nothing(self):
        with headless_window(steam_launch={"dungeons": True}) as window, \
                mock.patch.object(steamlaunch, "open_game",
                                  return_value="steam://rungameid/1672970"
                                  ) as opened, \
                mock.patch.object(gui, "LaunchWorker") as worker:
            self.show(window, "dungeons")
            window.do_play()
        opened.assert_called_once_with("dungeons")
        worker.assert_not_called()
        self.assertFalse(window.ui_state["busy"])
        self.assertFalse(window.ui_state.get("launch_active"))
        self.assertIn("Steam was asked to start Minecraft Dungeons.",
                      window.status_label.text())

    def test_without_steam_play_says_so(self):
        with headless_window(steam_launch={"legends": True}) as window, \
                mock.patch.object(steamlaunch, "open_game",
                                  side_effect=steamlaunch.SteamMissing(
                                      "no steam")), \
                mock.patch.object(gui, "LaunchWorker") as worker, \
                mock.patch.object(window, "warn_box") as warned:
            self.show(window, "legends")
            window.do_play()
        worker.assert_not_called()
        title, message = warned.call_args.args
        self.assertEqual(title, "Steam is not available")
        self.assertIn("Launch through Steam", message)
        self.assertFalse(window.ui_state["busy"])

    def test_with_the_switch_off_play_is_the_store_launch(self):
        with headless_window(steam_launch={"legends": True}) as window, \
                mock.patch.object(steamlaunch, "open_game") as opened, \
                mock.patch.object(window, "selected_version",
                                  return_value=None), \
                mock.patch.object(window, "warn_box") as warned:
            self.show(window, "dungeons")
            window.do_play()
        opened.assert_not_called()
        self.assertEqual(warned.call_args.args[0], "No version selected")


if __name__ == "__main__":
    unittest.main()
