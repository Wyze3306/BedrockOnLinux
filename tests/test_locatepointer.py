"""Tests for the desktop option that keeps Left Ctrl from the game (#504)."""
# SPDX-License-Identifier: MIT

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import config, launch, locatepointer

CINNAMON_X11 = {"XDG_CURRENT_DESKTOP": "X-Cinnamon", "XDG_SESSION_TYPE": "x11"}
GNOME_X11 = {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME", "XDG_SESSION_TYPE": "x11"}


def _gsettings(values):
    """A subprocess.run stand-in answering `gsettings get schema key` from
    ``values``; a missing pair fails the way gsettings does."""
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        assert argv[:2] == ["gsettings", "get"], argv
        value = values.get((argv[2], argv[3]))
        if value is None:
            return subprocess.CompletedProcess(
                argv, 1, "", "No such schema\n")
        return subprocess.CompletedProcess(argv, 0, value + "\n", "")

    run.calls = calls
    return run


CINNAMON_ON = {
    ("org.cinnamon.desktop.peripherals.mouse", "locate-pointer"): "true",
    ("org.cinnamon.muffin", "locate-pointer-key"): "['Control_L']",
}
GNOME_ON = {
    ("org.gnome.desktop.interface", "locate-pointer"): "true",
    ("org.gnome.mutter", "locate-pointer-key"): "'Control_L'",
}


class TakenCtrlKeyTests(unittest.TestCase):
    def test_cinnamon_option_takes_left_ctrl(self):
        problem = locatepointer.ctrl_key_problem(
            CINNAMON_X11, _gsettings(CINNAMON_ON))
        self.assertIn("Left Ctrl shortcuts", problem)
        self.assertIn("Show position of pointer when the Control key is "
                      "pressed", problem)
        self.assertIn("Use Right Ctrl", problem)
        self.assertIn("BOL_SKIP_CTRL_CHECK=1", problem)

    def test_gnome_option_takes_left_ctrl(self):
        problem = locatepointer.ctrl_key_problem(
            GNOME_X11, _gsettings(GNOME_ON))
        self.assertIn("Left Ctrl shortcuts", problem)
        self.assertIn("Locate Pointer", problem)

    def test_option_off_is_silent(self):
        values = dict(CINNAMON_ON)
        values[("org.cinnamon.desktop.peripherals.mouse",
                "locate-pointer")] = "false"
        self.assertIsNone(locatepointer.ctrl_key_problem(
            CINNAMON_X11, _gsettings(values)))

    def test_right_ctrl_as_the_key_names_right_ctrl(self):
        values = dict(CINNAMON_ON)
        values[("org.cinnamon.muffin", "locate-pointer-key")] = (
            "['Control_R']")
        problem = locatepointer.ctrl_key_problem(
            CINNAMON_X11, _gsettings(values))
        self.assertIn("Right Ctrl shortcuts", problem)
        self.assertIn("Use Left Ctrl", problem)

    def test_muffin_keeps_the_last_key_of_its_list(self):
        values = dict(CINNAMON_ON)
        values[("org.cinnamon.muffin", "locate-pointer-key")] = (
            "['Control_L', 'Control_R']")
        self.assertEqual(
            locatepointer.taken_ctrl_key(
                CINNAMON_X11, _gsettings(values))[0], "Control_R")

    def test_another_key_or_none_is_silent(self):
        for value in ("['Shift_L']", "@as []", "'Super_L'", "garbage ["):
            values = dict(CINNAMON_ON)
            values[("org.cinnamon.muffin", "locate-pointer-key")] = value
            with self.subTest(value=value):
                self.assertIsNone(locatepointer.ctrl_key_problem(
                    CINNAMON_X11, _gsettings(values)))

    def test_unreadable_key_is_silent(self):
        values = dict(CINNAMON_ON)
        del values[("org.cinnamon.muffin", "locate-pointer-key")]
        self.assertIsNone(locatepointer.ctrl_key_problem(
            CINNAMON_X11, _gsettings(values)))

    def test_wayland_session_is_not_asked(self):
        for environ in (
                {"XDG_CURRENT_DESKTOP": "GNOME", "XDG_SESSION_TYPE": "wayland"},
                {"XDG_CURRENT_DESKTOP": "GNOME", "WAYLAND_DISPLAY": "wayland-0"}):
            runner = _gsettings(GNOME_ON)
            with self.subTest(environ=environ):
                self.assertIsNone(
                    locatepointer.ctrl_key_problem(environ, runner))
                self.assertEqual(runner.calls, [])

    def test_other_desktop_is_not_asked(self):
        runner = _gsettings({**CINNAMON_ON, **GNOME_ON})
        environ = {"XDG_CURRENT_DESKTOP": "KDE", "XDG_SESSION_TYPE": "x11"}
        self.assertIsNone(locatepointer.ctrl_key_problem(environ, runner))
        self.assertEqual(runner.calls, [])

    def test_only_the_running_desktop_is_read(self):
        # Cinnamon's switch left on from another session does not count
        # under GNOME.
        runner = _gsettings(CINNAMON_ON)
        self.assertIsNone(locatepointer.ctrl_key_problem(GNOME_X11, runner))
        self.assertTrue(all(argv[2].startswith("org.gnome.")
                            for argv in runner.calls))

    def test_no_gsettings_is_silent(self):
        with mock.patch.object(locatepointer.shutil, "which",
                               return_value=None), \
                mock.patch.object(locatepointer.subprocess, "run") as run:
            self.assertIsNone(locatepointer.ctrl_key_problem(CINNAMON_X11))
        run.assert_not_called()

    def test_gsettings_failing_to_run_is_silent(self):
        for error in (OSError("exec format error"),
                      subprocess.TimeoutExpired(["gsettings"], 1.5)):
            with self.subTest(error=type(error).__name__):
                runner = mock.Mock(side_effect=error)
                self.assertIsNone(
                    locatepointer.ctrl_key_problem(CINNAMON_X11, runner))

    def test_summary(self):
        self.assertEqual(
            locatepointer.summary(CINNAMON_X11, _gsettings(CINNAMON_ON)),
            "Left Ctrl taken by the desktop to locate the pointer")
        self.assertEqual(
            locatepointer.summary(CINNAMON_X11, _gsettings({})),
            "OK (nothing found)")

    def test_an_engine_that_hands_the_key_on_is_not_warned_about(self):
        gsettings = _gsettings(CINNAMON_ON)
        with tempfile.TemporaryDirectory() as folder:
            manifest = Path(folder, "engine-manifest.json")
            for rev, fixed in (("wow64-archs-native34", False),
                               ("wow64-archs-native35", True),
                               ("wow64-archs-native100", True),
                               ("arm64ec-native4", False),
                               ("arm64ec-native5", True),
                               ("cachyos", False),
                               (config.WINEGDK_BUILD_REV, True),
                               (config.WINEGDK_ARM64_BUILD_REV, True)):
                with self.subTest(rev=rev):
                    manifest.write_text(json.dumps({"build_rev": rev}),
                                        encoding="utf-8")
                    problem = locatepointer.ctrl_key_problem(
                        CINNAMON_X11, gsettings, engine=folder)
                    self.assertEqual(problem is None, fixed)
                    found = locatepointer.summary(
                        CINNAMON_X11, gsettings, engine=folder)
                    self.assertEqual("handed to the game" in found, fixed)
            manifest.unlink()
            self.assertIsNotNone(locatepointer.ctrl_key_problem(
                CINNAMON_X11, gsettings, engine=folder))

    def test_a_flatpak_does_not_clear_an_option_it_cannot_read(self):
        # gsettings answers there from the sandbox: false, whatever the
        # desktop has. A report said OK about it.
        sandbox = _gsettings({**CINNAMON_ON, (
            "org.cinnamon.desktop.peripherals.mouse",
            "locate-pointer"): "false"})
        flatpak = {**CINNAMON_X11, "FLATPAK_ID": "launcher"}
        found = locatepointer.summary(flatpak, sandbox)
        self.assertTrue(found.startswith("not checked"), found)
        for elsewhere in ({"XDG_CURRENT_DESKTOP": "XFCE"},
                          {"XDG_SESSION_TYPE": "wayland"}):
            self.assertEqual(
                locatepointer.summary({**flatpak, **elsewhere}, sandbox),
                "OK (nothing found)")


class LaunchWarningTests(unittest.TestCase):
    def test_warns_before_launch(self):
        with mock.patch.object(launch, "ctrl_key_problem",
                               return_value="Left Ctrl shortcuts ...") as \
                problem, mock.patch.object(launch, "warn") as warn:
            launch._warn_if_ctrl_key_taken(environ=CINNAMON_X11,
                                           engine="engine")
        problem.assert_called_once_with(CINNAMON_X11, engine="engine")
        warn.assert_called_once_with("Left Ctrl shortcuts ...")

    def test_silent_when_nothing_is_taken(self):
        with mock.patch.object(launch, "ctrl_key_problem",
                               return_value=None), \
                mock.patch.object(launch, "warn") as warn:
            launch._warn_if_ctrl_key_taken(environ=CINNAMON_X11)
        warn.assert_not_called()

    def test_silent_when_override_set(self):
        with mock.patch.object(launch, "ctrl_key_problem") as problem, \
                mock.patch.object(launch, "warn") as warn:
            launch._warn_if_ctrl_key_taken(
                environ={**CINNAMON_X11, "BOL_SKIP_CTRL_CHECK": "1"})
        problem.assert_not_called()
        warn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
