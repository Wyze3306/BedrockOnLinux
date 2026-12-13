"""The status a game session ends on is the game's own (#486).

Proton started a game named by its Unix path as ``start.exe /unix <path>``,
and start.exe returned as soon as the game had started: every session read
"Game closed (exit 0)", a game that died before its window included.
"""
# SPDX-License-Identifier: MIT

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import gamesetup, prefix

EXE = "/home/player/.local/share/bedrock-on-linux/content/Minecraft.Windows.exe"
# What Wine 11.1 writes for a __fastfail with WINEDEBUG=-all,err+seh, and
# for a page fault that reached no handler.
FAST_FAIL_LINE = ("0124:err:seh:NtRaiseException Unhandled exception code "
                  "c0000409 flags 1 addr 0x1401234ab\n")
ACCESS_VIOLATION_LINE = ("0124:err:seh:NtRaiseException Unhandled exception "
                         "code c0000005 flags 0 addr 0x6ffffc9084c2\n")


class WaitForGameTests(unittest.TestCase):
    def test_start_exe_waits_for_the_game_named_by_its_unix_path(self):
        env = {}
        cmd = prefix.wait_for_game(["python3", "umu-run", EXE], EXE, env)
        self.assertEqual(cmd, ["python3", "umu-run", prefix.START_EXE,
                               "/wait", "/unix", EXE])

    def test_start_exe_comes_before_the_game_and_its_arguments(self):
        # start.exe reads its options up to /unix, and the word after /unix
        # is the program: /wait has to come first.
        cmd = prefix.wait_for_game(["umu-run", EXE], EXE, {})
        self.assertLess(cmd.index("/wait"), cmd.index("/unix"))
        self.assertEqual(cmd[cmd.index("/unix") + 1], EXE)
        self.assertEqual(cmd[-1], EXE)

    def test_umu_is_told_where_the_game_is(self):
        # It cannot find c:\windows\system32\start.exe, so it no longer
        # derives the install path from the executable it is given.
        env = {}
        prefix.wait_for_game(["umu-run", EXE], EXE, env)
        self.assertEqual(env["STEAM_COMPAT_INSTALL_PATH"],
                         str(Path(EXE).parent))

    def test_an_install_path_already_given_is_kept(self):
        env = {"STEAM_COMPAT_INSTALL_PATH": "/mnt/games"}
        prefix.wait_for_game(["umu-run", EXE], EXE, env)
        self.assertEqual(env["STEAM_COMPAT_INSTALL_PATH"], "/mnt/games")

    def test_the_arm64ec_engines_direct_command_waits_too(self):
        env = {"STEAM_COMPAT_INSTALL_PATH": str(Path(EXE).parent)}
        cmd = prefix.wait_for_game(["/opt/engine/proton", "run", EXE], EXE,
                                   env)
        self.assertEqual(cmd, ["/opt/engine/proton", "run", prefix.START_EXE,
                               "/wait", "/unix", EXE])

    def test_a_command_that_does_not_end_on_the_game_is_left_alone(self):
        env = {}
        self.assertEqual(prefix.wait_for_game(["fake-umu"], EXE, env),
                         ["fake-umu"])
        self.assertEqual(env, {})

    def test_a_windows_path_is_left_to_proton(self):
        # Proton runs it as given, and the game is then Wine's own process:
        # its status is the game's already (an encrypted build's NT name).
        name = "\\??\\Z:\\games\\Minecraft.Windows.exe"
        self.assertEqual(prefix.wait_for_game(["umu-run", name], name, {}),
                         ["umu-run", name])


class UnixStatusTests(unittest.TestCase):
    def test_wine_keeps_the_low_byte_of_the_exit_code(self):
        self.assertEqual(gamesetup._unix_status(0xC0000409), 9)
        self.assertEqual(gamesetup._unix_status(0xC0000005), 5)
        self.assertEqual(gamesetup._unix_status(0), 0)

    def test_a_code_whose_low_byte_is_zero_is_not_a_success(self):
        self.assertEqual(gamesetup._unix_status(0xC0000100), 1)


