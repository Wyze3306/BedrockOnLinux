"""The launcher window on a small screen.

Half of a 1920 px screen is 960 px wide, and a 1920 x 1080 screen at 200 %
is 960 x 540 to the window. The window has to fit there in every language,
and stay exactly as it was wherever it already fitted.
"""
# SPDX-License-Identifier: MIT

import os
import time
import unittest
from unittest import mock

from PySide6.QtCore import QCoreApplication, QPoint, QRect
from PySide6.QtWidgets import QFrame, QWidget

from bol import catalog, i18n, mods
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
            for widget in (window.ver_field, window.prof_card,
                           window.details_btn):
                rect = _rect_in(widget, viewport)
                self.assertGreaterEqual(rect.left(), 0)
                self.assertLess(rect.right(), viewport.width())
            # PLAY stays in the middle, over neither wing.
            play = _rect_in(window.play_btn, viewport)
            self.assertLessEqual(
                abs(play.center().x() - viewport.width() // 2), 1)
            self.assertGreater(play.left(),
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
            self.assertEqual([wing.width() for wing in wings], [258, 258])
            self.assertEqual(window.ver_field.width(), 232)
            self.assertEqual(window.prof_card.width(), 204)
            self.assertEqual(window.details_btn.width(), 46)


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


if __name__ == "__main__":
    unittest.main()
