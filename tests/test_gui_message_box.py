"""A message box shows the whole of its text.

adjustSize() measured the height a long text needs at the width the box
would like, wider than its 580 px at most; the box then got narrower, the
text wrapped onto more lines than were measured, and the last ones were
cut off.
"""
# SPDX-License-Identifier: MIT

import unittest

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMessageBox, QWidget

from bol import mc_style
from tests.guiharness import qt_app

_LONG = "Minecraft could not be started: the game engine is not set up yet. " \
    * 15


class MessageBoxHeightTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        qt_app()

    def _shown(self, parent):
        box = mc_style.OreMessageBox(parent, QMessageBox.Warning, "Sign-in",
                                     _LONG)
        self.addCleanup(box.deleteLater)
        QTimer.singleShot(0, box.accept)
        box.exec()
        return box

    def _assert_the_whole_text_fits(self, box):
        if box.sizeHint().width() <= box.width():
            self.skipTest("this font wraps the text within the width the "
                          "box may take: nothing is cut off to begin with")
        self.assertGreaterEqual(
            box.height(), box.layout().totalHeightForWidth(box.width()))

    def test_a_long_text_is_not_cut_off(self):
        window = QWidget()
        self.addCleanup(window.deleteLater)
        window.resize(1000, 700)
        window.show()
        self._assert_the_whole_text_fits(self._shown(window))

    def test_nor_with_no_window_to_centre_it_on(self):
        self._assert_the_whole_text_fits(self._shown(None))
