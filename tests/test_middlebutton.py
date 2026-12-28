"""Tests for the KDE option that keeps middle clicks from the game (#497)."""
# SPDX-License-Identifier: MIT

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import launch, middlebutton

PLASMA = {"XDG_CURRENT_DESKTOP": "KDE", "XDG_SESSION_TYPE": "wayland"}

DEVICES = """\
I: Bus=0003 Vendor=046d Product=4074 Version=0111
N: Name="Logitech G305"
P: Phys=usb-0000:02:00.0-7/input2:1
S: Sysfs=/devices/virtual/input/input31
U: Uniq=ab-cd-ef-01
H: Handlers=sysrq kbd leds event7 mouse1
B: PROP=0
B: EV=120017

I: Bus=0003 Vendor=258a Product=002a Version=0111
N: Name="SINOWEALTH Gaming KB [x]"
H: Handlers=sysrq kbd event3
B: EV=120013

"""

G305 = "[Libinput][1133][16500][Logitech G305]\n"
ON = G305 + "PointerAccelerationProfile=1\nScrollMethod=4\n"


class HeldBackTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.devices = self.home / "devices"
        self.devices.write_text(DEVICES, encoding="utf-8")

    def _problem(self, config, environ=PLASMA):
        if config is not None:
            (self.home / "kcminputrc").write_text(config, encoding="utf-8")
        return middlebutton.middle_button_problem(
            environ, self.home, self.devices)

    def test_option_on_names_the_way_out(self):
        problem = self._problem("[Mouse]\ncursorSize=24\n\n" + ON)
        self.assertIn("middle mouse button may do nothing", problem)
        self.assertIn("Scroll when moving the pointer", problem)
        self.assertIn("Hold down middle button and move mouse to scroll",
                      problem)
        self.assertIn("Pick Block", problem)
        self.assertIn("BOL_SKIP_MIDDLE_BUTTON_CHECK=1", problem)

    def test_option_off_is_silent(self):
        # KWin writes 0 for a mouse whose option was turned on and off again.
        for config in ("", G305 + "PointerAcceleration=0.2\n",
                       G305 + "ScrollMethod=0\n", G305 + "ScrollMethod=\n"):
            with self.subTest(config=config):
                self.assertIsNone(self._problem(config))

    def test_scrolling_with_another_button_leaves_the_middle_one(self):
        self.assertIsNone(self._problem(ON + "ScrollButton=275\n"))
        self.assertIsNotNone(self._problem(ON + "ScrollButton=274\n"))

    def test_scroll_lock_holds_it_back_as_well(self):
        self.assertIsNotNone(self._problem(ON + "ScrollButtonLock=true\n"))

    def test_a_mouse_that_is_not_plugged_in_is_ignored(self):
        self.assertIsNone(self._problem(
            "[Libinput][1133][49291][Logitech G502]\nScrollMethod=4\n"))

    def test_a_device_that_is_not_a_mouse_is_ignored(self):
        self.assertIsNone(self._problem(
            "[Libinput][9610][42][SINOWEALTH Gaming KB \\x5bx\\x5d]\n"
            "ScrollMethod=4\n"))

    def test_a_name_kconfig_escaped_is_matched(self):
        self.devices.write_text(
            DEVICES.replace("Logitech G305", "Mouse [2.4G]"),
            encoding="utf-8")
        self.assertIsNotNone(self._problem(
            "[Libinput][1133][16500][Mouse \\x5b2.4G\\x5d]\nScrollMethod=4\n"))

    def test_keys_of_another_group_do_not_count(self):
        self.assertIsNone(self._problem(
            G305 + "NaturalScroll=true\n[Other][1133][16500][Logitech G305]\n"
            "ScrollMethod=4\n"))

    def test_only_plasma_on_wayland_applies_it(self):
        for environ in ({"XDG_CURRENT_DESKTOP": "KDE",
                         "XDG_SESSION_TYPE": "x11"},
                        {"XDG_CURRENT_DESKTOP": "GNOME",
                         "XDG_SESSION_TYPE": "wayland"}, {}):
            with self.subTest(environ=environ):
                self.assertIsNone(self._problem(ON, environ))
        self.assertIsNotNone(self._problem(
            ON, {"XDG_CURRENT_DESKTOP": "KDE", "WAYLAND_DISPLAY": "wayland-0"}))

    def test_missing_files_are_silent(self):
        self.assertIsNone(self._problem(None))
        self.devices.unlink()
        self.assertIsNone(self._problem(ON))

    def test_the_file_is_found_from_the_environment(self):
        config = self.home / ".config"
        config.mkdir()
        (config / "kcminputrc").write_text(ON, encoding="utf-8")
        for extra in ({"HOME": str(self.home)},
                      {"XDG_CONFIG_HOME": str(config)}):
            with self.subTest(extra=extra):
                self.assertTrue(middlebutton.held_back(
                    {**PLASMA, **extra}, proc_devices=self.devices))

    def test_the_mouse_is_not_named(self):
        # Both texts go into public reports, and a Bluetooth mouse can carry
        # its owner's name.
        self.assertNotIn("G305", self._problem(ON))
        self.assertEqual(
            middlebutton.summary(PLASMA, self.home, self.devices),
            "kept by KDE to scroll with")
        self._problem("")
        self.assertEqual(
            middlebutton.summary(PLASMA, self.home, self.devices),
            "OK (nothing found)")

    def test_a_flatpak_does_not_clear_an_option_it_cannot_read(self):
        # A report from there said OK about a file it never saw.
        flatpak = {**PLASMA, "FLATPAK_ID": "launcher"}
        found = middlebutton.summary(flatpak, self.home, self.devices)
        self.assertTrue(found.startswith("not checked"), found)
        for elsewhere in ({"XDG_CURRENT_DESKTOP": "GNOME"},
                          {"XDG_SESSION_TYPE": "x11"}):
            self.assertEqual(
                middlebutton.summary({**flatpak, **elsewhere}, self.home,
                                     self.devices),
                "OK (nothing found)")


class LaunchWarningTests(unittest.TestCase):
    def test_warns_before_launch(self):
        with mock.patch.object(launch, "middle_button_problem",
                               return_value="The middle ...") as problem, \
                mock.patch.object(launch, "warn") as warn:
            launch._warn_if_middle_button_held_back(environ=PLASMA)
        problem.assert_called_once_with(PLASMA)
        warn.assert_called_once_with("The middle ...")

    def test_silent_when_nothing_is_held_back(self):
        with mock.patch.object(launch, "middle_button_problem",
                               return_value=None), \
                mock.patch.object(launch, "warn") as warn:
            launch._warn_if_middle_button_held_back(environ=PLASMA)
        warn.assert_not_called()

    def test_silent_when_override_set(self):
        with mock.patch.object(launch, "middle_button_problem") as problem, \
                mock.patch.object(launch, "warn") as warn:
            launch._warn_if_middle_button_held_back(
                environ={**PLASMA, "BOL_SKIP_MIDDLE_BUTTON_CHECK": "1"})
        problem.assert_not_called()
        warn.assert_not_called()


if __name__ == "__main__":
    unittest.main()
