"""The window in Arabic, which reads right to left: what stays left to
right in it."""
# SPDX-License-Identifier: MIT

import os
import unittest
from unittest import mock

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QPainter, QTextLayout, QTextOption  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from bol import i18n, mc_style  # noqa: E402
from tests.guiharness import headless_window, qt_app  # noqa: E402

pytestmark = pytest.mark.gui


class _Recording(QPainter):
    """A painter that notes every text it draws, with its direction."""

    drawn = []

    def drawText(self, *args):
        if args and isinstance(args[-1], str):
            _Recording.drawn.append((args[-1], self.layoutDirection(),
                                     self.font()))
        return super().drawText(*args)


def _drawn_by(widget):
    _Recording.drawn = []
    with mock.patch.object(mc_style, "QPainter", _Recording):
        widget.grab()
    return list(_Recording.drawn)


def _left_to_right(text, direction, font, first, last):
    """Whether, as drawn, character ``first`` of ``text`` shows left of
    character ``last``."""
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setTextDirection(direction)
    layout.setTextOption(option)
    layout.beginLayout()
    line = layout.createLine()
    layout.endLayout()
    return line.cursorToX(first)[0] < line.cursorToX(last)[0]


class LatinCaptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def setUp(self):
        # The window in Arabic sets the whole application right to left, as
        # it does for a player.
        environ = mock.patch.dict(os.environ, {"BOL_LANG": "ar"})
        environ.start()
        self.addCleanup(environ.stop)
        self.addCleanup(i18n.set_language, "en")
        self.addCleanup(QApplication.setLayoutDirection, Qt.LeftToRight)

    def test_the_rail_keeps_the_colon_after_minecraft(self):
        """Drawn right to left as it was, the caption over each edition
        read ":MINECRAFT"."""
        with headless_window() as window:
            tile = window.rail_edition_buttons["release"]
            drawn = _drawn_by(tile)
        caption = [(text, direction, font) for text, direction, font in drawn
                   if "MINECRAFT:" in text]
        self.assertTrue(caption, drawn)
        for text, direction, font in caption:
            start = text.index("MINECRAFT:")
            self.assertEqual(direction, Qt.RightToLeft)
            self.assertTrue(_left_to_right(text, direction, font,
                                           start, start + 9), repr(text))

    def test_the_splash_keeps_its_exclamation_mark_at_its_end(self):
        """It read "!Open source vibes" in Arabic."""
        with headless_window() as window:
            stage = window.hero_stage
            stage.set_splash("Open source vibes!")
            drawn = _drawn_by(stage)
        splash = [(text, direction, font) for text, direction, font in drawn
                  if "Open source vibes!" in text]
        self.assertTrue(splash, [t for t, _d, _f in drawn])
        for text, direction, font in splash:
            start = text.index("Open source vibes!")
            self.assertTrue(_left_to_right(text, direction, font,
                                           start, start + 17), repr(text))

    def test_an_arabic_splash_still_reads_right_to_left(self):
        with headless_window() as window:
            stage = window.hero_stage
            stage.set_splash("مرحبًا!")
            drawn = _drawn_by(stage)
        self.assertIn("مرحبًا!", [text for text, _d, _f in drawn])


if __name__ == "__main__":
    unittest.main()
