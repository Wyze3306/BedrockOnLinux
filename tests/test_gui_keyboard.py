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
                "Bedrock Editor": window.editor_btn,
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


class KeyboardOutlineTests(unittest.TestCase):
    """Where Tab is, on the controls that draw nothing of their own."""

    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def setUp(self):
        environ = mock.patch.dict(os.environ, {"BOL_CONTROLLER": "0"})
        environ.start()
        self.addCleanup(environ.stop)

    @staticmethod
    def _outlines(top):
        from bol.navigation import FocusRing  # noqa: PLC0415
        return [ring for ring in top.findChildren(FocusRing)
                if ring.isVisible()]

    def _tab_to(self, window, wanted, presses=40):
        for _ in range(presses):
            QTest.keyClick(QApplication.focusWidget() or window, Qt.Key_Tab)
            QCoreApplication.processEvents()
            if QApplication.focusWidget() is wanted:
                return True
        return False

    def test_tab_puts_an_outline_around_a_switch(self):
        """Settings' switches, the rail's tiles, the tabs and the dropdowns
        drew nothing when Tab reached them: nothing on screen said where
        the focus was."""
        from bol.gui import ToggleSwitch  # noqa: PLC0415
        with headless_window() as window:
            window.resize(1280, 800)
            window.show()
            window.activateWindow()
            window.open_settings()
            QCoreApplication.processEvents()
            switch = next(s for s in window._settings_page.findChildren(
                ToggleSwitch) if s.isVisible())
            reached = self._tab_to(window, switch)
            outlines = self._outlines(window)
            around = [ring for ring in outlines if ring.geometry().contains(
                switch.geometry().translated(
                    switch.mapTo(window, switch.rect().topLeft())
                    - switch.geometry().topLeft()))]
        self.assertTrue(reached)
        self.assertEqual(len(outlines), 1)
        self.assertEqual(len(around), 1)

    def test_the_mouse_takes_the_outline_away(self):
        from PySide6.QtCore import QPoint  # noqa: PLC0415
        with headless_window() as window:
            window.show()
            window.activateWindow()
            QCoreApplication.processEvents()
            QTest.keyClick(QApplication.focusWidget() or window, Qt.Key_Tab)
            QCoreApplication.processEvents()
            shown = bool(self._outlines(window))
            keeper = window.keyboard_ring
            keeper._mouse_at = QPoint(-10_000, -10_000)   # it moved far
            keeper._tick()
            QCoreApplication.processEvents()
            gone = not self._outlines(window)
        self.assertTrue(shown)
        self.assertTrue(gone)

    def test_a_click_brings_up_no_outline_anywhere(self):
        with headless_window() as window:
            window.resize(1280, 800)
            window.show()
            window.activateWindow()
            window.open_settings()
            QCoreApplication.processEvents()
            QTest.mouseClick(window.settings_btn, Qt.LeftButton)
            QCoreApplication.processEvents()
            outlines = self._outlines(window)
        self.assertEqual(outlines, [])

    def test_tab_in_a_dialog_puts_the_outline_in_the_dialog(self):
        from bol import gui_report  # noqa: PLC0415
        with headless_window() as window:
            window.show()
            dialog = gui_report.ReportDialog(window, theme=window.theme)
            dialog.show()
            dialog.activateWindow()
            QCoreApplication.processEvents()
            QTest.keyClick(QApplication.focusWidget() or dialog, Qt.Key_Tab)
            QCoreApplication.processEvents()
            in_dialog = self._outlines(dialog)
            dialog.reject()
            QCoreApplication.processEvents()
        self.assertEqual(len(in_dialog), 1)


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


