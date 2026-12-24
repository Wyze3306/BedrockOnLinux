"""The "?" that keeps a long explanation off the page (#559).

It used to answer the mouse resting on it and nothing else, which left what it
says out of reach of a keyboard, a controller and a touchscreen.
"""
# SPDX-License-Identifier: MIT

import unittest

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QToolTip

from bol import gui
from bol.mc_style import OreHelpBadge
from tests.test_navigation import RingTestCase


class HelpBadgeTests(RingTestCase):
    def badge(self, window, title):
        for badge in window.findChildren(OreHelpBadge):
            if badge.accessibleName() == title:
                return badge
        self.fail(f"no ? beside {title!r}")

    def steam(self):
        """The Dungeons page, whose Steam switch has one."""
        window = self.window()
        self.addCleanup(QToolTip.hideText)
        window.select_edition("dungeons")
        self.app.processEvents()
        return window, window._steam_switch.help_badge

    def assertSays(self, text):
        self.app.processEvents()
        self.assertTrue(QToolTip.isVisible())
        self.assertIn(text, QToolTip.text())

    def test_a_press_shows_it(self):
        _window, badge = self.steam()
        QTest.mouseClick(badge, Qt.LeftButton)
        self.assertSays("steam://rungameid/1672970")

    def test_the_keyboard_shows_it(self):
        window, badge = self.steam()
        self.assertTrue(badge.focusPolicy() & Qt.TabFocus)
        for key in (Qt.Key_Return, Qt.Key_Space):
            with self.subTest(key=key):
                QToolTip.hideText()
                QTest.keyClick(badge, key)
                self.assertSays("steam://rungameid/1672970")
        self.assertIn("steam://", badge.accessibleDescription())
        self.assertFalse(window._steam_switch.isChecked())

    def test_a_controller_stops_on_it_and_a_shows_it(self):
        window, badge = self.steam()
        items, _rects = window.nav._items()
        self.assertIn(badge, items)
        self.assertIn(window._steam_switch, items)

        window.nav.show_ring(window._steam_switch)
        self.assertIs(self.press(window, "left"), badge)
        self.press(window, "accept")
        self.assertSays("steam://rungameid/1672970")
        # It is the text of what is lit up, so it goes when that moves on.
        self.assertIs(self.press(window, "right"), window._steam_switch)
        QTest.qWait(400)        # Qt takes a tip off after a moment
        self.assertFalse(QToolTip.isVisible())

    def test_the_long_settings_texts_are_behind_one(self):
        window = self.window()
        window.toggle_settings()
        shown = "\n".join(label.text() for label
                          in window.settings_page.findChildren(QLabel))
        for title, words in (
                ("Game engine", "Automatic plays with the engine"),
                ("Controller", "for Steam Game Mode"),
                ("Accounts", "with the account that owns it"),
                ("Storage", "Everything the launcher keeps"),
                ("BetterRTX", "Community ray tracing shaders"),
                ("Updates and data fixes", "a small signed data file"),
                ("Network proxy", "network-restricted regions")):
            with self.subTest(card=title):
                self.assertIn(words, self.badge(window, title).toolTip())
                self.assertNotIn(words, shown)

    def test_a_line_worth_reading_stays_on_the_card(self):
        window = self.window()
        window.toggle_settings()
        shown = [label.text() for label
                 in window.settings_page.findChildren(QLabel)]
        self.assertIn(gui.tr("Colour for buttons, selections and the "
                             "controller's focus outline."), shown)


if __name__ == "__main__":
    unittest.main()
