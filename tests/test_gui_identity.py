"""Desktop identity of the launcher window (WM_CLASS, Wayland app_id, comm)."""
# SPDX-License-Identifier: MIT

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from bol.config import APP, FLATPAK_APP_ID, PRETTY
from bol import gui


class DesktopIdentityTests(unittest.TestCase):
    def test_desktop_file_name_defaults_to_app_id(self):
        self.assertEqual(
            gui._desktop_file_name(environ={}, flatpak_info="/no-such-file"),
            APP,
        )

    def test_desktop_file_name_uses_flatpak_env_id(self):
        self.assertEqual(
            gui._desktop_file_name(
                environ={"FLATPAK_ID": "io.github.example.Custom"},
                flatpak_info="/no-such-file",
            ),
            "io.github.example.Custom",
        )

    def test_desktop_file_name_falls_back_to_flatpak_app_id_when_info_exists(self):
        with tempfile.NamedTemporaryFile() as info:
            self.assertEqual(
                gui._desktop_file_name(environ={}, flatpak_info=info.name),
                FLATPAK_APP_ID,
            )

    def test_qt_argv_replaces_argv0_with_pretty_and_keeps_flags(self):
        self.assertEqual(
            gui._qt_argv(["/usr/bin/python3", "-platform", "wayland"]),
            [PRETTY, "-platform", "wayland"],
        )
        self.assertEqual(gui._qt_argv([]), [PRETTY])

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux prctl only")
    def test_set_process_name_updates_proc_comm(self):
        comm = Path("/proc/self/comm")
        original = comm.read_text(encoding="utf-8").strip()
        try:
            self.assertTrue(gui._set_process_name(PRETTY))
            self.assertEqual(comm.read_text(encoding="utf-8").strip(), PRETTY)
        finally:
            gui._set_process_name(original)

    def test_gui_configures_qapplication_desktop_identity(self):
        fake_app = mock.MagicMock()
        fake_qapp = mock.MagicMock(return_value=fake_app)
        fake_qapp.instance.return_value = None
        fake_window = mock.MagicMock()
        with mock.patch("bol.deps.ensure_gui_deps"), \
                mock.patch.object(gui, "_resolve_gui_display"), \
                mock.patch.object(gui, "_set_process_name") as set_proc, \
                mock.patch.object(gui, "_desktop_file_name", return_value=APP), \
                mock.patch.object(gui, "QApplication", fake_qapp), \
                mock.patch.object(gui.supervision, "install", return_value=False), \
                mock.patch.object(gui, "MainWindow", return_value=fake_window), \
                mock.patch.object(sys, "argv", ["python3", "--flag"]):
            gui.gui()

        set_proc.assert_called_once_with(PRETTY)
        fake_qapp.assert_called_once_with([PRETTY, "--flag"])
        fake_app.setApplicationName.assert_called_once_with(PRETTY)
        fake_app.setApplicationDisplayName.assert_called_once_with(PRETTY)
        fake_app.setDesktopFileName.assert_called_once_with(APP)


if __name__ == "__main__":
    unittest.main()
