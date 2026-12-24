"""A settings file edited by hand: values of the wrong kind are left out
when it is read, instead of stopping the window, the CLI or PLAY."""
# SPDX-License-Identifier: MIT

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from bol import games, util

# Every setting the launcher keeps as text or as a switch, each given a
# value of another kind.
WRONG = {
    "game_dir": ["/somewhere"], "ui_accent": 5, "gamescope": True,
    "input_backend": 5, "mc_version": 1.26, "gui_language": {"fr": 1},
    "custom_env": ["A=1"], "engine_rev": 32, "network_updates": False,
    "update_channel": 1, "gpu": [], "renderer": {},
    "show_changelog_on_startup": "maybe", "ray_tracing": [],
    "controller_nav": {"x": 1}, "light_theme": 7,
    "injector_delay": "10", "dismissed_notices": "all",
    "edition_versions": ["release"], "splash_text": 3,
}


class _TempSettings:
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        data = Path(self._td.name)
        self.file = data / "settings.json"
        for patcher in (mock.patch.object(util, "DATA", data),
                        mock.patch.object(util, "SETTINGS", self.file),
                        mock.patch.object(util, "_ensure_xdg_storage"),
                        mock.patch.object(util, "_MISREAD_REPORTED", set(),
                                          create=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, data):
        self.file.write_text(json.dumps(data))

    def load(self):
        out = io.StringIO()
        with redirect_stdout(out):
            settings = util.load_settings()
        return settings, out.getvalue()


class SettingsKindsTests(_TempSettings, unittest.TestCase):
    def test_the_yellow_text_was_a_switch_for_a_day(self):
        for on, choice in ((True, "linux"), (False, "none")):
            with self.subTest(on=on):
                self.write({"splash_text": on})
                settings, said = self.load()
                self.assertEqual((settings["splash_text"], said), (choice, ""))

    def test_values_of_the_wrong_kind_are_left_out(self):
        self.write({**WRONG, "mc_edition": "release", "my_own_key": [1, 2]})
        settings, said = self.load()
        for key in WRONG:
            with self.subTest(key=key):
                self.assertNotIn(key, settings)
                self.assertIn(f"Settings: {key} = ", said)
        # What is right, and what the launcher does not know, stays.
        self.assertEqual(settings["mc_edition"], "release")
        self.assertEqual(settings["my_own_key"], [1, 2])

    def test_a_switch_written_by_hand_still_says_what_was_meant(self):
        self.write({"ray_tracing": "off", "diagnostics": 1,
                    "controller_nav": "Yes", "light_theme": 0,
                    "discord_presence": False})
        settings, said = self.load()
        self.assertEqual(
            {key: settings[key] for key in ("ray_tracing", "diagnostics",
                                            "controller_nav", "light_theme",
                                            "discord_presence")},
            {"ray_tracing": False, "diagnostics": True,
             "controller_nav": True, "light_theme": False,
             "discord_presence": False})
        self.assertEqual(said, "")

    def test_null_is_not_set_and_says_nothing(self):
        self.write({"ui_accent": None, "show_betas": None})
        settings, said = self.load()
        self.assertNotIn("ui_accent", settings)
        self.assertNotIn("show_betas", settings)
        self.assertEqual(said, "")

    def test_the_injection_delay_is_seconds_the_settings_can_show(self):
        """Settings shows at most a minute: an hour written by hand showed
        as a minute there while the launch waited the hour."""
        for value, kept in ((10, 10), (0, 0), (2.5, 2.5), (60, 60),
                            (3600, 60), (1e12, 60), (10 ** 400, 60),
                            (-(10 ** 400), 0), (-5, 0),
                            (float("inf"), 60), (float("nan"), None),
                            ("10", None), (True, None)):
            with self.subTest(value=value):
                self.write({"injector_delay": value})
                settings, _said = self.load()
                self.assertEqual(settings.get("injector_delay"), kept)
        self.assertEqual(util.INJECTOR_DELAY_MAX, 60)

    def test_only_notice_ids_are_kept_among_the_dismissed_notices(self):
        """The window looks them up in a set: a dict among them stopped the
        news banners on a traceback."""
        self.write({"dismissed_notices": ["a", 1, {"x": 1}, None, "b"]})
        settings, _said = self.load()
        self.assertEqual(settings["dismissed_notices"], ["a", "b"])

    def test_each_value_is_reported_once(self):
        self.write({"ui_accent": 5})
        _settings, first = self.load()
        _settings, second = self.load()
        self.assertEqual(first.count("ui_accent"), 1)
        self.assertEqual(second, "")

    def test_the_next_save_writes_the_file_without_them(self):
        self.write({**WRONG, "mc_edition": "release"})
        settings, _said = self.load()
        settings["show_betas"] = True
        util.save_settings(settings)
        saved = json.loads(self.file.read_text())
        self.assertEqual(sorted(set(saved) & set(WRONG)), [])
        self.assertEqual(saved["mc_edition"], "release")
        self.assertIs(saved["show_betas"], True)

    def test_the_installed_builds_are_listed(self):
        """`versions --installed` stopped on a traceback: a list where the
        game's folder goes has no strip()."""
        self.write({"game_dir": ["/somewhere"]})
        with redirect_stdout(io.StringIO()):
            self.assertIsNone(games._selected_root())


class SettingsKindsWindowTests(_TempSettings, unittest.TestCase):
    """The window built from what the launcher reads from such a file."""

    def test_the_window_opens(self):
        """A number for the accent colour, or a list for the edition: the
        window never opened, and the launcher with it."""
        from tests.guiharness import headless_window, qt_app  # noqa: PLC0415
        qt_app()
        self.write({**WRONG, "ui_edition": ["release"]})
        settings, _said = self.load()
        with headless_window(**settings) as window:
            window.open_settings()
            self.assertIsNotNone(window.settings_page)
