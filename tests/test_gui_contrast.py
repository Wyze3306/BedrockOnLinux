"""The light theme's text is read at the contrast WCAG asks for: 4.5:1."""
# SPDX-License-Identifier: MIT

import unittest

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtGui import QColor, QPalette  # noqa: E402
from PySide6.QtWidgets import QLineEdit  # noqa: E402

from bol.gui import Theme  # noqa: E402
from tests.guiharness import headless_window, qt_app  # noqa: E402

pytestmark = pytest.mark.gui

EDITIONS = ("release", "preview", "java", "dungeons", "dungeons2",
            "legends", "education", "uwp")


def _luminance(hexv):
    def channel(value):
        value /= 255.0
        return (value / 12.92 if value <= 0.03928
                else ((value + 0.055) / 1.055) ** 2.4)
    colour = QColor(hexv)
    return (0.2126 * channel(colour.red()) + 0.7152 * channel(colour.green())
            + 0.0722 * channel(colour.blue()))


def _contrast(a, b):
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


class LightThemeContrastTests(unittest.TestCase):
    def _themes(self):
        for edition in EDITIONS:
            yield edition, Theme(dark=False, edition=edition)
        for custom in ("#ffd700", "#3c8527", "#00ffff", "#ff69b4"):
            yield custom, Theme(dark=False, custom_accent=custom)

    def test_every_text_colour_reads_on_every_surface(self):
        """Muted text (the pages' subtitles, the cards' authors, the
        launcher's version) read at 3.3:1 to 4.35:1; gold ("made for …",
        the status line while signing in) at 2.2:1 to 2.9:1; red, green
        and the editions' accents short of 4.5:1 as well."""
        short = []
        for label, theme in self._themes():
            surfaces = {"bg": theme.bg, "card": theme.card,
                        "card2": theme.card2, "rail": theme.rail_bg,
                        "header": theme.header_bg, "bar": theme.bar_bg,
                        "bar box": theme.bar_box}
            texts = {"fg": theme.fg, "sub": theme.sub, "muted": theme.muted,
                     "green": theme.green, "gold": theme.gold,
                     "red": theme.red, "accent": theme.accent}
            for text_name, text in texts.items():
                for surface_name, surface in surfaces.items():
                    ratio = _contrast(text, surface)
                    if ratio < 4.5:
                        short.append((label, text_name, text, surface_name,
                                      round(ratio, 2)))
            for tint_text, tint in ((theme.accent, theme.accent_dim),
                                    (theme.green, theme.green_dim),
                                    (theme.gold, theme.gold_dim)):
                ratio = _contrast(tint_text, tint)
                if ratio < 4.5:
                    short.append((label, "badge", tint_text, tint,
                                  round(ratio, 2)))
            for fill in (theme.accent, theme.green, theme.red, theme.gold):
                ratio = _contrast("#ffffff", fill)
                if ratio < 4.5:
                    short.append((label, "white on", fill, "",
                                  round(ratio, 2)))
        self.assertEqual(short, [])

    def test_the_dark_theme_keeps_its_fills(self):
        """Buttons keep the game's own green, gold and red."""
        theme = Theme(dark=True)
        self.assertEqual((theme.green, theme.gold, theme.red, theme.accent),
                         ("#3c8527", "#e3a832", "#d64237", "#3c8527"))


class DarkThemeContrastTests(unittest.TestCase):
    def test_every_text_colour_reads_on_every_surface(self):
        """Muted text read at 3.3:1 on the rail and 3.8:1 on a card ("by
        LiteLDev", "Default official art", "v3.0.2"), and the green of
        "This window" at 3.1:1 on its badge."""
        short = []
        themes = [(edition, Theme(dark=True, edition=edition))
                  for edition in EDITIONS]
        themes += [(custom, Theme(dark=True, custom_accent=custom))
                   for custom in ("#0000ff", "#3c8527", "#800000")]
        for label, theme in themes:
            surfaces = {"bg": theme.bg, "card": theme.card,
                        "card2": theme.card2, "rail": theme.rail_bg,
                        "header": theme.header_bg, "bar": theme.bar_bg,
                        "bar box": theme.bar_box}
            # What the theme writes text in: its ink, where it has one.
            green = getattr(theme, "green_ink", theme.green)
            red = getattr(theme, "red_ink", theme.red)
            accent = getattr(theme, "accent_ink", theme.accent)
            texts = {"fg": theme.fg, "sub": theme.sub, "muted": theme.muted,
                     "green": green, "gold": theme.gold, "red": red,
                     "accent": accent}
            for text_name, text in texts.items():
                for surface_name, surface in surfaces.items():
                    ratio = _contrast(text, surface)
                    if ratio < 4.5:
                        short.append((label, text_name, text, surface_name,
                                      round(ratio, 2)))
            for tint_text, tint in ((accent, theme.accent_dim),
                                    (green, theme.green_dim),
                                    (theme.gold, theme.gold_dim)):
                ratio = _contrast(tint_text, tint)
                if ratio < 4.5:
                    short.append((label, "badge", tint_text, tint,
                                  round(ratio, 2)))
        self.assertEqual(short, [])


class PlaceholderContrastTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def test_a_search_box_says_what_it_is_for_legibly(self):
        """The placeholder was the text's colour at half strength: 3.2:1 on
        its box in the light theme, "Search for mods…" and the like."""
        with headless_window(light_theme=True) as window:
            window.open_mods()
            QCoreApplication.processEvents()
            boxes = [box for box in window.mods_page.findChildren(QLineEdit)
                     if box.placeholderText()]
            ground = QColor(window.theme.card2)
            colours = set()
            for box in boxes:
                # Drawn at its alpha over the box: what the eye gets.
                colour = box.palette().color(QPalette.PlaceholderText)
                alpha = colour.alphaF()
                colours.add(QColor(
                    round(colour.red() * alpha + ground.red() * (1 - alpha)),
                    round(colour.green() * alpha
                          + ground.green() * (1 - alpha)),
                    round(colour.blue() * alpha
                          + ground.blue() * (1 - alpha))).name())
            ground = ground.name()
        self.assertTrue(boxes)
        self.assertTrue(all(_contrast(colour, ground) >= 4.5
                            for colour in colours), colours)


if __name__ == "__main__":
    unittest.main()