class IconButtonNameTests(unittest.TestCase):
    """A button that shows no word says what it does, in the player's
    language: a name for a screen reader, a tip for the mouse."""

    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def test_every_icon_button_is_named_and_has_a_tip(self):
        """Mods' and Add-ons & Maps' ↻ had neither; the profiles' ⋯ had an
        English name and no tip; the accent swatches were named by their
        hex codes, with no tip."""
        import re  # noqa: PLC0415

        from PySide6.QtWidgets import QAbstractButton  # noqa: PLC0415

        from bol import i18n  # noqa: PLC0415
        from bol.gui import ToggleSwitch  # noqa: PLC0415
        self.addCleanup(i18n.set_language, "en")
        missing = {}
        said = []
        with mock.patch.dict(os.environ, {"BOL_LANG": "fr"}), \
                headless_window() as window:
            window.resize(1280, 800)
            window.show()
            for opener in ("open_content", "open_mods", "open_profiles",
                           "open_settings"):
                getattr(window, opener)()
                for _ in range(10):     # the page fills itself in after
                    QCoreApplication.processEvents()
                page = window.stack.currentWidget()
                said += [(b.accessibleName(), b.toolTip())
                         for b in page.findChildren(QAbstractButton)
                         if b.objectName() == "MoreBtn" and b.isVisible()]
                for button in page.findChildren(QAbstractButton):
                    if (not button.isVisible()
                            or isinstance(button, ToggleSwitch)
                            or re.search(r"\w", button.text())):
                        continue
                    if not (button.accessibleName() and button.toolTip()):
                        missing.setdefault(opener, []).append(
                            (button.objectName(), button.text(),
                             button.accessibleName(), button.toolTip()))
        self.assertEqual(missing, {})
        self.assertEqual(said[:1], [("Plus d'actions pour Par défaut",
                                     "Plus d'actions")])

    def test_the_accent_swatches_are_named_by_colour(self):
        from bol import i18n  # noqa: PLC0415
        self.addCleanup(i18n.set_language, "en")
        with mock.patch.dict(os.environ, {"BOL_LANG": "fr"}), \
                headless_window() as window:
            window.open_settings()
            QCoreApplication.processEvents()
            names = [(sw.accessibleName(), sw.toolTip())
                     for sw in window._accent_swatches.values()]
        self.assertEqual(names, [("Vert", "Vert"), ("Or", "Or"),
                                 ("Rouge", "Rouge"), ("Bleu", "Bleu"),
                                 ("Violet", "Violet"),
                                 ("Sarcelle", "Sarcelle")])

    def test_the_account_tile_is_named_as_it_reads(self):
        with headless_window() as window:
            window.show()
            QCoreApplication.processEvents()
            name = window.acct_card.accessibleName()
            shown = window.acct_text.text()
        self.assertTrue(name)
        self.assertEqual(name, shown)


