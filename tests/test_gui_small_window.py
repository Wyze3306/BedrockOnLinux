"""The launcher window on a small screen.

Half of a 1920 px screen is 960 px wide, and a 1920 x 1080 screen at 200 %
is 960 x 540 to the window. The window has to fit there in every language,
and stay exactly as it was wherever it already fitted.
"""
# SPDX-License-Identifier: MIT

import time
import unittest

from PySide6.QtCore import QCoreApplication, QPoint, QRect
from PySide6.QtWidgets import QWidget

from tests.guiharness import headless_window, qt_app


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


if __name__ == "__main__":
    unittest.main()
