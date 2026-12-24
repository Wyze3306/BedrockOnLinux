"""The launcher window on a small screen.

Half of a 1920 px screen is 960 px wide, and a 1920 x 1080 screen at 200 %
is 960 x 540 to the window. The window has to fit there in every language,
and stay exactly as it was wherever it already fitted.
"""
# SPDX-License-Identifier: MIT

import os
import time
import types
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication, QPoint, QRect, Qt
from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QWidget

from bol import catalog, gui, i18n, mods
from tests.guiharness import headless_window, qt_app

# What a window 960 px wide leaves the pages beside the 208 px rail.
PAGE_BUDGET = 960 - 208
PAGES = ("installations", "content", "mods", "profiles", "shortcuts",
         "settings", "changelog")


def _pump(seconds=0.2):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        time.sleep(0.01)


def _rect_in(widget, ancestor):
    """`widget`'s rectangle in `ancestor`'s coordinates."""
    return QRect(widget.mapTo(ancestor, QPoint(0, 0)), widget.size())


class PlayBarTests(unittest.TestCase):
    def setUp(self):
        qt_app()

    def test_the_play_bar_fits_a_window_960_px_wide(self):
        """Its wings were 258 px each whatever the room: on a window 960 px
        wide the bar needed 828 px of the 752 it had, and the logs button
        was cut off at the window's edge."""
        with headless_window() as window:
            window.setMinimumSize(1, 1)
            window.resize(960, 640)
            window.show()
            window.go_home()
            _pump()
            viewport = window.findChild(QWidget, "PlayScroll").viewport()
            for widget in (window.ver_field, window.editor_btn,
                           window.prof_card, window.details_btn):
                rect = _rect_in(widget, viewport)
                self.assertGreaterEqual(rect.left(), 0)
                self.assertLess(rect.right(), viewport.width())
            # PLAY stays in the middle, over neither wing.
            play = _rect_in(window.play_btn, viewport)
            self.assertLessEqual(
                abs(play.center().x() - viewport.width() // 2), 1)
            self.assertGreater(play.left(),
                               _rect_in(window.editor_btn, viewport).right())
            self.assertGreater(_rect_in(window.editor_btn, viewport).left(),
                               _rect_in(window.ver_field, viewport).right())
            self.assertLess(play.right(),
                            _rect_in(window.prof_card, viewport).left())

    def test_the_play_bar_is_unchanged_where_it_has_room(self):
        with headless_window() as window:
            window.show()
            window.go_home()
            _pump()
            wings = (window.ver_field.parentWidget(),
                     window.prof_card.parentWidget())
            # A box and a button on either side of PLAY.
            self.assertEqual([wing.width() for wing in wings], [258, 258])
            self.assertEqual(window.ver_field.width(), 204)
            self.assertEqual(window.editor_btn.width(), 46)
            self.assertEqual(window.prof_card.width(), 204)
            self.assertEqual(window.details_btn.width(), 46)
            # The version has the room of the Editor's button in the games
            # that have no Editor.
            window.select_edition("education")
            _pump()
            self.assertEqual(wings[0].width(), 258)
            self.assertEqual(window.ver_field.width(), 232)


def _unreachable(*_args, **_kwargs):
    raise OSError("Network is unreachable")


def _settle(window, timeout=5.0):
    """Let what the pages started finish, so that none outlives the window."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        QCoreApplication.processEvents()
        if not any(worker is not None and worker.isRunning()
                   for worker in window._workers.values()):
            return
        time.sleep(0.01)


def _measure_pages(lang, measure):
    """`measure(page)` for every page of a window built in `lang`, the
    catalogues out of reach as without a network."""
    found = {}
    with mock.patch.dict(os.environ, {"BOL_LANG": lang}), \
            mock.patch.object(mods, "_get", side_effect=_unreachable), \
            mock.patch.object(catalog, "search", side_effect=_unreachable), \
            headless_window() as window:
        window.show()
        for name in PAGES:
            getattr(window, "open_" + name)()
            _settle(window)
            found[name] = measure(window.stack.currentWidget())
        _settle(window)
    return found


class PageWidthTests(unittest.TestCase):
    """What each page needs across, in the languages that need the most:
    Greek, French and Russian have the longest texts on these pages."""

    LANGUAGES = ("el", "fr", "ru")

    def setUp(self):
        qt_app()
        self.addCleanup(i18n.set_language, "en")

    def test_every_page_header_fits_a_window_960_px_wide(self):
        """A page's subtitle stayed on one line whatever its length: the
        Installations header needed 997 px in Greek and the Add-ons one 908,
        more than the 752 a window 960 px wide leaves beside the rail."""
        def band_width(page):
            band = page.findChild(QFrame, "ContentHeaderBand")
            return band.minimumSizeHint().width()

        for lang in self.LANGUAGES:
            for name, width in _measure_pages(lang, band_width).items():
                with self.subTest(lang=lang, page=name):
                    self.assertLessEqual(width, PAGE_BUDGET)

    def test_every_page_fits_a_window_960_px_wide(self):
        """The Mods page kept its six buttons on one row and needed 1081 px
        in French; on a narrow page they now wrap."""
        def page_width(page):
            return page.minimumSizeHint().width()

        for lang in self.LANGUAGES:
            for name, width in _measure_pages(lang, page_width).items():
                with self.subTest(lang=lang, page=name):
                    self.assertLessEqual(width, PAGE_BUDGET)


class ModsButtonsTests(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.addCleanup(i18n.set_language, "en")

    def _mods_page(self, window, tab):
        window.open_mods()
        _settle(window)
        page = window.mods_page
        page.tabs.setCurrentIndex(tab)
        _pump(0.1)
        return page

    def test_no_mods_button_is_cut_off_at_the_opening_size(self):
        """In French the Installed tab's six buttons were squeezed onto one
        row at the window's opening size, their text cut off at both ends:
        "mporter un dossier..", "vrir le dossier des m"."""
        with mock.patch.dict(os.environ, {"BOL_LANG": "fr"}), \
                mock.patch.object(mods, "_get", side_effect=_unreachable), \
                headless_window() as window:
            window.show()
            page = self._mods_page(window, 1)
            buttons = [page.import_btn, page.import_dir_btn, page.update_btn,
                       page.folder_btn, page.dll_settings_btn, page.log_btn]
            for button in buttons:
                with self.subTest(button=button.text()):
                    self.assertTrue(button.isVisible())
                    self.assertGreaterEqual(button.width(),
                                            button.sizeHint().width())
            _settle(window)

    def test_the_mods_bars_keep_one_row_where_they_have_room(self):
        with mock.patch.object(mods, "_get", side_effect=_unreachable), \
                headless_window() as window:
            window.show()
            page = self._mods_page(window, 1)
            tops = {button.y() for button in (
                page.import_btn, page.update_btn, page.folder_btn,
                page.log_btn)}
            self.assertEqual(len(tops), 1)
            # The first group from the start, the second against the end.
            self.assertEqual(page.import_btn.x(), 0)
            self.assertEqual(page.log_btn.geometry().right(),
                             page.log_btn.parentWidget().width() - 1)
            page = self._mods_page(window, 0)
            self.assertEqual(page.search.y(), page.sort.y())
            _settle(window)


def _cut_off(window):
    """The texts of the shown page drawn narrower than they are: a label
    that neither wraps nor elides, or a button, cut off mid-letter."""
    page = window.stack.currentWidget()
    found = []
    for widget in page.findChildren(QLabel) + page.findChildren(QPushButton):
        if not widget.isVisibleTo(window) or not widget.text() \
                or widget.visibleRegion().isEmpty():
            continue
        if isinstance(widget, QLabel):
            if widget.wordWrap() or widget.textFormat() == Qt.RichText:
                continue
            shown = getattr(widget, "shown_text", widget.text)()
            need = widget.fontMetrics().horizontalAdvance(shown)
            room = widget.contentsRect().width()
        elif type(widget).paintEvent is not QPushButton.paintEvent:
            continue                    # drawn its own way: an icon
        else:
            need, room = widget.sizeHint().width(), widget.width()
        if need > room + 1:
            found.append(f"{widget.text()!r}: {need} px in {room}")
    return found


class CutOffTextTests(unittest.TestCase):
    """No text of a page is cut off on a window 960 px wide, in the
    languages with the longest texts."""

    PAGES = ("play", "installations", "content", "mods", "profiles",
             "shortcuts", "settings", "changelog")

    def setUp(self):
        qt_app()
        self.addCleanup(i18n.set_language, "en")

    def test_no_text_is_cut_off_on_a_window_960_px_wide(self):
        """In French the Installations page's "no build yet" line did not
        wrap and lost its end; in Greek the Play bar's profile name lost
        its last letter."""
        for lang in ("fr", "el", "de"):
            with mock.patch.dict(os.environ, {"BOL_LANG": lang}), \
                    mock.patch.object(mods, "_get", side_effect=_unreachable), \
                    mock.patch.object(catalog, "search",
                                      side_effect=_unreachable), \
                    headless_window() as window:
                window.resize(960, 640)
                window.show()
                for name in self.PAGES:
                    if name == "play":
                        window.go_home()
                    else:
                        getattr(window, "open_" + name)()
                    _settle(window)
                    _pump(0.05)
                    with self.subTest(lang=lang, page=name):
                        self.assertEqual(_cut_off(window), [])
                _settle(window)


class _Size:
    def __init__(self, width, height):
        self._size = (width, height)

    def width(self):
        return self._size[0]

    def height(self):
        return self._size[1]


def _on_screen(room, size=(1225, 660), minimum=(960, 460)):
    """A window of `size` about to open on a screen with `room` free."""
    states = []
    geometry = types.SimpleNamespace(size=lambda: _Size(*room))
    screen = types.SimpleNamespace(availableGeometry=lambda: geometry)
    window = types.SimpleNamespace(
        screen=lambda: screen,
        width=lambda: size[0], height=lambda: size[1],
        minimumSize=lambda: _Size(*minimum),
        windowState=lambda: Qt.WindowNoState,
        setWindowState=states.append)
    with mock.patch.object(gui, "single_window_session", return_value=False):
        gui.MainWindow._maximize_on_a_small_screen(window)
    return states


class SmallScreenTests(unittest.TestCase):
    def setUp(self):
        qt_app()

    def test_the_window_fits_a_1080p_screen_at_200_percent(self):
        """960 x 540 to the window: it could not be made smaller than
        1000 x 640, and PLAY was below the bottom of the screen."""
        with headless_window() as window:
            self.assertLessEqual(window.minimumWidth(), 960)
            # What GNOME's or KDE's panel and a title bar leave of 540 px.
            self.assertLessEqual(window.minimumHeight(), 466)
            window.resize(960, 466)
            window.show()
            window.go_home()
            _pump()
            self.assertEqual((window.width(), window.height()), (960, 466))
            hint = window.minimumSizeHint()
            self.assertLessEqual(hint.width(), 960)
            self.assertLessEqual(hint.height(), 466)
            for widget in (window.play_btn, window.ver_field,
                           window.prof_card, window.details_btn,
                           window.whats_new_btn, window.settings_btn):
                self.assertTrue(window.rect().contains(
                    _rect_in(widget, window)), widget)

    def test_the_editions_scroll_in_a_short_rail(self):
        with headless_window() as window:
            window.resize(960, 466)
            window.show()
            _pump()
            scroller = window.rail_editions.verticalScrollBar()
            self.assertGreater(scroller.maximum(), 0)
            window.resize(1225, 660)
            _pump()
            self.assertEqual(scroller.maximum(), 0)

    def test_the_key_art_makes_room_for_the_play_bar(self):
        """With a band under the Play bar the key art kept its 352 px, and
        on a short window the bar went below the bottom of the page."""
        with headless_window() as window:
            window.setMinimumSize(1, 1)
            window.resize(960, 466)
            window.show()
            window.go_home()
            window._set_hero_fills_page(False)
            _pump()
            viewport = window.findChild(QWidget, "PlayScroll").viewport()
            bar = window.ver_field.parentWidget().parentWidget()
            self.assertLessEqual(_rect_in(bar, viewport).bottom(),
                                 viewport.height() - 1)
            window.resize(1225, 660)
            _pump()
            self.assertEqual(window.hero_stage.height(), 352)

    def test_one_signal_tells_of_every_change_of_size(self):
        """The Play page had a scroll area of its own, with a second signal
        for its height: the one every scroll area has told of a new width
        only."""
        from bol.mc_style import OreScrollArea  # noqa: PLC0415
        area = OreScrollArea()
        area.setWidget(QWidget())
        area.resize(400, 300)
        area.show()
        _pump()
        seen = []
        area.viewport_resized.connect(seen.append)
        area.resize(400, 200)
        _pump()
        self.assertEqual(seen[-1:], [area.viewport().size()])
        area.resize(300, 200)
        _pump()
        self.assertEqual(seen[-1:], [area.viewport().size()])
        area.hide()
        with headless_window() as window:
            self.assertIs(type(window._play_scroll), OreScrollArea)

    def test_a_screen_too_small_opens_the_window_maximized(self):
        self.assertEqual(_on_screen((960, 508)), [Qt.WindowMaximized])
        self.assertEqual(_on_screen((1024, 570)), [Qt.WindowMaximized])

    def test_a_screen_with_room_keeps_the_opening_size(self):
        # 1920 x 1080 at 150 %, a GNOME panel taken.
        self.assertEqual(_on_screen((1280, 688)), [])
        self.assertEqual(_on_screen((1920, 1050)), [])
        # Smaller than the window may be: maximizing would change nothing.
        self.assertEqual(_on_screen((800, 600)), [])


if __name__ == "__main__":
    unittest.main()
