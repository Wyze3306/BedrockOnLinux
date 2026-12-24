"""The yellow text next to the logo, and where Settings takes it from."""
# SPDX-License-Identifier: MIT

import json
import tempfile
import unittest
from pathlib import Path

from bol.branding import SPLASHES_REL, launcher_splashes
from tests.guiharness import headless_window, qt_app


class SplashTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def pick(self, window, choice):
        combo = window.splash_combo
        combo.setCurrentIndex(combo.findData(choice))
        self.assertEqual(window.settings["splash_text"], choice)

    def test_it_shows_until_none_is_picked(self):
        with headless_window() as window:
            stage = window.hero_stage
            self.assertIsNotNone(window.settings_page)  # built on first use
            self.assertIn(stage._splash_text, launcher_splashes("en"))
            self.assertEqual(window.splash_combo.currentData(), "linux")

            self.pick(window, "none")
            self.assertEqual(stage._splash_text, "")
            self.assertFalse(stage._splash_enabled())

            # A click on the banner picks another line only while one shows.
            stage.splash_clicked.emit()
            self.assertEqual(stage._splash_text, "")

            self.pick(window, "linux")
            self.assertIn(stage._splash_text, launcher_splashes("en"))

    def test_it_stays_off_at_the_next_start(self):
        with headless_window(splash_text="none") as window:
            self.assertEqual(window.hero_stage._splash_text, "")
            self.assertIsNotNone(window.settings_page)
            self.assertEqual(window.splash_combo.currentData(), "none")

    def test_minecrafts_own_come_from_the_installed_game(self):
        with tempfile.TemporaryDirectory() as game:
            path = Path(game) / SPLASHES_REL
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"splashes": ["One!", "Two!"]}))
            with headless_window(splash_text="minecraft",
                                 game_dir=game) as window:
                stage = window.hero_stage
                seen = {stage._splash_text}
                for _click in range(3):
                    stage.splash_clicked.emit()
                    seen.add(stage._splash_text)
            self.assertEqual(seen, {"One!", "Two!"})

    def test_minecrafts_own_with_no_game_shows_nothing(self):
        with headless_window(splash_text="minecraft") as window:
            self.assertEqual(window.hero_stage._splash_text, "")
            window.hero_stage.splash_clicked.emit()
            self.assertEqual(window.hero_stage._splash_text, "")


if __name__ == "__main__":
    unittest.main()
