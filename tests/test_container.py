"""What kept the game's container from starting, from the log (#567)."""
# SPDX-License-Identifier: MIT

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import container, gamesetup, prefix

# The whole minecraft.log of the report, after the launcher's own lines.
NOT_FOUND = (
    "INFO: umu-launcher version 1.4.3 (3.12.14 (main, Dec  8 2026, 21:20:03) "
    "[GCC 16.2.0])\n"
    "INFO: steamrt3 updates disabled, skipping\n"
    "INFO: Running 'GE-Proton10-32' using runtime 'sniper'\n"
    "INFO: Running 'steamrt3' using runtime 'host'\n"
    "pressure-vessel-wrap[219]: W: Cannot determine ld.so for "
    "i386-linux-gnu: Failed to execute child process\n"
    "bwrap: Can't find source path /proc/self/fd/25: No such file or "
    "directory\n")
WORKS = NOT_FOUND.rsplit("bwrap:", 1)[0] + "Proton: Minecraft.Windows.exe\n"


class ContainerProblemTests(unittest.TestCase):
    def test_flatpak_that_cannot_find_the_runtime_is_explained(self):
        said = container.problem(NOT_FOUND, flatpak=True)
        self.assertIn("Flatpak could not start the container", said)
        self.assertIn("Install the system's updates and restart", said)
        self.assertIn("AppImage", said)

    def test_only_inside_flatpak(self):
        self.assertEqual(container.problem(NOT_FOUND, flatpak=False), "")

    def test_a_container_that_starts_is_no_problem(self):
        # The i386 line is there on every Flatpak without a 32-bit runtime.
        self.assertEqual(container.problem(WORKS, flatpak=True), "")
        self.assertEqual(container.problem("", flatpak=True), "")
        self.assertEqual(container.launch_problem("/nowhere/x.log"), "")

    def test_the_other_causes_are_read_the_same_way(self):
        self.assertIn("user namespace", container.problem(
            "bwrap: setting up uid map: Permission denied\n"))
        self.assertIn("C library", container.problem(
            "/usr/lib/pressure-vessel/overrides/lib/x86_64-linux-gnu/"
            "libc.so.6: CPU ISA level is lower than required\n"))

    def test_the_log_of_the_launch_names_it_first(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(gamesetup, "LOGS", Path(td)), \
                mock.patch.object(container, "is_flatpak",
                                  return_value=True), \
                mock.patch.object(gamesetup, "msa_signed_in",
                                  return_value=False), \
                mock.patch.object(gamesetup, "load_settings",
                                  return_value={}):
            (Path(td) / "minecraft.log").write_bytes(NOT_FOUND.encode())
            hits = gamesetup.diagnose(quiet=True)
        self.assertEqual(hits[0], container.problem(NOT_FOUND, flatpak=True))

    def test_the_first_start_names_it_instead_of_a_bare_status(self):
        def fake_run(_cmd, **kwargs):
            kwargs["stdout"].write(NOT_FOUND)
            return mock.Mock(returncode=1)

        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(prefix, "LOGS", Path(td) / "logs"), \
                mock.patch.object(container, "is_flatpak",
                                  return_value=True), \
                mock.patch("bol.gpu_safety.require_safe_graphics_session"), \
                mock.patch.object(prefix, "proton_umu_cmd",
                                  return_value=(["umu", "wineboot"], {})), \
                mock.patch.object(prefix, "seed_managed_bootstrap_cryptbase",
                                  return_value=False), \
                mock.patch.object(prefix, "runtime_setup_pending",
                                  return_value=False), \
                mock.patch.object(prefix.subprocess, "run",
                                  side_effect=fake_run), \
                mock.patch.object(prefix, "stop_prefix_procs"), \
                mock.patch.object(prefix, "info"), \
                mock.patch.object(prefix, "warn"):
            self.assertFalse(prefix.boot_prefix(Path(td) / "pfx"))
            said = prefix.boot_failure_message("Minecraft was not started")
        self.assertIn("exited with status 1. This system's Flatpak could not "
                      "start the container", said)
        self.assertNotIn("Report a problem", said)


if __name__ == "__main__":
    unittest.main()
