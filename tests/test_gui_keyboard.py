"""The window with the keyboard only: what Tab reaches, and what Space and
Enter open."""
# SPDX-License-Identifier: MIT

import os
import unittest
from unittest import mock

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QAbstractScrollArea, QApplication  # noqa: E402

from tests.guiharness import headless_window, qt_app  # noqa: E402

pytestmark = pytest.mark.gui


class DockKeyboardTests(unittest.TestCase):
    """The account at the top of the rail, the version and the profile in
    the bar under PLAY."""

    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def setUp(self):
        # The controller ring stays out of it: this is the keyboard alone.
        environ = mock.patch.dict(os.environ, {"BOL_CONTROLLER": "0"})
        environ.start()
        self.addCleanup(environ.stop)

    def _tab_stops(self, window, presses=40):
        stops = []
        for _ in range(presses):
            QTest.keyClick(QApplication.focusWidget() or window, Qt.Key_Tab)
            QCoreApplication.processEvents()
            stops.append(QApplication.focusWidget())
        return stops

    def test_tab_reaches_the_version_the_profile_and_the_account(self):
        """They were frames that never took the focus: without a mouse there
        was no way to choose a version, a profile or an account."""
        with headless_window() as window:
            window.show()
            window.activateWindow()
            QCoreApplication.processEvents()
            stops = self._tab_stops(window)
            reached = {name: getattr(window, name) in stops
                       for name in ("acct_card", "ver_field", "prof_card")}
        self.assertEqual(reached, {"acct_card": True, "ver_field": True,
                                   "prof_card": True})

    def test_tab_goes_through_the_play_page_as_it_reads(self):
        """The log and the profile came before PLAY, the page's scroll area
        took a Tab of its own with nothing to show for it, and of the eight
        tabs of the header and the rail Tab reached one, What's New:
        Settings and the header were out of reach."""
        with headless_window() as window:
            window.show()
            window.activateWindow()
            QCoreApplication.processEvents()
            window.acct_card.setFocus(Qt.TabFocusReason)
            QCoreApplication.processEvents()
            stops = [window.acct_card]
            for _ in range(40):
                QTest.keyClick(QApplication.focusWidget(), Qt.Key_Tab)
                QCoreApplication.processEvents()
                if QApplication.focusWidget() is window.acct_card:
                    break
                stops.append(QApplication.focusWidget())
            names = {
                "account": window.acct_card,
                "edition": window.rail_stable_btn,
                "what's new": window.whats_new_btn,
                "settings": window.settings_btn,
                "header tab": window.rail_buttons["home"],
                "version": window.ver_field,
                "PLAY": window.play_btn,
                "profile": window.prof_card,
                "log": window.details_btn,
            }
            reached = [name for widget in stops
                       for name, wanted in names.items() if widget is wanted]
            scroll_areas = [widget for widget in stops
                            if isinstance(widget, QAbstractScrollArea)]
        self.assertEqual(reached, list(names))
        self.assertEqual(scroll_areas, [])

    def test_the_log_button_is_named_in_the_players_language(self):
        """"Show Activity Logs" in every language: the name a screen reader
        says for the button, which draws only its icon. It had no tip."""
        from bol import i18n  # noqa: PLC0415
        self.addCleanup(i18n.set_language, "en")
        with mock.patch.dict(os.environ, {"BOL_LANG": "fr"}), \
                headless_window() as window:
            button = window.details_btn
            said = [(button.text(), button.toolTip())]
            button.click()
            QCoreApplication.processEvents()
            said.append((button.text(), button.toolTip()))
        self.assertEqual(said, [
            ("Afficher le journal d'activité",
             "Afficher le journal d'activité"),
            ("Masquer le journal d'activité",
             "Masquer le journal d'activité"),
        ])

    def test_the_open_pages_tile_stays_lit(self):
        """What's New and Settings left the header tabs' group: a second
        click on the open page's tile leaves it lit, and another page
        opening puts it out."""
        with headless_window() as window:
            window.show()
            QCoreApplication.processEvents()
            lit = []
            for press in (window.settings_btn, window.settings_btn,
                          window.whats_new_btn, window.go_home):
                press() if press == window.go_home else press.click()
                QCoreApplication.processEvents()
                lit.append([key for key, tile in window.rail_buttons.items()
                            if tile.isChecked() and key in (
                                "settings", "changelog", "home")])
        self.assertEqual(lit, [["settings"], ["settings"], ["changelog"],
                               ["home"]])

    def test_space_and_enter_open_what_a_click_opens(self):
        """Enter on the version opens the list, and is not left to reach
        the window, where it presses PLAY."""
        with headless_window() as window, \
                mock.patch.object(window, "do_play") as play:
            window.show()
            window.activateWindow()
            QCoreApplication.processEvents()
            box = window.ver_field
            opened = []
            box.clicked.connect(lambda: opened.append(True))
            box.setFocus(Qt.TabFocusReason)
            QCoreApplication.processEvents()
            focused = box.hasFocus()
            for key in (Qt.Key_Return, Qt.Key_Space):
                QTest.keyClick(box, key)
                QCoreApplication.processEvents()
                popup = QApplication.activePopupWidget()
                if popup is not None:
                    popup.close()
                    QCoreApplication.processEvents()
        self.assertTrue(focused)
        self.assertEqual(opened, [True, True])
        play.assert_not_called()

    def test_the_window_opens_with_no_outline_and_enter_still_plays(self):
        """The window hands the account, its first box, the focus as it
        opens: the outline showed with no key pressed, and Enter opened the
        accounts menu where it had always pressed PLAY."""
        with headless_window() as window, \
                mock.patch.object(window, "do_play") as play:
            window.show()
            window.activateWindow()
            QCoreApplication.processEvents()
            boxes = (window.acct_card, window.ver_field, window.prof_card)
            opened = []
            for box in boxes:
                box.clicked.connect(lambda: opened.append(True))
            focused = QApplication.focusWidget()
            on_a_box = focused in boxes
            if on_a_box:
                as_opened = focused.grab().toImage()
                focused.clearFocus()
                QCoreApplication.processEvents()
                unfocused = focused.grab().toImage()
                focused.setFocus(Qt.ActiveWindowFocusReason)
                QCoreApplication.processEvents()
            QTest.keyClick(QApplication.focusWidget() or window, Qt.Key_Return)
            QCoreApplication.processEvents()
        if on_a_box:
            self.assertEqual(as_opened, unfocused)
        self.assertEqual(opened, [])
        play.assert_called_once()

    def test_tab_brings_up_the_outline(self):
        with headless_window() as window:
            window.show()
            window.activateWindow()
            QCoreApplication.processEvents()
            box = window.prof_card
            box.clearFocus()
            QCoreApplication.processEvents()
            plain = box.grab().toImage()
            box.setFocus(Qt.TabFocusReason)
            QCoreApplication.processEvents()
            outlined = box.grab().toImage()
        self.assertNotEqual(plain, outlined)

    def test_a_click_brings_up_no_outline(self):
        """The outline is for the keyboard: the mouse never gives it the
        focus."""
        with headless_window() as window:
            window.show()
            QCoreApplication.processEvents()
            policy = window.prof_card.focusPolicy()
        self.assertEqual(policy, Qt.TabFocus)


class SwitchNameTests(unittest.TestCase):
    """What a screen reader says for each switch."""

    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def test_every_switch_is_named_after_its_row(self):
        """The switch takes the focus and has no text of its own: it was
        read as a bare "toggle button", with nothing of what it turns on."""
        from bol.gui import SwitchRow  # noqa: PLC0415
        with headless_window() as window:
            window.resize(1280, 800)
            window.show()
            window.open_settings()
            QCoreApplication.processEvents()
            rows = [row for row in window.findChildren(SwitchRow)
                    if row.label.text()]
            unnamed = [row.label.text() for row in rows
                       if row.switch.accessibleName() != row.label.text()]
        self.assertTrue(rows)
        self.assertEqual(unnamed, [])


if __name__ == "__main__":
    unittest.main()
