"""The "?" that keeps a long explanation off the page (#559).

It used to answer the mouse resting on it and nothing else, which left what it
says out of reach of a keyboard, a controller and a touchscreen.
"""
# SPDX-License-Identifier: MIT

import unittest
from unittest import mock

from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QHelpEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QToolTip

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

    def test_tooltip_anchor_clears_badge_above_and_below(self):
        badge = self.controller_badge()
        captured = []
        with mock.patch("bol.mc_style.QToolTip.showText",
                        side_effect=lambda *args: captured.append(args)):
            badge.show_help()
        self.assertEqual(len(captured), 1)
        local = badge.mapFromGlobal(captured[0][0])
        # Qt's QTipLabel::placeTip offsets pos by (+2, +16) below and puts
        # the bottom edge at pos.y - 8 when flipped above; neither may
        # intersect the badge's own rect.
        self.assertGreater(local.x() + 2, badge.width())
        self.assertGreater(local.y() + 16, badge.height())
        self.assertLess(local.y() - 8, 0)

    def test_native_tooltip_event_uses_show_help(self):
        badge = self.controller_badge()
        with mock.patch.object(badge, "show_help") as show_help:
            ev = QHelpEvent(
                QEvent.ToolTip, QPoint(4, 4), badge.mapToGlobal(QPoint(4, 4)),
            )
            self.assertTrue(QApplication.sendEvent(badge, ev))
        show_help.assert_called_once_with()

    def test_leave_while_pointer_stays_on_badge_does_not_flicker_hide(self):
        badge = self.controller_badge()
        inside = badge.mapToGlobal(badge.rect().center())
        outside = badge.mapToGlobal(QPoint(-20, -20))
        with mock.patch("bol.mc_style.QToolTip.isVisible", return_value=True), \
                mock.patch("bol.mc_style.QToolTip.hideText") as hide_text:
            with mock.patch("bol.mc_style.QCursor.pos", return_value=inside):
                QApplication.sendEvent(badge, QEvent(QEvent.Leave))
            hide_text.assert_not_called()

            with mock.patch("bol.mc_style.QCursor.pos", return_value=outside), \
                    mock.patch("bol.mc_style.QApplication.widgetAt",
                               return_value=None):
                QApplication.sendEvent(badge, QEvent(QEvent.Leave))
            hide_text.assert_called_once_with()

    def controller_badge(self):
        window = self.window()
        self.addCleanup(QToolTip.hideText)
        window.toggle_settings()
        self.app.processEvents()
        return self.badge(window, "Controller")


if __name__ == "__main__":
    unittest.main()
