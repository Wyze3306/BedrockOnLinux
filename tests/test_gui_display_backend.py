"""Tests for one-time fractional-scaling Wayland/XWayland backend detection."""
# SPDX-License-Identifier: MIT

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from bol import cli
from tests.guiharness import headless_window, qt_app

_GNOME_FRACTIONAL_SAMPLE = (
    "(uint32 1, [(('eDP-1', 'BOE', '0x08ee', '0x00000000'), [], {})], "
    "[(0, 0, 1.25, uint32 0, true, [('eDP-1', 'BOE', '0x08ee', '0x00000000')], @a{sv} {})])"
)

_GNOME_INTEGER_SAMPLE = (
    "(uint32 1, [(('DP-1', 'DEL', '0x1', '0x0'), [], {})], "
    "[(0, 0, 1.0, uint32 0, true, [('DP-1', 'DEL', '0x1', '0x0')], @a{sv} {}), "
    " (1920, 0, 2.0, uint32 0, false, [('HDMI-1', 'LG', '0x2', '0x0')], @a{sv} {})])"
)


class DisplayBackendAutoInitTests(unittest.TestCase):
    def test_gnome_parser_reads_logical_monitor_scales(self):
        self.assertEqual(cli._parse_gnome_display_scales(_GNOME_FRACTIONAL_SAMPLE), [1.25])
        self.assertEqual(cli._parse_gnome_display_scales(_GNOME_INTEGER_SAMPLE), [1.0, 2.0])

    def test_first_run_integer_scale_defaults_to_wayland(self):
        store = {}
        env = {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}
        chosen = cli._apply_gui_display_backend(
            environ=env,
            load_fn=lambda: dict(store),
            save_fn=store.update,
            scale_detector=lambda: [1.0],
        )
        self.assertEqual(chosen, "wayland")
        self.assertEqual(store["gui_display_backend"], "wayland")
        self.assertEqual(env["QT_QPA_PLATFORM"], "wayland")
        self.assertEqual(env["BOL_GUI_QPA_FROM_SETTINGS"], "wayland")

    def test_restart_reapplies_new_choice_over_inherited_own_value(self):
        env = {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0",
               "QT_QPA_PLATFORM": "xcb", "BOL_GUI_QPA_FROM_SETTINGS": "xcb"}
        cli._apply_gui_display_backend(
            environ=env,
            load_fn=lambda: {"gui_display_backend": "wayland"},
            save_fn=lambda _s: None,
        )
        self.assertEqual(env["QT_QPA_PLATFORM"], "wayland")
        self.assertEqual(env["BOL_GUI_QPA_FROM_SETTINGS"], "wayland")

    def test_first_run_fractional_scale_defaults_to_xcb(self):
        store = {}
        env = {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}
        chosen = cli._apply_gui_display_backend(
            environ=env,
            load_fn=lambda: dict(store),
            save_fn=store.update,
            scale_detector=lambda: [1.25],
        )
        self.assertEqual(chosen, "xcb")
        self.assertEqual(store["gui_display_backend"], "xcb")
        self.assertEqual(env["QT_QPA_PLATFORM"], "xcb")

    def test_user_override_is_never_overwritten_on_subsequent_runs(self):
        store = {"gui_display_backend": "wayland"}
        env = {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}
        detector = mock.Mock(return_value=[1.5])
        save_fn = mock.Mock()
        chosen = cli._apply_gui_display_backend(
            environ=env,
            load_fn=lambda: dict(store),
            save_fn=save_fn,
            scale_detector=detector,
        )
        self.assertEqual(chosen, "wayland")
        self.assertEqual(env["QT_QPA_PLATFORM"], "wayland")
        detector.assert_not_called()
        save_fn.assert_not_called()

    def test_explicit_qt_qpa_platform_env_is_respected(self):
        store = {"gui_display_backend": "xcb"}
        env = {"QT_QPA_PLATFORM": "wayland", "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}
        cli._apply_gui_display_backend(
            environ=env,
            load_fn=lambda: dict(store),
            save_fn=lambda _s: None,
        )
        self.assertEqual(env["QT_QPA_PLATFORM"], "wayland")
        self.assertNotIn("BOL_GUI_QPA_FROM_SETTINGS", env)


class DisplayBackendSettingWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_app()

    def test_advanced_tab_toggles_persist_choice_and_offer_restart(self):
        saved = {}
        with headless_window(gui_display_backend="xcb") as win, \
                mock.patch("bol.gui.load_settings", lambda: dict(saved)), \
                mock.patch("bol.gui.save_settings", saved.update):
            _ = win.settings_page   # the backend row is built with it
            self.assertTrue(win.backend_xcb_btn.isChecked())
            self.assertFalse(win.backend_wayland_btn.isChecked())
            self.assertTrue(win.backend_restart_btn.isHidden())

            win.backend_wayland_btn.click()
            self.assertEqual(saved["gui_display_backend"], "wayland")
            self.assertFalse(win.backend_restart_btn.isHidden())

            win.backend_xcb_btn.click()
            self.assertEqual(saved["gui_display_backend"], "xcb")
            self.assertTrue(win.backend_restart_btn.isHidden())


class GameWindowSettingWidgetTests(unittest.TestCase):
    """The game's own Wayland choice, apart from the launcher's (#494)."""

    @classmethod
    def setUpClass(cls):
        qt_app()

    def test_the_game_window_is_chosen_apart_from_the_launchers(self):
        saved = {}
        with headless_window(gui_display_backend="wayland") as win, \
                mock.patch("bol.gui.load_settings", lambda: dict(saved)), \
                mock.patch("bol.gui.save_settings", saved.update):
            _ = win.settings_page
            # Automatic is XWayland, whatever the launcher's window uses.
            self.assertTrue(win.game_window_xwayland_btn.isChecked())
            self.assertFalse(win.game_window_wayland_btn.isChecked())
            win.game_window_wayland_btn.click()
            self.assertEqual(saved["input_backend"], "wayland")
            self.assertNotIn("gui_display_backend", saved)
            self.assertTrue(win.backend_restart_btn.isHidden())
            win.game_window_xwayland_btn.click()
            self.assertEqual(saved["input_backend"], "x11")

    def test_a_saved_wayland_choice_is_shown(self):
        with headless_window(input_backend="wayland") as win:
            _ = win.settings_page
            self.assertTrue(win.game_window_wayland_btn.isChecked())
            self.assertFalse(win.game_window_xwayland_btn.isChecked())


if __name__ == "__main__":
    unittest.main()
