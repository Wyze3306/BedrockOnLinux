"""Settings ▸ Advanced: the ARM engine choice (#250, #455)."""
# SPDX-License-Identifier: MIT

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import config, engine_arch, gui
from tests.guiharness import headless_window, qt_app


class EngineChoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_app()

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        patcher = mock.patch.object(config, "DATA", self.data)
        patcher.start()
        self.addCleanup(patcher.stop)
        # No Wine prefix made yet, unless a test says otherwise (#442).
        maker = mock.patch.object(engine_arch, "prefix_maker",
                                  return_value=None)
        self.prefix_maker = maker.start()
        self.addCleanup(maker.stop)

    def _choices(self, window):
        combo = window.engine_arch_combo
        return [combo.itemData(i) for i in range(combo.count())]

    def test_hidden_where_it_is_not_offered(self):
        with mock.patch.object(engine_arch, "offered", return_value=False), \
                headless_window() as window:
            _ = window.settings_page   # the settings tabs build lazily
            self.assertIsNone(getattr(window, "engine_arch_combo", None))

    def test_automatic_is_the_arm_engine_where_it_can_run(self):
        with mock.patch.object(engine_arch, "offered", return_value=True), \
                mock.patch.object(engine_arch, "problem", return_value=None), \
                headless_window() as window:
            _ = window.settings_page
            combo = window.engine_arch_combo
            self.assertEqual(self._choices(window),
                             [engine_arch.AUTO, engine_arch.ARM64EC,
                              engine_arch.X86_64])
            self.assertEqual(combo.currentData(), engine_arch.AUTO)
            self.assertIn("ARM engine", combo.currentText())
            self.assertTrue(window.engine_arch_note.isHidden())

    def test_a_prefix_the_x86_engine_made_keeps_it_on_automatic(self):
        self.prefix_maker.return_value = engine_arch.X86_64
        with mock.patch.object(engine_arch, "offered", return_value=True), \
                mock.patch.object(engine_arch, "problem", return_value=None), \
                headless_window() as window:
            _ = window.settings_page
            combo = window.engine_arch_combo
            self.assertEqual(combo.currentData(), engine_arch.AUTO)
            self.assertEqual(combo.currentText(), "Automatic — x86-64 engine")
            self.assertTrue(combo.model().item(1).isEnabled())

    def test_the_choice_is_saved_and_automatic_saves_nothing(self):
        with mock.patch.object(engine_arch, "offered", return_value=True), \
                mock.patch.object(engine_arch, "problem", return_value=None), \
                headless_window() as window, \
                mock.patch.object(gui, "save_settings") as save:
            _ = window.settings_page
            combo = window.engine_arch_combo
            combo.setCurrentIndex(combo.findData(engine_arch.X86_64))
            self.assertEqual(save.call_args.args[0][engine_arch.SETTING],
                             engine_arch.X86_64)
            combo.setCurrentIndex(combo.findData(engine_arch.ARM64EC))
            self.assertEqual(save.call_args.args[0][engine_arch.SETTING],
                             engine_arch.ARM64EC)
            combo.setCurrentIndex(combo.findData(engine_arch.AUTO))
            self.assertNotIn(engine_arch.SETTING, save.call_args.args[0])

    def test_the_arm_engine_cannot_be_chosen_where_it_cannot_run(self):
        with mock.patch.object(engine_arch, "offered", return_value=True), \
                mock.patch.object(engine_arch, "problem",
                                  return_value="needs glibc 2.41"), \
                headless_window() as window:
            _ = window.settings_page
            combo = window.engine_arch_combo
            self.assertFalse(combo.model().item(1).isEnabled())
            self.assertIn("x86-64", combo.currentText())

    def test_one_already_chosen_stays_and_can_be_left(self):
        with mock.patch.object(engine_arch, "offered", return_value=True), \
                mock.patch.object(engine_arch, "problem",
                                  return_value="needs glibc 2.41"), \
                headless_window(engine_arch="arm64ec") as window:
            _ = window.settings_page
            combo = window.engine_arch_combo
            self.assertEqual(combo.currentData(), engine_arch.ARM64EC)
            self.assertTrue(combo.model().item(1).isEnabled())
            self.assertTrue(combo.model().item(2).isEnabled())

    def test_a_failed_arm_engine_is_named_and_can_be_tried_again(self):
        with mock.patch.object(config, "WINEGDK_ARM64_BUILD_REV",
                               "arm64ec-native2"), \
                mock.patch.object(engine_arch, "offered", return_value=True), \
                mock.patch.object(engine_arch, "host_supports_arm64ec",
                                  return_value=True), \
                mock.patch.object(engine_arch.hostarch, "machine",
                                  return_value="aarch64"), \
                mock.patch.object(engine_arch.hostarch, "page_size",
                                  return_value=4096), \
                mock.patch.object(engine_arch, "host_glibc",
                                  return_value=(2, 41)):
            engine_arch.remember_arm_failure(
                "arm64ec-native2", "wineboot exited with status 1.")
            with headless_window() as window:
                _ = window.settings_page
                combo = window.engine_arch_combo
                self.assertIn("x86-64", combo.currentText())
                note = window.engine_arch_note
                self.assertFalse(note.isHidden())
                self.assertIn("could not create the Wine prefix",
                              note.text())
                self.assertFalse(window.engine_arch_retry_btn.isHidden())
                self.prefix_maker.return_value = engine_arch.X86_64
                with mock.patch.object(gui, "save_settings") as save:
                    window.engine_arch_retry_btn.click()
                self.assertIsNone(engine_arch.arm_failure())
                # Trying it again chooses it: Automatic keeps the x86-64
                # engine that made the prefix in the meantime.
                self.assertEqual(combo.currentData(), engine_arch.ARM64EC)
                self.assertEqual(save.call_args.args[0][engine_arch.SETTING],
                                 engine_arch.ARM64EC)
                self.assertIn("ARM engine", combo.currentText())
                self.assertTrue(note.isHidden())
                self.assertTrue(window.engine_arch_retry_btn.isHidden())


if __name__ == "__main__":
    unittest.main()