class ExitStatusLineTests(unittest.TestCase):
    def _status(self, text):
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "minecraft.log"
            log.write_text(text, encoding="utf-8")
            return gamesetup.game_log_exit_status(log)

    def test_the_launchers_last_line_is_read(self):
        self.assertEqual(self._status(
            f"{gamesetup.GAME_LOG_TAG} BedrockOnLinux 3.0.3\n"
            "ntsync: up and running.\n"
            f"{gamesetup.GAME_LOG_TAG} {gamesetup.EXIT_STATUS_LINE} 9, "
            "after 4 s\n"), 9)

    def test_a_status_is_read_past_a_long_log(self):
        self.assertEqual(self._status(
            "x" * 100000 + "\n"
            f"{gamesetup.GAME_LOG_TAG} {gamesetup.EXIT_STATUS_LINE} 0, "
            "after 3600 s\n"), 0)

    def test_a_log_from_before_the_line_has_none(self):
        self.assertIsNone(self._status(
            f"{gamesetup.GAME_LOG_TAG} BedrockOnLinux 3.0.2\n"
            "ntsync: up and running.\n"))

    def test_the_games_own_output_cannot_pass_for_it(self):
        self.assertIsNone(self._status("Exit status: 9\n"))

    def test_a_missing_log_has_none(self):
        self.assertIsNone(gamesetup.game_log_exit_status(
            Path("/nonexistent/minecraft.log")))


class UnhandledExceptionDiagnosisTests(unittest.TestCase):
    def test_a_fast_fail_that_ended_the_session_is_named(self):
        hit = gamesetup.unhandled_exception(FAST_FAIL_LINE, 9)
        self.assertEqual(
            hit, gamesetup.FAST_FAIL_CRASH.format(code=0xC0000409))
        self.assertIn("0xC0000409", hit)

    def test_raise_fail_fast_exception_is_a_fast_fail_too(self):
        # Wine 11.1's RaiseFailFastException raises STATUS_FAIL_FAST_EXCEPTION
        # as a second-chance exception: the same line, status 2.
        line = FAST_FAIL_LINE.replace("c0000409", "c0000602")
        self.assertEqual(gamesetup.unhandled_exception(line, 2),
                         gamesetup.FAST_FAIL_CRASH.format(code=0xC0000602))

    def test_another_code_is_given_in_full(self):
        hit = gamesetup.unhandled_exception(ACCESS_VIOLATION_LINE, 5)
        self.assertIn("0xC0000005", hit)

    def test_another_processs_exception_is_not_the_games(self):
        # The game closed normally: the line was a helper's.
        self.assertIsNone(gamesetup.unhandled_exception(FAST_FAIL_LINE, 0))

    def test_without_the_launchers_status_nothing_is_concluded(self):
        self.assertIsNone(gamesetup.unhandled_exception(FAST_FAIL_LINE, None))

    def test_the_line_matching_the_status_wins(self):
        hit = gamesetup.unhandled_exception(
            ACCESS_VIOLATION_LINE + FAST_FAIL_LINE, 5)
        self.assertIn("0xC0000005", hit)

    def test_diagnose_reads_it_from_the_game_log(self):
        game_log = (f"{gamesetup.GAME_LOG_TAG} BedrockOnLinux 3.0.3\n"
                    "WARNING: Executable not found: "
                    "c:\\windows\\system32\\start.exe\n"
                    "Proton: c:\\windows\\system32\\start.exe\n"
                    "Proton: Executable is inside wine prefix, launching "
                    "normally.\n"
                    "ntsync: up and running.\n"
                    + FAST_FAIL_LINE +
                    f"{gamesetup.GAME_LOG_TAG} {gamesetup.EXIT_STATUS_LINE} "
                    "9, after 4 s\n")
        with tempfile.TemporaryDirectory() as td:
            logs = Path(td)
            (logs / "minecraft.log").write_text(game_log, encoding="utf-8")
            with mock.patch.object(gamesetup, "LOGS", logs), \
                    mock.patch.object(gamesetup, "msa_signed_in",
                                      return_value=True), \
                    mock.patch.object(gamesetup, "load_settings",
                                      return_value={}), \
                    mock.patch.object(gamesetup, "warn"), \
                    mock.patch.object(gamesetup, "info"):
                hits = gamesetup.diagnose(quiet=True)
        self.assertEqual(hits[0],
                         gamesetup.FAST_FAIL_CRASH.format(code=0xC0000409))


if __name__ == "__main__":
    unittest.main()
