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
                    # No bottom band under PLAY: the key art fills the page,
                    # and the Steam choice lives inside the Play bar's picker.
                    self.assertTrue(window.edition_info_band.isHidden())
                    window.open_picker()
                    self.assertTrue(window.version_popup.isVisible())
                    self.assertEqual(
                        window.version_popup.width(), window.ver_field.width()
                    )
                    self.assertEqual(window.version_popup.list.count(), 2)
                    self.assertTrue(
                        window.version_popup.new_install_btn.isHidden()
                    )
                    said = window.version_popup.list.item(1).toolTip()
                    self.assertIn(f"steam://rungameid/{number}", said)
                    for promise in ("KILL", "presence", "session",
                                    "not installed"):
                        self.assertIn(promise, said)
                    window.version_popup.close()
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
            store_icon = window.ver_icon_lbl.pixmap().toImage()
            window.open_picker()
            window.version_popup._emit_item(window.version_popup.list.item(1))
            self.assertEqual(saved[-1]["steam_launch"], {"dungeons2": True})
            self.assertEqual(window.ver_sub_label.text(), "Through Steam")
            self.assertNotEqual(
                window.ver_icon_lbl.pixmap().toImage(), store_icon
            )
            self.show(window, "legends")
            self.assertFalse(steamlaunch.enabled(window.settings, "legends"))
            self.assertNotEqual(window.ver_sub_label.text(), "Through Steam")
            self.show(window, "dungeons2")
            self.assertTrue(steamlaunch.enabled(window.settings, "dungeons2"))
            self.assertEqual(window.ver_sub_label.text(), "Through Steam")
            window.open_picker()
            window.version_popup._emit_item(window.version_popup.list.item(0))
            self.assertEqual(saved[-1]["steam_launch"], {})
            self.assertNotEqual(window.ver_sub_label.text(), "Through Steam")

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
