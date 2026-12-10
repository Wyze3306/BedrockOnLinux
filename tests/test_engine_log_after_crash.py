"""The launch after an unlogged crash records the engine log once."""
# SPDX-License-Identifier: MIT

import unittest
from unittest import mock

from bol import launch

CRASH = ("Minecraft itself crashed with a memory access violation (unhandled "
         "page fault) — the launcher, the Wine prefix and the GPU driver are "
         "not the failing component.")


class EngineLogAfterCrashTests(unittest.TestCase):
    def setUp(self):
        self.settings = {}
        patches = (
            mock.patch.object(launch, "load_settings",
                              side_effect=lambda: dict(self.settings)),
            mock.patch.object(launch, "save_settings",
                              side_effect=self._save),
            mock.patch.object(launch, "info"),
        )
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def _save(self, settings):
        self.settings = dict(settings)

    def test_an_unlogged_crash_arms_one_logged_launch(self):
        self.assertTrue(launch._record_engine_log_after_crash([CRASH], False))
        self.assertTrue(launch._engine_log_requested(self.settings))
        # Once: the launch after that one is back to normal.
        self.assertFalse(launch._engine_log_requested(self.settings))

    def test_a_crash_already_logged_arms_nothing(self):
        self.assertFalse(launch._record_engine_log_after_crash([CRASH], True))
        self.assertEqual(self.settings, {})

    def test_other_causes_arm_nothing(self):
        self.assertFalse(launch._record_engine_log_after_crash(
            ["Out of memory (RAM/VRAM)."], False))
        self.assertFalse(launch._engine_log_requested(self.settings))


if __name__ == "__main__":
    unittest.main()
