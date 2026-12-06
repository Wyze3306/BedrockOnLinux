"""The launcher picks the newest build when Minecraft is kept up to date."""
# SPDX-License-Identifier: MIT

import unittest
from unittest import mock

from bol import gui

RELEASE = {"id": "release", "name": "Minecraft", "beta": False}
PREVIEW = {"id": "preview", "name": "Minecraft Preview", "beta": True}
UWP = {"id": "uwp", "name": "Minecraft (UWP)", "beta": False}
VERSIONS = [
    {"tag": "1.26.63.1", "beta": False, "edition": RELEASE},
    {"tag": "1.26.60.5", "beta": False, "edition": RELEASE},
    {"tag": "1.26.70.22", "beta": True, "edition": PREVIEW},
    {"tag": "1.26.70.20", "beta": True, "edition": PREVIEW},
    {"tag": "1.21.51.2", "beta": False, "edition": UWP},
    {"tag": "1.20.81.1", "beta": False, "edition": UWP},
]


def _index(settings):
    with mock.patch.object(gui, "load_settings", return_value=settings):
        return gui.MainWindow._saved_version_index(VERSIONS)


class SavedVersionTests(unittest.TestCase):
    def test_the_saved_build_is_kept_by_default(self):
        self.assertEqual(_index({"mc_version": "1.26.60.5"}), 1)

    def test_kept_up_to_date_it_is_the_newest_of_that_edition(self):
        self.assertEqual(_index({"mc_version": "1.26.60.5",
                                 "auto_update_game": True}), 0)
        # Preview stays Preview: its newest, not Release's.
        self.assertEqual(_index({"mc_version": "1.26.70.20",
                                 "auto_update_game": True}), 2)

    def test_an_old_uwp_build_stays_the_one_picked(self):
        self.assertEqual(_index({"mc_version": "1.20.81.1",
                                 "mc_edition": "uwp",
                                 "auto_update_game": True}), 5)


if __name__ == "__main__":
    unittest.main()
