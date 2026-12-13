"""The rows of the Installations page: what they say about each build and
what they offer to do with it."""
# SPDX-License-Identifier: MIT

import unittest
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QLabel, QPushButton  # noqa: E402

from bol import gui  # noqa: E402
from tests.guiharness import headless_window, qt_app  # noqa: E402

pytestmark = pytest.mark.gui


def _build(version, **facts):
    build = {"edition": "release", "name": "Minecraft for Windows",
             "version": version, "size": 3 << 30, "managed": True,
             "legacy": False, "playable": True, "in_use": False,
             "path": Path("/games/release") / version}
    build.update(facts)
    return build


def _rows(page):
    layout = page.rows_layout
    return [layout.itemAt(i).widget() for i in range(layout.count())]


def _row_facts(row):
    """The row's line under its title, and the texts of its buttons."""
    labels = [label.text() for label in row.findChildren(QLabel)]
    buttons = {button.text() for button in row.findChildren(QPushButton)}
    return labels, buttons


class BuildRowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def test_the_players_own_folder_is_not_offered_for_removal(self):
        """Remove was there, its confirmation said it would delete the
        folder, and then the launcher refused to."""
        own = _build("1.26.30.2", managed=False,
                     path=Path("/home/player/Bedrock/1.26.30.2"))
        with headless_window() as window:
            page = window.installations_page
            page.set_builds([_build("1.26.60.5"), own], "")
            (_, downloaded), (labels, mine) = map(_row_facts, _rows(page))
        self.assertIn(gui.tr("Remove"), downloaded)
        self.assertNotIn(gui.tr("Remove"), mine)
        self.assertIn(gui.tr("Folder"), mine)
        self.assertTrue(any(
            "your own folder: the launcher does not remove it" in text
            for text in labels), labels)

    def test_a_row_says_what_the_old_versions_tab_said(self):
        """In use, incomplete, or from before the move to the Store: the
        notes the page lost when it replaced the old Versions tab."""
        builds = [_build("1.26.60.5", in_use=True),
                  _build("1.26.50.1", playable=False),
                  _build("1.21.51.2", edition=None, legacy=True,
                         path=Path("/games/1.21.51.2"))]
        with headless_window() as window:
            page = window.installations_page
            page.set_builds(builds, "")
            lines = [" | ".join(_row_facts(row)[0]) for row in _rows(page)]
        in_use, incomplete, legacy = lines
        self.assertIn("in use", in_use)
        self.assertNotIn("incomplete", in_use)
        self.assertIn("incomplete: PLAY downloads it again", incomplete)
        self.assertIn("installed before the move to the Microsoft Store",
                      legacy)
        self.assertNotIn("your own folder", legacy)
        # The facts come before the path, which gives way first.
        self.assertLess(legacy.index("installed before"),
                        legacy.index("/games/1.21.51.2"))


if __name__ == "__main__":
    unittest.main()