class CardKeyboardTests(unittest.TestCase):
    """The catalogue's cards open from the keyboard, as they do on a click."""

    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def setUp(self):
        environ = mock.patch.dict(os.environ, {"BOL_CONTROLLER": "0"})
        environ.start()
        self.addCleanup(environ.stop)

    def _tab_until(self, window, kind, presses=60):
        for _ in range(presses):
            QTest.keyClick(QApplication.focusWidget() or window, Qt.Key_Tab)
            QCoreApplication.processEvents()
            if isinstance(QApplication.focusWidget(), kind):
                return QApplication.focusWidget()
        return None

    def test_tab_reaches_the_tab_of_the_page_shown(self):
        """The header's one Tab stop stayed on the tab last focused: with
        Add-ons & Maps open, Tab reached "Play"."""
        from bol.mc_style import McHeaderTab  # noqa: PLC0415
        with headless_window() as window:
            window.resize(1280, 800)
            window.show()
            window.activateWindow()
            window.open_content()
            QCoreApplication.processEvents()
            window.content_page.setFocus(Qt.TabFocusReason)
            reached = self._tab_until(window, McHeaderTab, presses=120)
            self.assertIs(reached, window.rail_buttons["content"])

    def test_tab_reaches_an_add_on_and_enter_opens_it(self):
        """Tab went from "Extensions" to the list's scroll bar, then to
        "Load more": no add-on could be opened without a mouse."""
        from bol import catalog, gui_content  # noqa: PLC0415
        items = [{"slug": f"pack-{n}", "title": f"Pack {n}", "summary": "s",
                  "image": "", "author": "Someone", "downloads": 10,
                  "rating": 4.0, "kind": "addons", "tags": [],
                  "updated": "", "url": f"https://mcpedl.com/pack-{n}/"}
                 for n in range(3)]
        found = {"items": items, "page": 1, "pages": 1, "total": 3}
        with headless_window() as window, \
                mock.patch.object(catalog, "search", return_value=found), \
                mock.patch.object(catalog, "library", return_value=[]):
            window.resize(1280, 800)
            window.show()
            window.activateWindow()
            window.open_content()
            page = window.content_page
            for _ in range(200):
                QCoreApplication.processEvents()
                if len(page._cards) == 3:
                    break
            page.setFocus(Qt.TabFocusReason)
            card = self._tab_until(window, gui_content.ContentCard)
            self.assertIsNotNone(card)
            self.assertEqual(card.accessibleName(), "Pack 0")
            with mock.patch.object(page, "open_details") as opened:
                QTest.keyClick(card, Qt.Key_Return)
            opened.assert_called_once_with(card.item)

    def _mods_page(self, stack, count=3):
        from pathlib import Path  # noqa: PLC0415

        from bol import gui_mods, mods  # noqa: PLC0415
        catalogue = [{"id": f"github.com/Someone/Mod{n}", "name": f"Mod {n}",
                      "owner": "Someone", "description": "d", "tags": [],
                      "gameVersions": ["1.26.60"], "stars": 100 - n}
                     for n in range(count)]
        state = {"game_dir": Path("/games/release/1.26.60.5"),
                 "game_version": "1.26.60.5", "supported": True,
                 "levilamina_versions": ["26.60.6"], "levilamina": None,
                 "levilamina_latest": "26.60.6", "enabled": True,
                 "error": None}
        build = {"edition": "release", "version": "1.26.60.5",
                 "path": "/games/release/1.26.60.5", "playable": True,
                 "in_use": True}
        for patch in (
                mock.patch.object(gui_mods, "installed_builds",
                                  return_value=[build]),
                mock.patch.object(mods, "catalogue",
                                  lambda refresh=False: catalogue),
                mock.patch.object(mods, "describe", lambda d: dict(state)),
                mock.patch.object(mods, "installed", lambda d: []),
                mock.patch.object(mods, "packages", lambda d: {}),
                mock.patch.object(mods, "supported_builds",
                                  lambda refresh=False: ["1.26.60.05"]),
                mock.patch.object(mods, "logo", lambda url: None)):
            stack.enter_context(patch)
        window = stack.enter_context(headless_window())
        window.resize(1280, 800)
        window.show()
        window.activateWindow()
        window.open_mods()
        page = window.mods_page
        for _ in range(400):
            QCoreApplication.processEvents()
            if len(page.findChildren(gui_mods.ModCard)) >= count:
                break
        page.setFocus(Qt.TabFocusReason)
        return window, page

    def test_tab_reaches_a_mod_and_space_opens_it(self):
        import contextlib  # noqa: PLC0415

        from bol import gui_mods  # noqa: PLC0415
        with contextlib.ExitStack() as stack:
            window, page = self._mods_page(stack)
            card = self._tab_until(window, gui_mods.ModCard)
            self.assertIsNotNone(card)
            self.assertTrue(card.accessibleName().startswith("Mod "))
            with mock.patch.object(page, "open_details") as opened:
                QTest.keyClick(card, Qt.Key_Space)
            opened.assert_called_once_with(card.mod)

    def test_a_list_of_mods_is_one_tab_stop_with_arrows_inside(self):
        """Each card was its own Tab stop: past 171 mods to reach the
        rail. The list is now one stop, and the arrow keys go from card to
        card."""
        import contextlib  # noqa: PLC0415

        from bol import gui_mods  # noqa: PLC0415
        with contextlib.ExitStack() as stack:
            window, page = self._mods_page(stack, count=6)
            first = self._tab_until(window, gui_mods.ModCard)
            self.assertIsNotNone(first)
            QTest.keyClick(first, Qt.Key_Tab)
            QCoreApplication.processEvents()
            self.assertNotIsInstance(QApplication.focusWidget(),
                                     gui_mods.ModCard)
            first.setFocus(Qt.TabFocusReason)
            QTest.keyClick(first, Qt.Key_Right)
            QCoreApplication.processEvents()
            beside = QApplication.focusWidget()
            self.assertIsInstance(beside, gui_mods.ModCard)
            self.assertIsNot(beside, first)
            QTest.keyClick(beside, Qt.Key_Down)
            QCoreApplication.processEvents()
            below = QApplication.focusWidget()
            self.assertIsInstance(below, gui_mods.ModCard)
            self.assertGreater(below.mapTo(window, below.rect().topLeft()).y(),
                               beside.mapTo(window, beside.rect().topLeft()).y())
            stops = [card for card in page._cards
                     if card.focusPolicy() & Qt.TabFocus]
            self.assertEqual(stops, [below])


