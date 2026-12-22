"""The launcher's menus stay on the field they open from (#544).

A Popup is a top-level window: nothing moves it when the window below it is
resized, and on Wayland its position is relative to that window while the
screen's area is not.
"""
# SPDX-License-Identifier: MIT

import unittest
from unittest import mock

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from bol import gui
from tests.guiharness import headless_window, qt_app


class _Screen:
    def __init__(self, *area):
        self.area = QRect(*area)

    def availableGeometry(self):
        return self.area


class _Anchored:
    """A window with a button at the foot of a nested bar, as PLAY's bar is."""

    def __init__(self):
        self.window = QWidget()
        self.window.setGeometry(100, 100, 600, 400)
        column = QVBoxLayout(self.window)
        column.addStretch(1)
        self.bar = QWidget()
        row = QHBoxLayout(self.bar)
        self.anchor = QPushButton("anchor")
        row.addWidget(self.anchor)
        row.addStretch(1)
        column.addWidget(self.bar)
        self.window.show()
        QApplication.processEvents()
        self.popup = gui.Popup(self.window, width=120, height=80)

    def close(self):
        self.popup.close()
        self.window.close()
        self.window.deleteLater()
        QApplication.processEvents()


class PopupAnchorTests(unittest.TestCase):
    def setUp(self):
        qt_app()
        self.made = _Anchored()
        self.addCleanup(self.made.close)
        area = mock.patch.object(gui.QWidget, "screen",
                                 return_value=_Screen(0, 0, 4000, 3000))
        area.start()
        self.addCleanup(area.stop)

    def _top_left(self):
        return self.made.anchor.mapToGlobal(QPoint(0, 0))

    def test_follows_an_anchor_its_window_s_layout_moves(self):
        made = self.made
        made.popup.show_above(made.anchor, gap=1)
        before = self._top_left()
        made.window.resize(600, 700)
        QApplication.processEvents()
        after = self._top_left()
        self.assertGreater(after.y(), before.y())
        self.assertEqual(made.popup.pos(), after - QPoint(0, 80 + 1))

    def test_follows_the_window_when_it_moves(self):
        made = self.made
        made.popup.show_below(made.anchor)
        made.window.move(300, 250)
        QApplication.processEvents()
        self.assertEqual(made.popup.pos(),
                         self._top_left() + QPoint(0, made.anchor.height()))

    def test_a_closed_popup_no_longer_follows(self):
        made = self.made
        made.popup.show_below(made.anchor)
        made.popup.close()
        where = made.popup.pos()
        made.window.move(300, 250)
        QApplication.processEvents()
        self.assertEqual(made.popup.pos(), where)

    def _asked_for(self, screen):
        """Where show_below() puts the popup. The offscreen platform then adds
        a frame of its own to a window it shows for the first time."""
        made = self.made
        with mock.patch.object(gui.QWidget, "screen", return_value=screen), \
                mock.patch.object(made.popup, "move") as move:
            made.popup.show_below(made.anchor)
        made.popup.close()
        return move.call_args.args[0]

    def test_stays_on_the_screen(self):
        self.assertEqual(self._asked_for(_Screen(0, 0, 200, 200)),
                         QPoint(200 - 120, 200 - 80))

    def test_wayland_leaves_the_place_to_the_compositor(self):
        app = QApplication.instance()
        below = self._top_left() + QPoint(0, self.made.anchor.height())
        for name in ("wayland", "wayland-egl"):
            with self.subTest(name), mock.patch.object(
                    type(app), "platformName", return_value=name):
                self.assertEqual(
                    self._asked_for(_Screen(1920, 40, 1920, 1000)), below)


class LauncherMenuAnchorTests(unittest.TestCase):
    def test_the_play_bar_and_account_menus_follow_a_resize(self):
        with headless_window() as window:
            window.resize(1225, 760)
            window.show()
            QApplication.processEvents()
            opened = (
                (window.profile_popup, window.prof_card,
                 window.open_profile_menu, "above"),
                (window.accounts_menu, window.acct_card,
                 window.open_accounts_menu, "below"),
            )
            with mock.patch.object(gui.QWidget, "screen",
                                   return_value=_Screen(0, 0, 8000, 8000)):
                window.move(500, 1000)
                for popup, anchor, open_menu, side in opened:
                    with self.subTest(side):
                        window.resize(1225, 760)
                        QApplication.processEvents()
                        open_menu()
                        window.resize(1500, 960)
                        QApplication.processEvents()
                        top = anchor.mapToGlobal(QPoint(0, 0))
                        self.assertEqual(popup.x(), top.x())
                        if side == "above":
                            self.assertEqual(popup.y() + popup.height() + 1,
                                             top.y())
                        else:
                            self.assertEqual(popup.y(),
                                             top.y() + anchor.height())
                        popup.close()


if __name__ == "__main__":
    unittest.main()
