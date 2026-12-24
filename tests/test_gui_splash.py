"""The yellow text next to the logo, and the switch that takes it off."""
# SPDX-License-Identifier: MIT

import unittest

from bol.branding import launcher_splashes
from tests.guiharness import headless_window, qt_app


class SplashTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def test_it_shows_until_it_is_switched_off(self):
        with headless_window() as window:
            stage = window.hero_stage
            self.assertIsNotNone(window.settings_page)  # built on first use
            self.assertIn(stage._splash_text, launcher_splashes("en"))
            self.assertTrue(window._splash_text_switch.isChecked())

            window._splash_text_switch.switch.setChecked(False)
            self.assertIs(window.settings["splash_text"], False)
            self.assertEqual(stage._splash_text, "")
            self.assertFalse(stage._splash_enabled())

            # A click on the banner picks another line only while one shows.
            stage.splash_clicked.emit()
            self.assertEqual(stage._splash_text, "")

            window._splash_text_switch.switch.setChecked(True)
            self.assertIn(stage._splash_text, launcher_splashes("en"))

    def test_it_stays_off_at_the_next_start(self):
        with headless_window(splash_text=False) as window:
            self.assertEqual(window.hero_stage._splash_text, "")
            self.assertIsNotNone(window.settings_page)
            self.assertFalse(window._splash_text_switch.isChecked())


if __name__ == "__main__":
    unittest.main()