class DialogFirstFocusTests(unittest.TestCase):
    """A dialog opens on something to do, not on its ✕."""

    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def setUp(self):
        environ = mock.patch.dict(os.environ, {"BOL_CONTROLLER": "0"})
        environ.start()
        self.addCleanup(environ.stop)

    def _first_focus(self, window, dialog):
        dialog.show()
        dialog.activateWindow()
        for _ in range(10):
            QCoreApplication.processEvents()
        focused = QApplication.focusWidget()
        dialog.hide()
        dialog.deleteLater()
        QCoreApplication.processEvents()
        return focused

    def test_new_installation_and_report_open_on_a_control(self):
        """Both opened with the title bar's ✕ in focus: Enter or Space
        closed them, and Tab started from the corner."""
        from PySide6.QtWidgets import QLineEdit  # noqa: PLC0415

        from bol import gui_installations, gui_report  # noqa: PLC0415
        from bol.mc_style import _OreTitleCloseButton  # noqa: PLC0415
        with headless_window() as window:
            window.show()
            new = self._first_focus(
                window, gui_installations.NewInstallationDialog(window))
            report = self._first_focus(
                window, gui_report.ReportDialog(window))
        self.assertIsNotNone(new)
        self.assertNotIsInstance(new, _OreTitleCloseButton)
        self.assertIsInstance(report, QLineEdit)

    def test_a_question_still_opens_on_its_default_answer(self):
        from PySide6.QtWidgets import QMessageBox  # noqa: PLC0415

        from bol import mc_style  # noqa: PLC0415
        with headless_window() as window:
            window.show()
            box = mc_style.OreMessageBox(window)
            box.setText("Delete?")
            box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
            box.setDefaultButton(QMessageBox.No)
            default = box._std_btns[QMessageBox.No]
            self.assertIs(self._first_focus(window, box), default)


class DropdownLabelTests(unittest.TestCase):
    """A screen reader says what each dropdown is for."""

    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def setUp(self):
        environ = mock.patch.dict(os.environ, {"BOL_CONTROLLER": "0"})
        environ.start()
        self.addCleanup(environ.stop)

    def test_every_dropdown_has_a_label_or_a_tip(self):
        """On Linux Qt names a dropdown by the item it shows; what it is
        for comes only from a label tied to it. None of the eleven on Add-ons
        & Maps, Mods and Settings had one: Orca read "Stable, combo box"."""
        from PySide6.QtGui import QAccessible  # noqa: PLC0415
        from PySide6.QtWidgets import QComboBox  # noqa: PLC0415
        unlabelled = []
        with headless_window() as window:
            window.resize(1280, 800)
            window.show()
            for opener in (window.open_content, window.open_mods,
                           window.open_settings):
                opener()
                for _ in range(20):
                    QCoreApplication.processEvents()
            combos = window.findChildren(QComboBox)
            for combo in combos:
                face = QAccessible.queryAccessibleInterface(combo)
                labels = [other.text(QAccessible.Name)
                          for other, relation in face.relations()
                          if relation & QAccessible.Label]
                if not any(labels) and not face.text(
                        QAccessible.Description):
                    unlabelled.append(combo.itemText(0))
        self.assertGreaterEqual(len(combos), 8)
        self.assertEqual(unlabelled, [])


if __name__ == "__main__":
    unittest.main()
