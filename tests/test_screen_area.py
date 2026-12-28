"""Asking a window for its screen must not cost Qt that screen.

QWidget.screen() makes the screen a child of the widget for PySide. Two
widgets that had both asked, then went in the same garbage collection, took
the screen with them: the next window crashed the launcher, and the test
suite with it.
"""
# SPDX-License-Identifier: MIT

import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

from PySide6.QtWidgets import QWidget

from bol import mc_style
from tests.guiharness import qt_app

_ROOT = Path(__file__).resolve().parent.parent

# In a process of its own: a crash would end the whole suite.
_TWO_WINDOWS_GO_TOGETHER = """
import gc
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow
from bol import mc_style

class Dialog(QDialog):
    def __init__(self):
        super().__init__()
        self.itself = self      # only the garbage collector frees it

app = QApplication([])
for _ in range(3):
    first, second = Dialog(), Dialog()
    mc_style.screen_area(first)
    mc_style.screen_rate(second)
    del first, second
    gc.collect()
    window = QMainWindow()
    window.show()
    assert not mc_style.screen_area(window).isEmpty()
print("still there")
"""


class ScreenAreaTests(unittest.TestCase):

    def test_the_screen_outlives_the_windows_that_asked_for_it(self):
        run = subprocess.run(
            [sys.executable, "-c", _TWO_WINDOWS_GO_TOGETHER], cwd=_ROOT,
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
            capture_output=True, text=True, timeout=60)
        self.assertEqual((run.returncode, run.stdout.strip()),
                         (0, "still there"), run.stderr)

    def test_it_is_what_the_screen_has(self):
        app = qt_app()
        window = QWidget()
        self.addCleanup(window.deleteLater)
        screen = app.primaryScreen()
        area, rate = screen.availableGeometry(), screen.refreshRate()
        del screen
        for _ in range(3):
            self.assertEqual(mc_style.screen_area(window), area)
            self.assertEqual(mc_style.screen_rate(window), rate)

    def test_nothing_else_asks_a_widget_for_its_screen(self):
        asks = []
        for path in sorted((_ROOT / "bol").glob("*.py")):
            if path.name == "x11.py":       # python-xlib's, not Qt's
                continue
            for number, line in enumerate(
                    path.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"\.screen\(\)", line) and "``" not in line:
                    asks.append(f"{path.name}:{number}: {line.strip()}")
        self.assertEqual(len(asks), 1, asks)
        self.assertIn("screen = widget.screen()", asks[0])


if __name__ == "__main__":
    unittest.main()
