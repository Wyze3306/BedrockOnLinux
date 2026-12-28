"""Regression tests for launch-time engine selection."""
# SPDX-License-Identifier: MIT

import os
import re
import signal
import subprocess
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from bol import container, crashdump, launch
from bol import prefix as launch_prefix
from tests.test_crashdump import minidump


class ReadyLaunchHarness:
    """Runs one fully mocked `_launch_once`: no GPU, no Wine, no process."""

    def _exercise_ready_launch(self, root, popen, arm, disarm,
                               prefix_idle=True, mark=None, preauth=True,
                               lock_fds=(), managed_engine=True,
                               umu_env=None, account=None, on_started=None,
                               extra_settings=None, environ=None,
                               diagnosis=(), swap_guard=False,
                               signed_out=False, notices=None,
                               editor=False, manifest=None,
                               umu_cmd_ends_on_exe=False, boot=None,
                               prepare_engine=None, record_stop=None,
                               refresh_error=None, legacy=None,
                               engine_path=Path("/tmp/fake-engine")):
        content = root / "content"
        logs = root / "logs"
        data = root / "data"
        content.mkdir(exist_ok=True)
        logs.mkdir(exist_ok=True)
        data.mkdir(exist_ok=True)
        (content / "Minecraft.Windows.exe").write_bytes(b"MZ")
        if manifest is not None:
            (content / "AppxManifest.xml").write_text(manifest,
                                                      encoding="utf-8")
        settings = {"game_dir": str(content)}
        settings.update(extra_settings or {})
        # Discord presence opens a socket of its own: every launch test gets
        # a stand-in, and the presence tests below assert on what it was told.
        self.presence = mock.MagicMock()
        self.presence_calls = []
        # So does Xbox Live presence, for a better reason: the real one reads
        # the pre-auth payload of whoever runs the tests and spends the run
        # posting "active" and "inactive" with their account.
        self.xbl = mock.MagicMock()
        self.xbl_calls = []
        # What touched the settings file, and in which order: the game must
        # start from a file that has been repaired and set up, and nothing
        # may rewrite it before the game is gone again (#175).
        self.options_calls = []

        def record(name, result=None):
            def side_effect(*args, **kwargs):
                self.options_calls.append(name)
                return result
            return side_effect

        def guard(command, _env):
            if not swap_guard:
                return list(command), False
            return ["systemd-run", "--user", "--scope", "--"] + list(command), \
                True

        patches = (
            mock.patch.dict(os.environ, dict(environ or {}), clear=True),
            mock.patch.object(launch, "CONTENT", content),
            mock.patch.object(launch, "LOGS", logs),
            mock.patch.object(launch, "DATA", data),
            mock.patch.object(launch, "load_settings", return_value=settings),
            mock.patch.object(launch, "proton_path",
                              return_value=engine_path),
            mock.patch.object(launch, "custom_proton",
                              return_value=not managed_engine),
            mock.patch.object(launch, "require_safe_graphics_session"),
            mock.patch.object(launch, "retire_idle_current_boot_marker"),
            mock.patch.object(launch, "_prepare_launch_engine",
                              side_effect=prepare_engine),
            mock.patch.object(
                launch, "msa_session_snapshot",
                return_value=(
                    {"refresh_token": "refresh"} if account is None
                    else account,
                    "a" * 32)),
            mock.patch.object(launch, "msa_refresh",
                              **({"side_effect": refresh_error}
                                 if refresh_error else {"return_value": None})),
            mock.patch.object(launch, "msa_save_for_account_epoch",
                              return_value=True),
            mock.patch.object(launch, "account_epoch_is_current",
                              return_value=True),
            mock.patch.object(launch, "boot_prefix",
                              **({"side_effect": boot} if boot
                                 else {"return_value": True})),
            mock.patch.object(launch, "wine_apply_winegdk_prereqs"),
            mock.patch.object(launch, "_install_cryptbase_in_prefix"),
            mock.patch.object(launch, "install_gameinput"),
            mock.patch.object(launch, "wine_reg_set_refresh_token",
                              return_value=True),
            mock.patch.object(launch, "wine_reg_remove_refresh_token",
                              return_value=True),
            mock.patch.object(launch, "ensure_login_deps"),
            mock.patch.object(launch, "xbl_preauth", return_value=preauth),
            mock.patch.object(launch, "bump_stack_reserve"),
            mock.patch.object(launch, "hide_signin_button"),
            mock.patch.object(launch, "apply_branding"),
            # As the real one does when asked, the command can end on the
            # executable (bol.prefix.wait_for_game reads it there).
            mock.patch.object(launch, "proton_umu_cmd",
                              side_effect=lambda exe, *_a, **_k: (
                                  ["fake-umu"]
                                  + ([exe] if umu_cmd_ends_on_exe else []),
                                  dict(umu_env or {}))),
            mock.patch.object(launch, "patch_options",
                              side_effect=record("patch_options")),
            mock.patch.object(launch, "snapshot_game_options",
                              side_effect=record("snapshot")),
            mock.patch.object(launch, "restore_truncated_game_options",
                              side_effect=record("restore_truncated", [])),
            # Neither the machine's own prefix nor its systemd may be reached
            # from a launch test: the first is a real settings file, the
            # second would start a real probe scope.
            mock.patch.object(launch, "find_options_file", return_value=None),
            mock.patch.object(launch, "restore_game_frame_limits",
                              side_effect=record("restore_frame_limits", [])),
            mock.patch.object(launch, "guard_game_command", side_effect=guard),
            # Nor the machine's own graphics cards.
            mock.patch.object(launch, "apply_gpu_choice", return_value=None),
            mock.patch.object(launch, "hybrid_gpu_problem", return_value=None),
            # Nor the machine's own NVIDIA driver, asked whether MangoHud has
            # a power reading to show (#395).
            mock.patch.object(launch.mangohud, "power_readable",
                              side_effect=self._power_readable),
            mock.patch.object(launch.mangohud.gpus, "list_gpus",
                              return_value=[]),
            # Nor a watcher reading the machine's own game settings, nor one
            # bridging the machine's own virtual desktop setting.
            mock.patch.object(launch.fullscreen_fix, "start"),
            mock.patch.object(launch.virtual_desktop, "start"),
            mock.patch.object(launch, "_desktop_identity_tagger",
                              return_value=None),
            # Nor the memory of whatever Minecraft Education runs here.
            mock.patch.object(launch.msal_flights, "start"),
            mock.patch.object(launch, "seed_default_servers"),
            # Nor the player's real worlds: a backup is a copy of them.
            mock.patch.object(launch.saves, "before_launch",
                              side_effect=self._before_launch),
            # Nor the real game's resource pack cache.
            mock.patch.object(launch.packcache, "prune",
                              return_value=(0, 0)),
            # Nor the machine's own Steam Linux Runtime, which would build
            # its locales for real.
            mock.patch.object(launch.slr_locales, "configure",
                              side_effect=self._configure_locales),
            mock.patch.object(launch.saves, "ran_signed_out",
                              return_value=signed_out),
            mock.patch.object(launch, "diagnose",
                              return_value=list(diagnosis)),
            mock.patch.object(launch, "_prefix_stably_idle_after_wrapper",
                              return_value=prefix_idle),
            mock.patch.object(launch, "arm_gpu_launch", side_effect=arm),
            # Nor the machine's own list of running instances.
            mock.patch.object(launch, "_open_instance",
                              side_effect=self._open_instance),
            mock.patch.object(
                launch, "mark_gpu_wrapper_returned",
                side_effect=mark or (lambda _token: True)),
            mock.patch.object(launch, "disarm_gpu_launch", side_effect=disarm),
            mock.patch.object(
                launch, "record_gpu_stop_request",
                side_effect=record_stop or (lambda _token: True)),
            mock.patch.object(launch.subprocess, "Popen", side_effect=popen),
            mock.patch.object(launch.discord, "start_session",
                              side_effect=self._announce_presence),
            mock.patch.object(launch.xbl_presence, "start_session",
                              side_effect=self._announce_xbl_presence),
            mock.patch.object(launch, "info"),
            mock.patch.object(launch, "ok"),
            mock.patch.object(launch, "warn"),
        )
        with ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            # Keep the active mocks reachable: the offline-mode tests assert on
            # what the auth steps were told, not only on the launch result.
            self.launch_mocks = {
                name: getattr(launch, name)
                for name in ("warn", "info", "ok", "wine_reg_set_refresh_token",
                             "wine_reg_remove_refresh_token",
                             "ensure_login_deps", "xbl_preauth",
                             "hide_signin_button", "apply_branding",
                             "msa_refresh", "seed_default_servers",
                             "_prefix_stably_idle_after_wrapper",
                             "install_gameinput", "proton_umu_cmd",
                             "bump_stack_reserve")
            }
            self.launch_mocks["msal_flights.start"] = launch.msal_flights.start
            return launch._launch_once(lock_fds=lock_fds,
                                       on_started=on_started,
                                       notices=notices, editor=editor,
                                       **({"legacy": legacy} if legacy
                                          else {}))

    def _open_instance(self, *args, **kwargs):
        self.instance_calls = getattr(self, "instance_calls", [])
        self.instance_calls.append((args, kwargs))
        return launch._InstanceSession()

    def _power_readable(self, slot):
        self.nvml_asked = getattr(self, "nvml_asked", []) + [slot]
        return getattr(self, "nvml_power", None)

    def _configure_locales(self, env):
        self.locales_env = dict(env)
        env.update(getattr(self, "locales_update", {}))
        return None

    def _before_launch(self, _settings):
        self.options_calls.append("before_launch")
        return "release", "1.26.52.3"

    def _announce_presence(self, *args, **kwargs):
        self.presence_calls.append((args, kwargs))
        return self.presence

    def _announce_xbl_presence(self, *args, **kwargs):
        self.xbl_calls.append((args, kwargs))
        return self.xbl

    def _warnings(self):
        return [str(call.args[0])
                for call in self.launch_mocks["warn"].call_args_list
                if call.args]


class GraphicsEngineLaunchTests(ReadyLaunchHarness, unittest.TestCase):
    def test_managed_install_finishes_before_graphics_validation(self):
        calls = []
        with mock.patch.object(launch, "active_prefix",
                               return_value=Path("/tmp/bol-prefix")), \
                mock.patch.object(
                    launch, "prefix_processes",
                    side_effect=lambda _prefix: calls.append("idle") or []), \
                mock.patch.object(launch, "custom_proton", return_value=False), \
                mock.patch.object(launch, "ensure_winegdk",
                                  side_effect=lambda: calls.append("install")), \
                mock.patch.object(launch, "_prepare_graphics_engine",
                                  side_effect=lambda: calls.append("graphics")):
            launch._prepare_launch_engine()
        self.assertEqual(calls, ["idle", "install", "graphics"])

    def test_corrected_engine_is_installed_before_session_safety_check(self):
        calls = []

        def stop_after_safety():
            calls.append("safety")
            raise launch.BolError("stop after order check")

        with tempfile.TemporaryDirectory() as directory:
            content = Path(directory)
            (content / "Minecraft.Windows.exe").write_bytes(b"MZ")
            with mock.patch.object(
                    launch, "load_settings",
                    return_value={"game_dir": str(content)}), \
                    mock.patch.object(launch, "CONTENT", content), \
                    mock.patch.object(launch, "proton_path",
                                      return_value=Path("/tmp/engine")), \
                    mock.patch.object(
                        launch, "_prepare_launch_engine",
                        side_effect=lambda: calls.append("engine")), \
                    mock.patch.object(
                        launch, "retire_idle_current_boot_marker",
                        side_effect=lambda: calls.append("retire")), \
                    mock.patch.object(
                        launch, "require_safe_graphics_session",
                        side_effect=stop_after_safety):
                with self.assertRaisesRegex(launch.BolError, "order check"):
                    launch._launch_once()
        self.assertEqual(calls, ["engine", "retire", "safety"])

    def test_rejected_managed_install_never_reaches_graphics_or_wine(self):
        with mock.patch.object(launch, "active_prefix",
                               return_value=Path("/tmp/bol-prefix")), \
                mock.patch.object(launch, "prefix_processes",
                                  return_value=[]) as processes, \
                mock.patch.object(launch, "custom_proton", return_value=False), \
                mock.patch.object(launch, "ensure_winegdk",
                                  side_effect=launch.BolError("stale r10")), \
                mock.patch.object(launch, "_prepare_graphics_engine") as graphics, \
                mock.patch.object(launch, "patch_proton") as patch:
            with self.assertRaisesRegex(launch.BolError, "stale r10"):
                launch._prepare_launch_engine()
        processes.assert_called_once_with(Path("/tmp/bol-prefix"))
        graphics.assert_not_called()
        patch.assert_not_called()

    def test_running_prefix_is_refused_not_killed(self):
        with mock.patch.object(launch, "active_prefix",
                               return_value=Path("/tmp/bol-prefix")), \
                mock.patch.object(launch, "prefix_processes",
                                  return_value=[12, 34]), \
                mock.patch.object(launch, "ensure_winegdk") as install:
            with self.assertRaisesRegex(launch.BolError, "already active"):
                launch._prepare_launch_engine()
        install.assert_not_called()

    def test_managed_engine_activates_compatible_variant(self):
        engine = Path("/tmp/GDK-Proton-xuser")
        with mock.patch.object(launch, "custom_proton", return_value=False), \
                mock.patch.object(launch, "proton_path", return_value=engine), \
                mock.patch.object(launch, "prepare_universal_vkd3d",
                                  return_value=("nv-dgc", True)) as prepare, \
                mock.patch.object(launch, "info"):
            self.assertEqual(launch._prepare_graphics_engine(), "nv-dgc")
        prepare.assert_called_once_with(engine, launch.WINEGDK_BUILD_REV)

    def test_user_supplied_engine_is_never_rewritten(self):
        with mock.patch.object(launch, "custom_proton", return_value=True), \
                mock.patch.object(launch, "prepare_universal_vkd3d") as prepare:
            self.assertIsNone(launch._prepare_graphics_engine())
        prepare.assert_not_called()

    def test_managed_engine_validation_error_is_visible(self):
        with mock.patch.object(launch, "custom_proton", return_value=False), \
                mock.patch.object(launch, "proton_path",
                                  return_value=Path("/tmp/engine")), \
                mock.patch.object(launch, "prepare_universal_vkd3d",
                                  side_effect=launch.BolError(
                                      "engine revision mismatch")), \
                mock.patch.object(launch, "die",
                                  side_effect=launch.BolError) as die:
            with self.assertRaises(launch.BolError):
                launch._prepare_graphics_engine()
        die.assert_called_once_with("engine revision mismatch")

    def test_raw_va_workaround_preserves_user_vkd3d_options(self):
        env = {"VKD3D_CONFIG": "breadcrumbs;single_queue"}
        launch._require_vkd3d_config(env, "force_raw_va_cbv")
        self.assertEqual(
            env["VKD3D_CONFIG"],
            "breadcrumbs,single_queue,force_raw_va_cbv",
        )

    def test_raw_va_workaround_is_idempotent(self):
        env = {"VKD3D_CONFIG": "force_raw_va_cbv,breadcrumbs"}
        launch._require_vkd3d_config(env, "force_raw_va_cbv")
        self.assertEqual(env["VKD3D_CONFIG"],
                         "force_raw_va_cbv,breadcrumbs")

    def test_ray_tracing_is_on_unless_settings_say_otherwise(self):
        env = {"VKD3D_CONFIG": "force_raw_va_cbv"}
        launch._configure_ray_tracing(env, {})
        self.assertEqual(env["VKD3D_CONFIG"], "force_raw_va_cbv")

    def test_ray_tracing_clears_an_inherited_nodxr(self):
        # A VKD3D_CONFIG exported by the session must not quietly hide the
        # Ray Traced graphics mode the switch says is available.
        env = {"VKD3D_CONFIG": "nodxr;breadcrumbs"}
        launch._configure_ray_tracing(env, {"ray_tracing": True})
        self.assertEqual(env["VKD3D_CONFIG"], "breadcrumbs")

    def test_ray_tracing_off_leaves_no_empty_vkd3d_config(self):
        env = {"VKD3D_CONFIG": "nodxr"}
        launch._configure_ray_tracing(env, {"ray_tracing": True})
        self.assertNotIn("VKD3D_CONFIG", env)

    def test_disabled_ray_tracing_keeps_the_other_vkd3d_options(self):
        env = {"VKD3D_CONFIG": "force_raw_va_cbv"}
        launch._configure_ray_tracing(env, {"ray_tracing": False})
        self.assertEqual(env["VKD3D_CONFIG"], "force_raw_va_cbv,nodxr")

    def test_disabled_ray_tracing_is_idempotent(self):
        env = {"VKD3D_CONFIG": "nodxr,force_raw_va_cbv"}
        launch._configure_ray_tracing(env, {"ray_tracing": False})
        self.assertEqual(env["VKD3D_CONFIG"], "nodxr,force_raw_va_cbv")

    def test_x11_neutralises_inherited_winewayland_and_enables_noopwr(self):
        env = {"PROTON_ENABLE_WAYLAND": "1"}
        launch._configure_runtime_compat(
            env, {}, "x11", True, host_env={"PROTON_ENABLE_WAYLAND": "1"},
            steam_deck=False,
        )
        self.assertEqual(env["PROTON_ENABLE_WAYLAND"], "0")
        self.assertEqual(env["WINE_DISABLE_VULKAN_OPWR"], "1")

    def test_native_x11_does_not_enable_wayland_presentation_workaround(self):
        env = {}
        launch._configure_runtime_compat(
            env, {}, "x11", False, host_env={}, steam_deck=False,
        )
        self.assertNotIn("WINE_DISABLE_VULKAN_OPWR", env)

    def test_wayland_backend_is_not_forced_back_to_x11(self):
        env = {}
        launch._configure_runtime_compat(
            env, {}, "wayland", True, host_env={}, steam_deck=False,
        )
        self.assertNotIn("PROTON_ENABLE_WAYLAND", env)

    def test_non_steam_launch_prefers_sdl_controller_mapping(self):
        env = {}
        launch._configure_runtime_compat(
            env, {}, "x11", False, host_env={}, steam_deck=False,
        )
        self.assertEqual(env["PROTON_PREFER_SDL"], "1")
        self.assertNotIn("PROTON_DISABLE_HIDRAW", env)

    def test_steam_launch_leaves_input_mapping_to_steam(self):
        env = {}
        launch._configure_runtime_compat(
            env, {}, "x11", False,
            host_env={
                "SteamGameId": "1234567890",
                "SteamVirtualGamepadInfo": "/run/user/1000/steam-input",
            },
            steam_deck=False,
        )
        self.assertNotIn("PROTON_PREFER_SDL", env)
        self.assertEqual(
            set(env["PROTON_DISABLE_HIDRAW"].split(",")),
            {
                "0x054C/0x05C4",
                "0x054C/0x09CC",
                "0x054C/0x0BA0",
                "0x054C/0x0CE6",
                "0x054C/0x0DF2",
            },
        )

    def test_steam_virtual_gamepad_without_app_id_keeps_steam_input(self):
        gamepad_info = "/run/user/1000/steam-virtual-gamepad-info"
        env = {"SteamVirtualGamepadInfo_Proton": gamepad_info}
        launch._configure_runtime_compat(
            env, {}, "x11", False, host_env=dict(env), steam_deck=False,
        )
        self.assertNotIn("PROTON_PREFER_SDL", env)
        self.assertIn("0x054C/0x0DF2", env["PROTON_DISABLE_HIDRAW"])
        self.assertEqual(env["SteamVirtualGamepadInfo_Proton"],
                         gamepad_info)

    def test_steam_sony_filter_replaces_global_value_and_spares_non_sony(self):
        env = {"PROTON_DISABLE_HIDRAW": "1"}
        launch._configure_runtime_compat(
            env, {}, "x11", False,
            host_env={
                "SteamGameId": "1234567890",
                "SteamVirtualGamepadInfo_Proton":
                    "/run/user/1000/steam-input",
                "PROTON_DISABLE_HIDRAW": "1",
            },
            steam_deck=False,
        )
        sony_ids = env["PROTON_DISABLE_HIDRAW"]
        self.assertIn("0x054C/0x0DF2", sony_ids)
        self.assertNotIn("0x045E/", sony_ids)  # Microsoft/Xbox
        self.assertNotIn("0x057E/", sony_ids)  # Nintendo
        self.assertNotEqual(sony_ids, "1")

    def test_empty_steam_markers_do_not_disable_standalone_sdl_input(self):
        env = {}
        launch._configure_runtime_compat(
            env, {}, "x11", False,
            host_env={
                "SteamGameId": "0",
                "SteamAppId": "",
                "SteamVirtualGamepadInfo": " ",
                "SteamVirtualGamepadInfo_Proton": "",
            },
            steam_deck=False,
        )
        self.assertEqual(env["PROTON_PREFER_SDL"], "1")

    def test_steam_app_id_without_virtual_gamepad_uses_sdl_fallback(self):
        env = {}
        launch._configure_runtime_compat(
            env, {}, "x11", False,
            host_env={
                "SteamGameId": "1234567890",
                "SteamAppId": "1234567890",
                "STEAM_COMPAT_CLIENT_INSTALL_PATH": "/opt/steam",
            },
            steam_deck=False,
        )
        self.assertEqual(env["PROTON_PREFER_SDL"], "1")
        self.assertNotIn("PROTON_DISABLE_HIDRAW", env)

    def test_steam_ignore_list_alone_keeps_steam_input(self):
        # PROTON_PREFER_SDL turns on the engine's sdlinput setting, which
        # deletes this list: the game would read the Deck's own controller,
        # without the Steam Input remaps of its back buttons (#389).
        env = {}
        launch._configure_runtime_compat(
            env, {}, "x11", False,
            host_env={
                "SteamAppId": "2716672805",
                "SDL_GAMECONTROLLER_IGNORE_DEVICES": "0x28de/0x1205",
                "SDL_GAMECONTROLLER_ALLOW_STEAM_VIRTUAL_GAMEPAD": "1",
            },
            steam_deck=True,
        )
        self.assertNotIn("PROTON_PREFER_SDL", env)
        self.assertIn("0x054C/0x0DF2", env["PROTON_DISABLE_HIDRAW"])

    def test_empty_steam_ignore_list_keeps_the_sdl_fallback(self):
        env = {}
        launch._configure_runtime_compat(
            env, {}, "x11", False,
            host_env={"SDL_GAMECONTROLLER_IGNORE_DEVICES": " "},
            steam_deck=False,
        )
        self.assertEqual(env["PROTON_PREFER_SDL"], "1")

    def test_winewayland_uses_sdl_even_with_virtual_steam_gamepad(self):
        env = {
            "SteamVirtualGamepadInfo_Proton":
                "/run/user/1000/steam-input",
            "PROTON_DISABLE_HIDRAW": "1",
            "PROTON_NO_STEAMINPUT": "0",
        }
        launch._configure_runtime_compat(
            env, {}, "wayland", True, host_env=dict(env), steam_deck=False,
        )
        self.assertEqual(env["PROTON_PREFER_SDL"], "1")
        self.assertNotIn("PROTON_DISABLE_HIDRAW", env)
        self.assertNotIn("PROTON_NO_STEAMINPUT", env)

    def test_steam_deck_disables_wine_window_decoration(self):
        env = {}
        launch._configure_runtime_compat(
            env, {}, "x11", True, host_env={"SteamDeck": "1"},
            steam_deck=True,
        )
        self.assertEqual(env["PROTON_NO_WM_DECORATION"], "1")

    def test_legacy_renderer_uses_supported_opengl_fallback(self):
        env = {}
        launch._configure_runtime_compat(
            env, {"renderer": "opengl"}, "x11", False, host_env={},
            steam_deck=False,
        )
        self.assertEqual(env["PROTON_USE_WINED3D"], "1")

    def test_normal_launch_does_not_enable_proton_debug_log(self):
        env = {
            "PROTON_LOG": "1",
            "PROTON_LOG_DIR": "/tmp/inherited-logs",
            "WINEDEBUG": "trace+all",
        }
        launch._configure_runtime_compat(
            env, {}, "x11", False, diagnostics=False,
            host_env=dict(env),
            steam_deck=False,
        )
        self.assertNotIn("PROTON_LOG", env)
        self.assertNotIn("PROTON_LOG_DIR", env)
        # Everything off but the line naming the graphics card (#333), the
        # one an exception nothing handled ends the game on (#486), and the
        # loader's errors, which name a DLL missing from the game (#524).
        self.assertEqual(env["WINEDEBUG"],
                         "-all,err+seh,err+module,+vkdevice")

    def test_diagnostics_keep_errors_without_hot_gdk_traces(self):
        env = {"WINEDEBUG": "trace+all"}
        with mock.patch.object(launch, "LOGS", Path("/tmp/bol-logs")):
            launch._configure_runtime_compat(
                env, {}, "x11", False, diagnostics=True,
                host_env=dict(env),
                steam_deck=False,
            )
        self.assertEqual(env["PROTON_LOG"], "1")
        self.assertEqual(env["PROTON_LOG_DIR"], "/tmp/bol-logs")
        self.assertIn("+gdkc", env["WINEDEBUG"])
        self.assertIn("trace-gdkc", env["WINEDEBUG"])
        self.assertIn("+xgameruntime", env["WINEDEBUG"])
        self.assertIn("trace-xgameruntime", env["WINEDEBUG"])
        self.assertNotIn("trace+gdkc", env["WINEDEBUG"])
        self.assertNotIn("trace+xgameruntime", env["WINEDEBUG"])
        self.assertNotIn("trace+all", env["WINEDEBUG"])
        self.assertTrue(env["WINEDEBUG"].endswith(",+vkdevice"))

    def test_managed_graphics_cache_is_persistent_and_private(self):
        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / "profile"
            env = {}
            with mock.patch.object(launch, "DATA", data):
                launch._configure_graphics_cache(env, managed_engine=True)

            cache = data / "graphics-cache"
            self.assertTrue(cache.is_dir())
            self.assertEqual(cache.stat().st_mode & 0o777, 0o700)
            self.assertEqual(env["VKD3D_SHADER_CACHE_PATH"], str(cache))
            self.assertEqual(env["DXVK_SHADER_CACHE_PATH"], str(cache))

    def test_custom_engine_keeps_its_own_graphics_cache_settings(self):
        with tempfile.TemporaryDirectory() as td:
            data = Path(td) / "profile"
            env = {
                "VKD3D_SHADER_CACHE_PATH": "/custom/vkd3d",
                "DXVK_SHADER_CACHE_PATH": "/custom/dxvk",
            }
            with mock.patch.object(launch, "DATA", data):
                launch._configure_graphics_cache(env, managed_engine=False)

            self.assertFalse((data / "graphics-cache").exists())
            self.assertEqual(
                env["VKD3D_SHADER_CACHE_PATH"], "/custom/vkd3d")
            self.assertEqual(env["DXVK_SHADER_CACHE_PATH"], "/custom/dxvk")

    def test_inherited_compat_values_cannot_disable_automatic_defaults(self):
        env = {
            "PROTON_ENABLE_WAYLAND": "1",
            "WINE_DISABLE_VULKAN_OPWR": "0",
            "PROTON_PREFER_SDL": "0",
            "PROTON_DISABLE_HIDRAW": "0x1234/0x5678",
            "PROTON_NO_WM_DECORATION": "0",
            "PROTON_USE_WINED3D": "0",
        }
        launch._configure_runtime_compat(
            env, {"renderer": "opengl"}, "x11", True,
            host_env=dict(env), steam_deck=True,
        )
        self.assertEqual(env["PROTON_ENABLE_WAYLAND"], "0")
        self.assertEqual(env["WINE_DISABLE_VULKAN_OPWR"], "1")
        self.assertEqual(env["PROTON_PREFER_SDL"], "1")
        self.assertNotIn("PROTON_DISABLE_HIDRAW", env)
        self.assertEqual(env["PROTON_NO_WM_DECORATION"], "1")
        self.assertEqual(env["PROTON_USE_WINED3D"], "1")

    def test_steam_input_removes_inherited_sdl_preference(self):
        env = {
            "PROTON_PREFER_SDL": "1",
            "PROTON_NO_STEAMINPUT": "1",
        }
        launch._configure_runtime_compat(
            env, {}, "x11", False,
            host_env={
                "SteamGameId": "1234567890",
                "SteamVirtualGamepadInfo_Proton":
                    "/run/user/1000/steam-input",
                "PROTON_PREFER_SDL": "1",
                "PROTON_NO_STEAMINPUT": "1",
            },
            steam_deck=False,
        )
        self.assertNotIn("PROTON_PREFER_SDL", env)
        self.assertNotIn("PROTON_NO_STEAMINPUT", env)

    def test_each_launch_discards_only_previous_proton_session_logs(self):
        with tempfile.TemporaryDirectory() as td:
            logs = Path(td)
            stale = (
                logs / "proton.log",
                logs / "steam-0.log",
                logs / "steam-umu-default.log",
            )
            for path in stale:
                path.write_text("stale crash")
            minecraft = logs / "minecraft.log"
            minecraft.write_text("keep until launch truncates it")
            unrelated = logs / "native-login.log"
            unrelated.write_text("keep")

            with mock.patch.object(launch, "LOGS", logs):
                launch._clear_previous_proton_logs()

            self.assertTrue(all(not path.exists() for path in stale))
            self.assertTrue(minecraft.exists())
            self.assertTrue(unrelated.exists())

    def test_custom_environment_still_has_final_precedence(self):
        with tempfile.TemporaryDirectory() as td:
            env = {}
            launch._configure_runtime_compat(
                env, {"renderer": "opengl"}, "x11", True, host_env={},
                steam_deck=True,
            )
            with mock.patch.object(launch, "DATA", Path(td)):
                launch._configure_graphics_cache(env, managed_engine=True)
            launch.apply_custom_env(
                env,
                "PROTON_ENABLE_WAYLAND=1 WINE_DISABLE_VULKAN_OPWR=0 "
                "PROTON_PREFER_SDL=0 PROTON_DISABLE_HIDRAW=0 "
                "PROTON_NO_WM_DECORATION=0 PROTON_USE_WINED3D=0 "
                "VKD3D_SHADER_CACHE_PATH=0 "
                "DXVK_SHADER_CACHE_PATH=/custom/dxvk",
            )
        self.assertEqual(env["PROTON_ENABLE_WAYLAND"], "1")
        self.assertEqual(env["WINE_DISABLE_VULKAN_OPWR"], "0")
        self.assertEqual(env["PROTON_PREFER_SDL"], "0")
        self.assertEqual(env["PROTON_DISABLE_HIDRAW"], "0")
        self.assertEqual(env["PROTON_NO_WM_DECORATION"], "0")
        self.assertEqual(env["PROTON_USE_WINED3D"], "0")
        self.assertEqual(env["VKD3D_SHADER_CACHE_PATH"], "0")
        self.assertEqual(env["DXVK_SHADER_CACHE_PATH"], "/custom/dxvk")

    def test_launcher_owned_override_is_warned_about_but_still_applied(self):
        # The Advanced field keeps the final word by design; the warning only
        # makes the override visible so a crash is traceable to it (#134).
        env = {}
        with mock.patch.object(launch, "warn") as warn:
            launch.apply_custom_env(env, "PROTON_USE_WINED3D=1")
            launch._warn_custom_env_overrides("PROTON_USE_WINED3D=1")
        self.assertEqual(env["PROTON_USE_WINED3D"], "1")
        warn.assert_called_once()
        message = warn.call_args[0][0]
        self.assertIn("PROTON_USE_WINED3D", message)
        self.assertIn("Legacy compatibility renderer", message)

    def test_unowned_custom_variables_are_not_warned_about(self):
        with mock.patch.object(launch, "warn") as warn:
            launch._warn_custom_env_overrides("MANGOHUD=1 DXVK_HUD=fps")
        warn.assert_not_called()

    def test_each_overridden_variable_is_named_once(self):
        with mock.patch.object(launch, "warn") as warn:
            launch._warn_custom_env_overrides(
                "PROTON_LOG=1 MANGOHUD=1 PROTON_LOG=0 PROTON_PREFER_SDL=0")
        self.assertEqual(warn.call_count, 2)
        named = " ".join(call[0][0] for call in warn.call_args_list)
        self.assertIn("PROTON_LOG", named)
        self.assertIn("PROTON_PREFER_SDL", named)

    def test_override_warning_survives_an_unparsable_field(self):
        # custom_env_keys must stay silent on bad syntax: apply_custom_env
        # already reports it, and warning twice for one typo is noise.
        with mock.patch.object(launch, "warn") as warn:
            launch._warn_custom_env_overrides('PROTON_LOG="1')
        warn.assert_not_called()

    def test_gnutls_priority_override_is_never_exported(self):
        """Regression for issue #48: exporting GNUTLS_SYSTEM_PRIORITY_FILE
        makes Wine's secur32 abandon its version-capped GnuTLS priority and
        negotiate TLS 1.3, which this Wine's schannel does not support. Every
        in-game WinHTTP TLS connection (including the XSAPI RTA WebSocket that
        MPSD session writes depend on) then dies post-handshake, and Friends
        worlds fail with "world is full". The launch environment must not
        carry the variable, even when it is inherited."""
        observed = {}

        class Process:
            @staticmethod
            def wait(timeout):
                return 0

        def popen(*_args, **kwargs):
            observed.update(kwargs)
            return Process()

        with tempfile.TemporaryDirectory() as td:
            self._exercise_ready_launch(
                Path(td),
                popen,
                lambda: "owned-token",
                lambda _token: True,
                umu_env={
                    "GNUTLS_SYSTEM_PRIORITY_FILE": "/stale/gnutls.cfg",
                    "GNUTLS_SYSTEM_PRIORITY_FAIL_ON_INVALID": "0",
                },
            )

        self.assertIn("env", observed)
        self.assertNotIn("GNUTLS_SYSTEM_PRIORITY_FILE", observed["env"])
        self.assertNotIn("GNUTLS_SYSTEM_PRIORITY_FAIL_ON_INVALID",
                         observed["env"])

    def _launch_env(self, **kwargs):
        observed = {}

        class Process:
            @staticmethod
            def wait(timeout):
                return 0

        def popen(*_args, **popen_kwargs):
            observed.update(popen_kwargs)
            return Process()

        with tempfile.TemporaryDirectory() as td:
            self._exercise_ready_launch(Path(td), popen,
                                        lambda: "owned-token",
                                        lambda _token: True, **kwargs)
        return observed["env"]

    def test_mangohud_power_field_is_off_where_the_driver_has_none(self):
        # #395: MANGOHUD=1 from the custom environment, an NVIDIA driver
        # with no power reading: MangoHud gets its power field turned off.
        self.nvml_power = False
        env = self._launch_env(extra_settings={"custom_env": "MANGOHUD=1"})
        self.assertEqual(env["MANGOHUD_CONFIG"], "read_cfg,gpu_power=0")
        self.assertEqual(self.nvml_asked, [None])

    def test_mangohud_inherited_from_the_launcher_counts_too(self):
        # A Flatpak player sets it with `flatpak override --env=MANGOHUD=1`;
        # the game's environment starts from the launcher's (proton_umu_cmd).
        self.nvml_power = False
        env = self._launch_env(
            umu_env={"MANGOHUD": "1", "MANGOHUD_CONFIG": "fps,vram"})
        self.assertEqual(env["MANGOHUD_CONFIG"], "fps,vram,gpu_power=0")

    def test_mangohud_config_untouched_where_power_is_read(self):
        self.nvml_power = True
        env = self._launch_env(extra_settings={"custom_env": "MANGOHUD=1"})
        self.assertNotIn("MANGOHUD_CONFIG", env)

    def test_no_driver_question_without_mangohud(self):
        self.nvml_power = False
        env = self._launch_env()
        self.assertNotIn("MANGOHUD_CONFIG", env)
        self.assertEqual(getattr(self, "nvml_asked", []), [])

    def test_gpu_safety_failure_allows_engine_update_but_blocks_wine(self):
        with tempfile.TemporaryDirectory() as td:
            game = Path(td)
            (game / "Minecraft.Windows.exe").write_bytes(b"MZ")
            with mock.patch.object(launch, "load_settings",
                                   return_value={"game_dir": str(game)}), \
                    mock.patch.object(launch, "proton_path",
                                      return_value=Path("/tmp/engine")), \
                    mock.patch.object(
                        launch, "retire_idle_current_boot_marker"
                    ), \
                    mock.patch.object(
                        launch, "require_safe_graphics_session",
                        side_effect=launch.BolError("unsafe GPU")), \
                    mock.patch.object(launch, "_prepare_launch_engine") as prep, \
                    mock.patch.object(launch, "boot_prefix") as boot:
                with self.assertRaisesRegex(launch.BolError, "unsafe GPU"):
                    launch._launch_once()
            prep.assert_called_once_with()
            boot.assert_not_called()

    def test_gpu_marker_wraps_the_only_game_process_and_clears_on_return(self):
        calls = []

        class Process:
            @staticmethod
            def wait(timeout):
                calls.append(("wait", timeout))
                return 0

        def arm():
            calls.append(("arm",))
            return "owned-token"

        def popen(*_args, **_kwargs):
            calls.append(("popen",))
            return Process()

        def disarm(token):
            calls.append(("disarm", token))
            return True

        def mark(token):
            calls.append(("mark-returned", token))
            return True

        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(
                self._exercise_ready_launch(
                    Path(td), popen, arm, disarm, mark=mark), 0)
        self.assertEqual(calls, [
            ("arm",),
            ("popen",),
            ("wait", 1),
            ("mark-returned", "owned-token"),
            ("disarm", "owned-token"),
        ])

    def test_game_wrapper_inherits_both_launch_lock_descriptors(self):
        observed = {}

        class Process:
            @staticmethod
            def wait(timeout):
                return 0

        def popen(*_args, **kwargs):
            observed.update(kwargs)
            return Process()

        with tempfile.TemporaryDirectory() as td:
            self._exercise_ready_launch(
                Path(td),
                popen,
                lambda: "owned-token",
                lambda _token: True,
                lock_fds=(71, 72),
            )

        self.assertEqual(observed["pass_fds"], (71, 72))

    def test_a_session_keeper_is_started_beside_the_game(self):
        # #580: in a Flatpak, what is left to answer for the game once its
        # launcher has gone.
        wrapper = mock.Mock(**{"wait.return_value": 0})
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(launch.sessionkeeper, "start") as started:
            self._exercise_ready_launch(
                Path(td), lambda *_a, **_k: wrapper, lambda: "owned-token",
                lambda _token: True)
        started.assert_called_once_with(wrapper, mock.ANY)

    def test_managed_launch_passes_persistent_graphics_cache(self):
        observed = {}

        class Process:
            @staticmethod
            def wait(timeout):
                return 0

        def popen(*_args, **kwargs):
            observed.update(kwargs)
            return Process()

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._exercise_ready_launch(
                root,
                popen,
                lambda: "owned-token",
                lambda _token: True,
            )

            cache = root / "data" / "graphics-cache"
            self.assertEqual(
                observed["env"]["VKD3D_SHADER_CACHE_PATH"], str(cache))
            self.assertEqual(
                observed["env"]["DXVK_SHADER_CACHE_PATH"], str(cache))
            self.assertTrue(cache.is_dir())

    def test_launch_hands_ray_tracing_to_the_game_by_default(self):
        """An inherited nodxr cannot silently remove the Ray Traced mode."""
        observed = {}

        class Process:
            @staticmethod
            def wait(timeout):
                return 0

        def popen(*_args, **kwargs):
            observed.update(kwargs)
            return Process()

        with tempfile.TemporaryDirectory() as td:
            self._exercise_ready_launch(
                Path(td),
                popen,
                lambda: "owned-token",
                lambda _token: True,
                umu_env={"VKD3D_CONFIG": "nodxr"},
            )

        self.assertEqual(observed["env"]["VKD3D_CONFIG"], "force_raw_va_cbv")

    @staticmethod
    def _successful_popen(observed):
        class Process:
            @staticmethod
            def wait(timeout):
                return 0

        def popen(*_args, **kwargs):
            observed.update(kwargs)
            return Process()

        return popen

    def test_xbox_preauth_failure_starts_offline_with_stage_and_action(self):
        """Unusable Xbox Live must not block single-player play (#160)."""
        observed = {}
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(
                    launch, "xbl_preauth_error_message",
                    return_value="Verify the account age, then try again."), \
                mock.patch.object(
                    launch, "xbl_preauth_diagnostic",
                    return_value={"stage": "sisu-multiplayer",
                                  "category": "age"}):
            self.assertEqual(
                self._exercise_ready_launch(
                    Path(td), self._successful_popen(observed),
                    lambda: "owned-token", lambda _token: True,
                    preauth=False,
                ),
                0,
            )

        notice = "\n".join(self._warnings())
        self.assertIn("stage: sisu-multiplayer", notice)
        self.assertIn("Verify the account age", notice)
        self.assertIn("offline mode", notice)
        # The account is linked, so the token still reaches the prefix: the
        # game may complete the sign-in itself once Xbox Live answers again.
        token_write = self.launch_mocks["wine_reg_set_refresh_token"]
        token_write.assert_called_once_with("refresh")

    def test_launch_without_a_microsoft_account_runs_offline(self):
        observed = {}
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(
                self._exercise_ready_launch(
                    Path(td), self._successful_popen(observed),
                    lambda: "owned-token", lambda _token: True,
                    account={},
                ),
                0,
            )

        self.assertIn("offline mode", "\n".join(self._warnings()))
        # Nothing to sign in with, so no token write and no Xbox Live round
        # trip: neither may stand between the player and their local worlds.
        self.launch_mocks["wine_reg_set_refresh_token"].assert_not_called()
        self.launch_mocks["xbl_preauth"].assert_not_called()
        self.launch_mocks["ensure_login_deps"].assert_not_called()
        self.assertNotIn("WINEGDK_PREAUTH_DEVICE", observed["env"])
        # A token an older release left in the prefix would have the
        # engine sign in on its own (#386): offline means it is gone.
        self.launch_mocks["wine_reg_remove_refresh_token"].assert_called_once()

    def test_xbox_live_turned_off_starts_signed_out_with_the_account_kept(self):
        """Settings ▸ Accounts can start Minecraft signed out while the
        account stays linked for the download (#531)."""
        observed = {}
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(launch, "msa_signed_in", return_value=True):
            self.assertEqual(
                self._exercise_ready_launch(
                    Path(td), self._successful_popen(observed),
                    lambda: "owned-token", lambda _token: True,
                    extra_settings={"xbl_sign_in": False},
                ),
                0,
            )
            game_log = (Path(td) / "logs" / "minecraft.log").read_text(
                encoding="utf-8")

        # The linked account goes nowhere near the game: no refresh, no
        # token in the prefix, no pre-auth, no presence.
        for name in ("msa_refresh", "wine_reg_set_refresh_token",
                     "ensure_login_deps", "xbl_preauth"):
            with self.subTest(step=name):
                self.launch_mocks[name].assert_not_called()
        self.assertEqual(self.xbl_calls, [])
        self.assertNotIn("WINEGDK_PREAUTH_DEVICE", observed["env"])
        # The token a launch with it on wrote is taken back out of the
        # prefix, or the engine would sign the game in on its own.
        self.launch_mocks["wine_reg_remove_refresh_token"].assert_called_once()
        # A choice, told as one: not a missing account, not a warning, and
        # not "your account is already linked" either.
        said = [str(call.args[0]) for call
                in self.launch_mocks["info"].call_args_list if call.args]
        self.assertIn(launch._XBOX_LIVE_OFF_NOTICE, said)
        self.assertIn("Starting Minecraft …", said)
        warned = "\n".join(self._warnings())
        self.assertNotIn("No Microsoft account is linked", warned)
        self.assertNotIn("offline mode", warned)
        self.assertIn("Xbox Live: turned off in Settings > Accounts", game_log)

    def test_education_is_kept_away_from_the_xbox_account(self):
        """Minecraft Education signs in with a school or work account of its
        own (#351): the Xbox account, its pre-auth, its presence and the
        Bedrock title-screen patches have nothing to do with it."""
        observed = {}
        manifest = ('<Package><Identity Name="Microsoft.MinecraftEducation'
                    'Edition" Version="1.26.3300.0" /></Package>')
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(
                self._exercise_ready_launch(
                    Path(td), self._successful_popen(observed),
                    lambda: "owned-token", lambda _token: True,
                    manifest=manifest,
                ),
                0,
            )

        for name in ("msa_refresh", "wine_reg_set_refresh_token",
                     "ensure_login_deps", "xbl_preauth",
                     "hide_signin_button", "apply_branding",
                     "seed_default_servers", "install_gameinput"):
            with self.subTest(step=name):
                self.launch_mocks[name].assert_not_called()
        self.assertEqual(self.xbl_calls, [])
        self.assertNotIn("WINEGDK_PREAUTH_DEVICE", observed["env"])
        # Not "offline mode": nothing is missing, the game signs in itself.
        self.assertNotIn("offline mode", "\n".join(self._warnings()))
        said = [str(call.args[0]) for call
                in self.launch_mocks["info"].call_args_list if call.args]
        self.assertIn(launch.EDUCATION_SIGNIN_NOTICE, said)
        # Its sign-in is kept out of Windows' account broker, which Wine
        # does not have, for as long as the game runs.
        start = self.launch_mocks["msal_flights.start"]
        start.assert_called_once()
        exe, pids, alive = start.call_args.args
        self.assertTrue(exe.endswith("Minecraft.Windows.exe"))
        self.assertTrue(callable(pids) and callable(alive))

    def test_bedrock_still_gets_the_xbox_account_and_its_patches(self):
        observed = {}
        manifest = ('<Package><Identity Name="Microsoft.MinecraftUWP" '
                    'Version="1.26.5203.0" /></Package>')
        with tempfile.TemporaryDirectory() as td:
            self._exercise_ready_launch(
                Path(td), self._successful_popen(observed),
                lambda: "owned-token", lambda _token: True,
                manifest=manifest,
            )

        self.launch_mocks["wine_reg_set_refresh_token"].assert_called_once()
        self.launch_mocks["xbl_preauth"].assert_called_once()
        self.launch_mocks["hide_signin_button"].assert_called_once()
        self.launch_mocks["apply_branding"].assert_called_once()
        self.launch_mocks["seed_default_servers"].assert_called_once()
        self.launch_mocks["install_gameinput"].assert_called_once()
        self.launch_mocks["msal_flights.start"].assert_not_called()

    def test_unusable_preauth_payload_is_withheld_from_the_engine(self):
        for preauth, expected in ((True, True), (False, False)):
            observed = {}
            with self.subTest(preauth=preauth), \
                    tempfile.TemporaryDirectory() as td:
                root = Path(td)
                cache = root / "data" / "winegdk-preauth"
                cache.mkdir(parents=True)
                (cache / "device.json").write_text("{}")
                self._exercise_ready_launch(
                    root, self._successful_popen(observed),
                    lambda: "owned-token", lambda _token: True,
                    preauth=preauth,
                )
                self.assertEqual(
                    "WINEGDK_PREAUTH_DEVICE" in observed["env"], expected)

    def test_gpu_marker_is_cleared_when_process_spawn_fails(self):
        calls = []

        def arm():
            calls.append("arm")
            return "owned-token"

        def popen(*_args, **_kwargs):
            calls.append("popen")
            raise OSError("spawn interrupted")

        def disarm(_token):
            calls.append("disarm")
            return True

        with tempfile.TemporaryDirectory() as td:
            with self.assertRaisesRegex(OSError, "spawn interrupted"):
                self._exercise_ready_launch(Path(td), popen, arm, disarm)
        self.assertEqual(calls, ["arm", "popen", "disarm"])

    def test_gpu_marker_remains_when_wrapper_returns_with_live_children(self):
        calls = []

        class Process:
            @staticmethod
            def wait(timeout):
                calls.append(("wait", timeout))
                return 0

        def arm():
            calls.append(("arm",))
            return "owned-token"

        def popen(*_args, **_kwargs):
            calls.append(("popen",))
            return Process()

        def disarm(token):
            calls.append(("disarm", token))
            return True

        def mark(token):
            calls.append(("mark-returned", token))
            return True

        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(self._exercise_ready_launch(
                Path(td), popen, arm, disarm, prefix_idle=False, mark=mark), 0)
        self.assertEqual(calls, [
            ("arm",),
            ("popen",),
            ("wait", 1),
            ("mark-returned", "owned-token"),
        ])

    def test_wrapper_return_requires_three_idle_rescans_without_killing(self):
        scans = [[91], [91], [], [], []]
        # The launcher's clock, not everyone's: a thread another test left
        # behind took one of these from time.monotonic now and then.
        clock = mock.Mock(**{"monotonic.side_effect": [0, 0.1, 0.2, 0.3, 0.4]})
        with mock.patch.object(launch, "active_prefix",
                               return_value=Path("/tmp/prefix")), \
                mock.patch.object(launch, "prefix_processes",
                                  side_effect=scans) as processes, \
                mock.patch.object(launch, "time", clock), \
                mock.patch.object(launch.os, "kill") as kill:
            self.assertTrue(launch._prefix_stably_idle_after_wrapper())
        self.assertEqual(processes.call_count, 5)
        kill.assert_not_called()


class DirectLaunchReadinessTests(unittest.TestCase):
    def test_missing_game_and_account_are_both_named(self):
        with mock.patch.object(launch, "load_settings", return_value={}), \
                mock.patch.object(launch, "msa_signed_in",
                                  return_value=False):
            pending = launch.direct_launch_readiness()

        self.assertEqual(len(pending), 2)
        self.assertIn("No Minecraft version is installed", pending[0])
        self.assertIn("No Microsoft account is linked", pending[1])

    def test_prepared_installation_has_nothing_pending(self):
        with tempfile.TemporaryDirectory() as td:
            content = Path(td)
            (content / "Minecraft.Windows.exe").write_bytes(b"MZ")
            with mock.patch.object(
                    launch, "load_settings",
                    return_value={"game_dir": str(content)}), \
                    mock.patch.object(launch, "msa_signed_in",
                                      return_value=True):
                self.assertEqual(launch.direct_launch_readiness(), [])

    def test_uninstalled_game_dir_is_reported_even_when_recorded(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(
                    launch, "load_settings",
                    return_value={"game_dir": str(Path(td) / "gone")}), \
                    mock.patch.object(launch, "msa_signed_in",
                                      return_value=True):
                pending = launch.direct_launch_readiness()

        self.assertEqual(len(pending), 1)
        self.assertIn("No Minecraft version is installed", pending[0])


class SingleWindowSessionTests(unittest.TestCase):
    """Game Mode shows one window, so the launcher steps aside — never out."""

    def test_gamescope_session_is_single_window(self):
        with mock.patch.object(launch, "in_gamescope_session",
                               return_value=True) as probe:
            self.assertTrue(launch.single_window_session({"DISPLAY": ":1"}))
        probe.assert_called_once_with({"DISPLAY": ":1"})

    def test_ordinary_desktop_session_is_not(self):
        with mock.patch.object(launch, "in_gamescope_session",
                               return_value=False):
            self.assertFalse(launch.single_window_session({}))

    def test_first_run_state_is_never_consulted(self):
        # Whether a version is installed decided the old skip-the-window
        # behaviour. Nothing about the session depends on it any more.
        with mock.patch.object(launch, "in_gamescope_session",
                               return_value=True), \
                mock.patch.object(
                    launch, "direct_launch_readiness",
                    side_effect=AssertionError(
                        "the session shape does not depend on first-run "
                        "state")):
            self.assertTrue(launch.single_window_session({}))


class SteamGameWindowTaggerTests(unittest.TestCase):
    """Issue #199: in Game Mode the game window needs Steam's own identity.

    Gamescope attributes a window either from its STEAM_GAME property or by
    walking the owning process up to Steam's reaper. Started through the
    Flatpak portal, Minecraft has neither, so the launcher stamps the property
    on the window itself once the game has opened it.
    """

    DECK_ENV = {"SteamAppId": "2716672805",
                "SteamGameId": "11668020851441139712"}
    GAME_EXE = "/games/1.26.44.3/Minecraft.Windows.exe"

    def _tagger(self, env=None, environ=None, single_window=True, tag=None,
                clock=None, deadline=180.0):
        return launch._steam_game_window_tagger(
            {"DISPLAY": ":1"} if env is None else env,
            self.GAME_EXE,
            environ=self.DECK_ENV if environ is None else environ,
            single_window=single_window,
            deadline=deadline,
            clock=(lambda: 0.0) if clock is None else clock,
            tag=tag)

    def test_the_window_is_tagged_with_the_inherited_application_id(self):
        calls = []

        def tag(app_id, wm_class, display=None, skip=()):
            calls.append((app_id, wm_class, display, set(skip)))
            return (20971521,)

        attempt = self._tagger(tag=tag)
        with mock.patch.object(launch, "info") as told:
            self.assertFalse(attempt())
        self.assertEqual(
            calls, [("2716672805", "minecraft.windows.exe", ":1", set())])
        self.assertIn("2716672805", told.call_args[0][0])

    def test_a_window_it_already_tagged_is_never_tagged_twice(self):
        skips = []

        def tag(_app_id, _wm_class, display=None, skip=()):
            skips.append(set(skip))
            return (20971521,) if not skip else ()

        attempt = self._tagger(tag=tag)
        with mock.patch.object(launch, "info") as told:
            attempt()
            attempt()
            attempt()
        self.assertEqual(skips, [set(), {20971521}, {20971521}])
        told.assert_called_once()

    def test_a_window_the_game_replaces_is_tagged_again(self):
        found = iter([(1,), (), (2,)])

        attempt = self._tagger(tag=lambda *_a, **_k: next(found))
        with mock.patch.object(launch, "info") as told:
            for _ in range(3):
                self.assertFalse(attempt())
        # Reported once: the second window is the same fact, not a new one.
        told.assert_called_once()

    def test_it_keeps_watching_until_the_game_opens_its_window(self):
        found = iter([(), (), (7,)])
        attempt = self._tagger(tag=lambda *_a, **_k: next(found))
        with mock.patch.object(launch, "info") as told, \
                mock.patch.object(launch, "warn") as complained:
            for _ in range(3):
                self.assertFalse(attempt())
        told.assert_called_once()
        complained.assert_not_called()

    def test_a_launch_that_never_opens_a_window_says_so_once(self):
        now = [0.0]
        attempt = self._tagger(tag=lambda *_a, **_k: (), clock=lambda: now[0],
                               deadline=180.0)
        with mock.patch.object(launch, "warn") as told:
            self.assertFalse(attempt())
            told.assert_not_called()
            now[0] = 181.0
            self.assertFalse(attempt())
            self.assertFalse(attempt())
        told.assert_called_once()
        self.assertIn("2716672805", told.call_args[0][0])

    def test_a_window_found_late_is_never_reported_as_missing(self):
        now = [0.0]
        found = iter([(), (7,), ()])
        attempt = self._tagger(tag=lambda *_a, **_k: next(found),
                               clock=lambda: now[0], deadline=10.0)
        with mock.patch.object(launch, "info"), \
                mock.patch.object(launch, "warn") as told:
            attempt()
            now[0] = 5.0
            attempt()
            now[0] = 60.0
            attempt()
        told.assert_not_called()

    def test_a_broken_x_connection_never_takes_the_launch_down(self):
        def explode(*_args, **_kwargs):
            raise OSError("display gone")

        attempt = self._tagger(tag=explode)
        with mock.patch.object(launch, "warn") as told:
            self.assertTrue(attempt())
        told.assert_called_once()

    def test_a_launch_steam_did_not_start_is_left_alone(self):
        for environ in ({}, {"SteamAppId": "0"}, {"SteamAppId": "default"}):
            with self.subTest(environ=environ):
                self.assertIsNone(self._tagger(environ=environ))

    def test_an_ordinary_desktop_session_is_left_alone(self):
        # Nothing there reads STEAM_GAME, and the window is presented anyway.
        self.assertIsNone(self._tagger(single_window=False))

    def test_a_launch_without_an_x_display_is_left_alone(self):
        for env in ({}, {"DISPLAY": "  "},
                    {"DISPLAY": ":1", "PROTON_ENABLE_WAYLAND": "1"}):
            with self.subTest(env=env):
                self.assertIsNone(self._tagger(env=env))

    def test_the_session_shape_is_probed_when_the_caller_does_not_say(self):
        with mock.patch.object(launch, "single_window_session",
                               return_value=False) as probe:
            self.assertIsNone(launch._steam_game_window_tagger(
                {"DISPLAY": ":1"}, self.GAME_EXE, environ=self.DECK_ENV))
        probe.assert_called_once_with()


class SteamWindowTaggingDuringLaunchTests(ReadyLaunchHarness,
                                          unittest.TestCase):
    """The tagger runs on the same tick that waits on the game process."""

    GAME_MODE = {"SteamAppId": "2716672805", "DISPLAY": ":1"}

    def _play(self, environ=None, extra_settings=None,
              gamescope_installed=False, attempts=(False, True)):
        """One launch whose game process stays up for `len(attempts)` ticks."""
        self.tagger_calls = []
        remaining = list(attempts)

        def attempt():
            self.tagger_calls.append("tried")
            return remaining.pop(0) if remaining else True

        ticks = [subprocess.TimeoutExpired("umu", 1)] * len(attempts) + [0]

        def popen(*_a, **_kw):
            proc = mock.Mock()

            def wait(timeout=None):
                tick = ticks.pop(0)
                if isinstance(tick, BaseException):
                    raise tick
                return tick

            proc.wait.side_effect = wait
            return proc

        factory = mock.Mock(return_value=attempt)
        which = (lambda name: "/usr/bin/gamescope"
                 if gamescope_installed else None)
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(
                    launch, "_steam_game_window_tagger", factory), \
                mock.patch.object(launch.shutil, "which", which), \
                mock.patch.object(
                    launch, "in_gamescope_session", return_value=False), \
                mock.patch.object(launch, "_screen_wh", return_value=None):
            self._exercise_ready_launch(
                Path(td), popen,
                arm=lambda: "owned-token",
                disarm=lambda _token: True,
                environ=self.GAME_MODE if environ is None else environ,
                extra_settings=extra_settings,
            )
        return factory

    def test_the_tagger_is_built_from_the_launch_env_and_the_game(self):
        factory = self._play()
        env, exe = factory.call_args[0]
        self.assertEqual(env["DISPLAY"], ":1")
        self.assertTrue(exe.endswith("Minecraft.Windows.exe"))

    def test_it_is_retried_every_tick_until_it_reports_it_is_finished(self):
        self._play(attempts=(False, False, True))
        self.assertEqual(len(self.tagger_calls), 3)

    def test_it_is_not_called_again_once_it_is_finished(self):
        self._play(attempts=(True, False, False))
        self.assertEqual(len(self.tagger_calls), 1)

    def test_a_gamescope_of_our_own_owns_its_windows_and_is_left_alone(self):
        # BOL_GAMESCOPE nests a compositor of our own: the game window lives
        # on its display, not on the session's, and it needs no Steam identity
        # to be presented there.
        factory = self._play(extra_settings={"gamescope": "1"},
                             gamescope_installed=True)
        factory.assert_not_called()
        self.assertEqual(self.tagger_calls, [])


class GamescopeSourceTests(ReadyLaunchHarness, unittest.TestCase):
    """The messages about gamescope name where its options came from: the
    Settings field goes first, and they named BOL_GAMESCOPE regardless."""

    def _said(self, settings, environ, installed):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(launch.shutil, "which",
                                  lambda name: "/usr/bin/gamescope"
                                  if installed and name == "gamescope"
                                  else None), \
                mock.patch.object(launch, "in_gamescope_session",
                                  return_value=False), \
                mock.patch.object(launch, "_screen_wh", return_value=None):
            self._exercise_ready_launch(
                Path(td),
                lambda *_a, **_kw: mock.Mock(**{"wait.return_value": 0}),
                arm=lambda: "owned-token", disarm=lambda _token: True,
                extra_settings=settings, environ=environ)
        said = [str(call.args[0]) for name in ("warn", "info")
                for call in self.launch_mocks[name].call_args_list
                if call.args]
        return [m for m in said if "gamescope" in m.lower()]

    def test_the_settings_field_is_named_when_it_asked(self):
        said = self._said({"gamescope": "-w 1280 -h 720"}, {}, installed=False)
        self.assertEqual(said, [
            "The Gamescope arguments field in Settings ▸ Advanced asks for "
            "gamescope, which isn't installed — ignored."])

    def test_the_variable_is_named_when_it_asked(self):
        said = self._said({}, {"BOL_GAMESCOPE": "1"}, installed=False)
        self.assertEqual(said, [
            "BOL_GAMESCOPE asks for gamescope, which isn't installed — "
            "ignored."])

    def test_the_field_goes_before_the_variable(self):
        said = self._said({"gamescope": "1"}, {"BOL_GAMESCOPE": "-f"},
                          installed=True)
        self.assertIn("Using gamescope, as the Gamescope arguments field in "
                      "Settings ▸ Advanced asks.", said)
        self.assertFalse([m for m in said if "BOL_GAMESCOPE" in m], said)

    def test_how_to_turn_it_off_names_the_same_place(self):
        self.assertEqual(
            launch._gamescope_source({"gamescope": "1"})[1],
            "empty the Gamescope arguments field in Settings ▸ Advanced")
        self.assertEqual(launch._gamescope_source({})[1],
                         "turn off BOL_GAMESCOPE")


class NoXDisplayLaunchTests(ReadyLaunchHarness, unittest.TestCase):
    """A Wayland desktop without XWayland gives the game no X display (#592).

    Wine's X11 driver does not load there and winewayland draws the game. The
    launcher set it up as an XWayland game all the same: Proton's Wayland
    support off, XWayland's frame pace, and a request to install XWayland.
    """

    WAYLAND = {"WAYLAND_DISPLAY": "wayland-0", "XDG_RUNTIME_DIR": "/run/u"}

    def _play(self, environ, settings=None, driver_problem=None,
              diagnosis=(), gamescope=False):
        started = []

        def popen(cmd, **options):
            started.append((cmd, options["env"]))
            process = mock.Mock()
            process.wait.return_value = 0
            return process

        which = launch.shutil.which
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(
                    launch, "engine_wayland_driver_problem",
                    return_value=driver_problem), \
                mock.patch.object(
                    launch.shutil, "which",
                    side_effect=lambda name, *a, **k: (
                        ("/usr/bin/gamescope" if gamescope else None)
                        if name == "gamescope" else which(name, *a, **k))), \
                mock.patch.object(
                    launch, "_configure_frame_rate_limit") as limit:
            self._exercise_ready_launch(
                Path(td), popen, lambda: "token", lambda _token: True,
                environ=environ, extra_settings=settings,
                diagnosis=diagnosis)
        self.pace = limit.call_args.kwargs
        self.said = [str(call.args[0])
                     for call in self.launch_mocks["info"].call_args_list]
        self.assertEqual(len(started), 1)
        return started[0]

    def _window_line(self):
        lines = [line for line in self.said if line.startswith("Game window")]
        self.assertEqual(len(lines), 1, self.said)
        return lines[0]

    def test_the_game_is_set_up_for_wayland(self):
        for asked in (None, "auto", "x11", "wayland"):
            with self.subTest(asked=asked):
                _cmd, env = self._play(
                    self.WAYLAND, {"input_backend": asked} if asked else None)
                self.assertEqual(env["PROTON_ENABLE_WAYLAND"], "1")
                self.assertEqual(env["WAYLAND_DISPLAY"], "wayland-0")
                self.assertNotIn("DISPLAY", env)
                self.assertNotIn("WINE_DISABLE_VULKAN_OPWR", env)
                # The frame pace of the driver that really draws.
                self.assertTrue(self.pace["winewayland"])
                self.assertFalse(self.pace["xwayland"])
                self.assertIn("no X display", self._window_line())
                # Nothing for the player to install or to choose.
                self.assertEqual(
                    [line for line in self._warnings()
                     if "ayland" in line], [])

    def test_an_x_display_keeps_xwayland(self):
        _cmd, env = self._play({**self.WAYLAND, "DISPLAY": ":0"})
        self.assertEqual(env["PROTON_ENABLE_WAYLAND"], "0")
        self.assertEqual(env["DISPLAY"], ":0")
        self.assertTrue(self.pace["xwayland"])
        self.assertIn("XWayland, on this Wayland desktop",
                      self._window_line())

    def test_a_display_from_the_custom_environment_counts(self):
        _cmd, env = self._play(self.WAYLAND, {"custom_env": "DISPLAY=:7"})
        self.assertEqual(env["PROTON_ENABLE_WAYLAND"], "0")
        self.assertEqual(env["DISPLAY"], ":7")
        self.assertFalse(any("without X DISPLAY" in line
                             for line in self._warnings()))

    def test_the_launcher_s_gamescope_is_an_x_display(self):
        cmd, env = self._play(self.WAYLAND, {"gamescope": "-f"},
                              gamescope=True)
        self.assertEqual(cmd[0], "gamescope")
        self.assertEqual(env["PROTON_ENABLE_WAYLAND"], "0")
        self.assertTrue(self.pace["xwayland"])
        self.assertEqual(self._window_line(),
                         "Game window: X11, in gamescope.")
        self.assertFalse(any("without X DISPLAY" in line
                             for line in self._warnings()))

    def test_an_engine_without_the_driver_still_needs_xwayland(self):
        _cmd, env = self._play(self.WAYLAND, driver_problem="No driver.")
        self.assertEqual(env["PROTON_ENABLE_WAYLAND"], "0")
        self.assertIn("No driver.", self._warnings())
        self.assertIn("Wayland session without X DISPLAY — install XWayland.",
                      self._warnings())

    def test_a_window_that_fails_to_open_is_not_sent_to_x11(self):
        broken = ["Wine prefix broken (Wine couldn't open a window)."]
        self._play(self.WAYLAND, diagnosis=broken)
        failed = [line for line in self._warnings()
                  if "could not open a window" in line]
        self.assertEqual(len(failed), 1)
        self.assertIn("install XWayland", failed[0])
        self.assertNotIn("BOL_INPUT=x11", failed[0])

        self._play({**self.WAYLAND, "DISPLAY": ":0"},
                   {"input_backend": "wayland"}, diagnosis=broken)
        failed = [line for line in self._warnings()
                  if "could not open a window" in line]
        self.assertEqual(len(failed), 1)
        self.assertIn("BOL_INPUT=x11", failed[0])


class ContainerNotStartedLaunchTests(ReadyLaunchHarness, unittest.TestCase):
    """#567: PLAY ended on "Game closed (exit 1)", the cause in the log."""

    LINE = b"bwrap: setting up uid map: Permission denied\n"

    def _play(self, diagnosis):
        def popen(_command, **kwargs):
            os.write(kwargs["stdout"].fileno(), self.LINE)
            proc = mock.Mock()
            proc.wait.return_value = 1
            return proc

        with tempfile.TemporaryDirectory() as td:
            return self._exercise_ready_launch(
                Path(td), popen,
                arm=lambda: "owned-token",
                disarm=lambda _token: True,
                diagnosis=diagnosis,
            )

    def test_the_cause_ends_the_launch(self):
        said = container.problem(self.LINE.decode())
        with self.assertRaises(launch.BolError) as raised:
            self._play([said, "No Microsoft account linked — offline mode."])
        self.assertEqual(str(raised.exception), said)
        self.assertTrue(raised.exception.player_fixable)

    def test_a_cause_the_diagnosis_did_not_keep_ends_nothing(self):
        self.assertEqual(self._play([]), 1)


class RefusedLicenceLaunchTests(ReadyLaunchHarness, unittest.TestCase):
    """#280: a launch Microsoft refused a licence for is a failed launch."""

    def _play(self, diagnosis):
        def popen(*_a, **_kw):
            proc = mock.Mock()
            proc.wait.return_value = 0
            return proc

        with tempfile.TemporaryDirectory() as td:
            return self._exercise_ready_launch(
                Path(td), popen,
                arm=lambda: "owned-token",
                disarm=lambda _token: True,
                diagnosis=diagnosis,
            )

    def test_the_refusal_ends_the_launch_with_its_explanation(self):
        from bol.gamesetup import LICENCE_REFUSED
        with self.assertRaises(launch.BolError) as raised:
            self._play([LICENCE_REFUSED,
                        "No Microsoft account linked — offline mode."])
        self.assertEqual(str(raised.exception), LICENCE_REFUSED)
        self.assertIn("account.microsoft.com/devices/content",
                      str(raised.exception))

    def test_an_unreachable_licence_ends_the_launch_too(self):
        from bol.gamesetup import LICENCE_UNREACHABLE
        with self.assertRaises(launch.BolError) as raised:
            self._play([LICENCE_UNREACHABLE])
        self.assertEqual(str(raised.exception), LICENCE_UNREACHABLE)

    def test_a_refused_store_session_is_signed_out_and_asked_for_again(self):
        # #512: the launch said to sign out from the account menu, which has
        # no Sign out for this account. The launcher signs the session out,
        # and PLAY offers the sign-in a NotSignedIn gets, then carries on.
        from bol.gamesetup import STORE_SESSION_REFUSED
        with mock.patch.object(launch.xodus,
                               "_drop_refused_session") as drop, \
                self.assertRaises(launch.xodus.SessionRefused) as raised:
            self._play([STORE_SESSION_REFUSED])
        drop.assert_called_once_with()
        self.assertIsInstance(raised.exception, launch.xodus.NotSignedIn)
        self.assertIn("signed it out", str(raised.exception))
        self.assertNotIn("account menu", str(raised.exception))

    def test_an_outage_signs_no_store_session_out(self):
        # Microsoft failing reads like Microsoft refusing (#543).
        from bol.gamesetup import STORE_SESSION_REFUSED
        with mock.patch.object(launch.xboxstatus, "_ask",
                               return_value=launch.xboxstatus.Incident(
                                   4667, "2026-12-22 10:30 UTC")), \
                mock.patch.object(launch.xodus,
                                  "_drop_refused_session") as drop, \
                self.assertRaisesRegex(launch.BolError,
                                       "reports an outage") as raised:
            self._play([STORE_SESSION_REFUSED])
        drop.assert_not_called()
        self.assertNotIsInstance(raised.exception, launch.xodus.NotSignedIn)

    def test_a_licence_the_service_refused_ends_the_launch(self):
        from bol.gamesetup import LICENCE_SERVICE_REFUSED
        hit = LICENCE_SERVICE_REFUSED + " (HTTP 401). Link it again."
        with self.assertRaises(launch.BolError) as raised:
            self._play(["Out of memory (RAM/VRAM).", hit])
        self.assertEqual(str(raised.exception), hit)

    def test_any_other_diagnosis_leaves_the_launch_to_return(self):
        self.assertEqual(self._play(["Out of memory (RAM/VRAM)."]), 0)
        self.assertEqual(self._play([]), 0)


class LicenceRetryTests(unittest.TestCase):
    """#491: a DNS lookup that failed at the wrong moment ended the launch
    on "no connection to Microsoft", minutes after the download had worked."""

    def _run(self, outcomes, reachable=(), stop=None):
        """The retry over attempts that raise or return ``outcomes``, the
        probe answering ``reachable`` in turn."""
        outcomes, probes, calls = list(outcomes), list(reachable), []

        def attempt():
            calls.append("attempt")
            outcome = outcomes.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

        def reaches():
            calls.append("probe")
            return probes.pop(0)

        with mock.patch.object(launch.supervision, "stop_requested_for",
                               return_value=stop), \
                mock.patch.object(launch, "info") as info:
            try:
                result = launch._retry_licence_once(attempt, reaches)
            except launch.BolError as exc:
                result = exc
        return result, calls, info

    @staticmethod
    def _unreachable():
        return launch.BolError(launch.LICENCE_UNREACHABLE)

    def test_a_request_that_lost_the_network_is_made_once_more(self):
        result, calls, info = self._run([self._unreachable(), 0], [True])
        self.assertEqual(result, 0)
        self.assertEqual(calls, ["attempt", "probe", "attempt"])
        self.assertIn("once more", info.call_args.args[0])

    def test_kill_during_the_look_at_the_connection_is_heard(self):
        attempts = []

        def attempt():
            attempts.append(1)
            raise self._unreachable()

        def reaches():
            launch.prefix_mod.kill_requests += 1        # KILL
            return True

        with mock.patch.object(launch.supervision, "stop_requested_for",
                               return_value=None), \
                mock.patch.object(launch.prefix_mod, "kill_requests", 4), \
                self.assertRaises(launch.BolError):
            launch._retry_licence_once(attempt, reaches)
        self.assertEqual(attempts, [1])

    def test_offline_the_offline_message_stands(self):
        result, calls, _info = self._run([self._unreachable()], [False])
        self.assertEqual(str(result), launch.LICENCE_UNREACHABLE)
        self.assertEqual(calls, ["attempt", "probe"])

    def test_twice_while_microsoft_answers_names_the_program(self):
        result, calls, _info = self._run(
            [self._unreachable(), self._unreachable()], [True, True])
        self.assertEqual(calls, ["attempt", "probe", "attempt", "probe"])
        self.assertNotEqual(str(result), launch.LICENCE_UNREACHABLE)
        self.assertIn(str(launch.xodus.XODUS_BIN), str(result))
        self.assertIn("OpenSnitch", str(result))
        self.assertIn("login.live.com", str(result))

    def test_twice_and_offline_since_is_offline(self):
        result, _calls, _info = self._run(
            [self._unreachable(), self._unreachable()], [True, False])
        self.assertEqual(str(result), launch.LICENCE_UNREACHABLE)

    def test_any_other_failure_is_not_made_again(self):
        refused = launch.BolError(launch.LICENCE_REFUSED)
        result, calls, _info = self._run([refused])
        self.assertIs(result, refused)
        self.assertEqual(calls, ["attempt"])

    def test_a_stop_is_not_answered_with_a_second_start(self):
        result, calls, _info = self._run([self._unreachable()], stop=1.0)
        self.assertEqual(str(result), launch.LICENCE_UNREACHABLE)
        self.assertEqual(calls, ["attempt"])

    def test_launch_makes_the_second_attempt_under_the_same_lock(self):
        with mock.patch.object(launch, "play_problem", return_value=None), \
                mock.patch.object(launch, "launch_lock") as lock, \
                mock.patch.object(launch, "_launch_once",
                                  side_effect=[self._unreachable(), 0]) as once, \
                mock.patch.object(launch, "_reaches_microsoft",
                                  return_value=True), \
                mock.patch.object(launch.supervision, "end_session"), \
                mock.patch.object(launch, "info"):
            lock.return_value.__enter__.return_value = (71, 72)
            self.assertEqual(launch.launch(), 0)
        self.assertEqual(once.call_count, 2)
        self.assertEqual({call.args for call in once.call_args_list},
                         {((71, 72),)})
        lock.assert_called_once_with(join=True)


class EncryptedMinecraftStackReserveTests(ReadyLaunchHarness,
                                         unittest.TestCase):
    """#27 stays Minecraft's: its encrypted image still gets the reserve."""

    def test_the_decrypted_minecraft_image_gets_the_raised_reserve(self):
        def popen(*_a, **_kw):
            proc = mock.Mock()
            proc.wait.return_value = 0
            return proc

        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(launch.xodus, "exe_is_encrypted",
                                  return_value=True), \
                mock.patch.object(launch.xodus, "wrap_encrypted_launch",
                                  side_effect=lambda cmd, *a, **k:
                                  ["xodus-cli", "run"] + list(cmd)) as wrap:
            self._exercise_ready_launch(Path(td), popen,
                                        arm=lambda: "token",
                                        disarm=lambda _token: True)
        # Nothing on disk to edit: the staged copy is where it lands (#383
        # takes it away from every other title, not from Minecraft).
        self.launch_mocks["bump_stack_reserve"].assert_not_called()
        self.assertTrue(wrap.call_args.kwargs["raise_stack_reserve"])


class LaunchStartedHookTests(ReadyLaunchHarness, unittest.TestCase):
    """A launcher window steps aside once the game process exists."""

    def _play(self, hook="stepped aside", popen_fails=False):
        """Run one launch, recording the order of spawn, hook and wait.

        `hook` is the marker the started-hook records, ``None`` for no hook,
        or an exception for a hook that fails.
        """
        # Reachable after a raising launch, which never returns the list.
        self.events = events = []

        def popen(*_a, **_kw):
            events.append("spawned")
            if popen_fails:
                raise OSError("no such file")
            proc = mock.Mock()
            proc.wait.side_effect = lambda timeout=None: (
                events.append("waited") or 0)
            return proc

        if hook is None:
            on_started = None
        elif isinstance(hook, BaseException):
            def on_started():
                events.append("hook failed")
                raise hook
        else:
            def on_started():
                events.append(hook)

        with tempfile.TemporaryDirectory() as td:
            rc = self._exercise_ready_launch(
                Path(td), popen,
                arm=lambda: "owned-token",
                disarm=lambda _token: True,
                on_started=on_started,
            )
        return rc, events

    def test_hook_runs_after_the_spawn_and_before_the_wait(self):
        rc, events = self._play()
        self.assertEqual(rc, 0)
        self.assertEqual(events, ["spawned", "stepped aside", "waited"])

    def test_no_hook_is_the_launcher_free_launch(self):
        rc, events = self._play(hook=None)
        self.assertEqual(rc, 0)
        self.assertEqual(events, ["spawned", "waited"])

    def test_a_failing_hook_never_aborts_a_running_game(self):
        rc, events = self._play(hook=RuntimeError("Tk went away"))
        self.assertEqual(rc, 0)
        self.assertEqual(events, ["spawned", "hook failed", "waited"])
        self.assertTrue(any("could not step aside" in warning
                            for warning in self._warnings()))

    def test_a_spawn_that_fails_never_moves_the_window(self):
        with self.assertRaises(OSError):
            self._play(hook="stepped aside", popen_fails=True)
        self.assertEqual(self.events, ["spawned"])

    def test_launch_forwards_the_hook_through_the_launch_lock(self):
        hook = object()
        with mock.patch.object(launch, "launch_lock") as lock, \
                mock.patch.object(launch, "_launch_once",
                                  return_value=0) as once:
            lock.return_value.__enter__.return_value = (71, 72)
            self.assertEqual(launch.launch(on_started=hook), 0)
        once.assert_called_once_with((71, 72), on_started=hook,
                                     notices=None, editor=False,
                                     hidden=False)
        # A game starts beside the ones other profiles are running.
        lock.assert_called_once_with(join=True)


class AutoInjectionLaunchTests(ReadyLaunchHarness, unittest.TestCase):
    """Auto-injection belongs to the launch, not to the window that asked."""

    def _play(self, settings, start_fails=False):
        events = []

        def popen(*_a, **_kw):
            events.append("spawned")
            proc = mock.Mock()
            proc.wait.side_effect = lambda timeout=None: (
                events.append("waited") or 0)
            self.game_proc = proc
            return proc

        def start(passed, alive):
            events.append("auto-inject")
            if start_fails:
                raise RuntimeError("no thread")
            self.injected_settings = passed
            self.session_alive = alive
            return mock.Mock()

        self.injected_settings = None
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(launch, "start_auto_inject",
                                  side_effect=start) as started:
            rc = self._exercise_ready_launch(
                Path(td), popen,
                arm=lambda: "owned-token",
                disarm=lambda _token: True,
                extra_settings=settings,
            )
        return rc, events, started

    def test_a_launcher_free_launch_still_injects(self):
        """`bol play` is what a direct-launch shortcut and Game Mode run."""
        rc, events, started = self._play({"injector_auto_enable": True})
        self.assertEqual(rc, 0)
        self.assertEqual(events, ["spawned", "auto-inject", "waited"])
        started.assert_called_once()
        self.assertTrue(self.injected_settings["injector_auto_enable"])
        # The watcher waits for the game as long as this session runs (#540).
        self.game_proc.poll.return_value = None
        self.assertTrue(self.session_alive())
        self.game_proc.poll.return_value = 0
        self.assertFalse(self.session_alive())

    def test_the_watcher_is_offered_every_launch_and_declines_by_default(self):
        rc, events, started = self._play({})
        self.assertEqual(rc, 0)
        self.assertEqual(events, ["spawned", "auto-inject", "waited"])
        self.assertFalse(started.call_args.args[0].get("injector_auto_enable"))

    def test_a_watcher_that_cannot_start_never_aborts_a_running_game(self):
        rc, events, _started = self._play({"injector_auto_enable": True},
                                          start_fails=True)
        self.assertEqual(rc, 0)
        self.assertEqual(events, ["spawned", "auto-inject", "waited"])
        self.assertTrue(any("Automatic DLL injection" in warning
                            for warning in self._warnings()))


if __name__ == "__main__":
    unittest.main()


if __name__ == "__main__":
    unittest.main()


class DiscordPresenceLaunchTests(ReadyLaunchHarness, unittest.TestCase):
    """The play session is announced while the game runs, and only then."""

    class _Process:
        @staticmethod
        def wait(timeout):
            return 0

    def _run(self, **kwargs):
        with tempfile.TemporaryDirectory() as td:
            return self._exercise_ready_launch(
                Path(td), lambda *a, **k: self._Process(),
                lambda: "token", lambda _token: True, **kwargs)

    def test_the_running_build_is_what_discord_is_told(self):
        self.assertEqual(
            self._run(extra_settings={"mc_edition": "preview",
                                      "mc_version": "1.26.40.1"}), 0)
        self.assertEqual(len(self.presence_calls), 1)
        (settings,), kwargs = self.presence_calls[0]
        self.assertEqual(settings["mc_version"], "1.26.40.1")
        self.assertEqual(settings["mc_edition"], "preview")
        self.assertIsInstance(kwargs["started_at"], float)

    def test_the_presence_is_taken_down_when_the_game_returns(self):
        # Nobody may be left showing as in-game by a launcher that is done
        # with the game: the teardown after it can take a while.
        self.assertEqual(self._run(), 0)
        self.presence.stop.assert_called_once_with()

    def test_a_game_that_never_started_is_never_announced(self):
        def popen(*_args, **_kwargs):
            raise OSError("no such file")

        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(OSError):
                self._exercise_ready_launch(
                    Path(td), popen, lambda: "token", lambda _token: True)
        self.assertEqual(self.presence_calls, [])
        self.presence.stop.assert_not_called()

    def test_hide_signin_button_invoked_on_launch(self):
        self.assertEqual(self._run(), 0)
        self.launch_mocks["hide_signin_button"].assert_called_once()

    def test_branding_applied_to_the_game_on_launch(self):
        self.assertEqual(self._run(), 0)
        self.launch_mocks["apply_branding"].assert_called_once()


class XboxPresenceLaunchTests(ReadyLaunchHarness, unittest.TestCase):
    """A signed-in session is published on Xbox Live while the game runs."""

    class _Process:
        @staticmethod
        def wait(timeout):
            return 0

    def _run(self, **kwargs):
        with tempfile.TemporaryDirectory() as td:
            return self._exercise_ready_launch(
                Path(td), lambda *a, **k: self._Process(),
                lambda: "token", lambda _token: True, **kwargs)

    def test_a_signed_in_session_is_published_then_taken_down(self):
        # No title token in the pre-auth: nothing in the game publishes.
        with mock.patch.object(launch.xbl_presence, "game_publishes",
                               return_value=False):
            self.assertEqual(
                self._run(extra_settings={"mc_version": "1.26.40.1"}), 0)
        self.assertEqual(len(self.xbl_calls), 1)
        (settings,), _kwargs = self.xbl_calls[0]
        self.assertEqual(settings["mc_version"], "1.26.40.1")
        # Taken down in the background: the window does not wait on Xbox.
        self.xbl.stop.assert_called_once_with(background=True)

    def test_the_last_game_events_go_out_in_the_background(self):
        # The window came back only once they were sent, up to 5 s later on
        # a slow Xbox Live.
        with mock.patch.object(launch.gameevents, "stop_session") as stopped:
            self.assertEqual(self._run(), 0)
        stopped.assert_called_once()
        self.assertEqual(stopped.call_args.kwargs, {"background": True})

    def test_a_game_with_title_token_still_gets_the_launcher_heartbeat(self):
        # Even with a title token (#386), GDK XSAPI has no periodic heartbeat
        # timer of its own; the launcher heartbeat keeps the session online
        # without overwriting the game's Rich Presence.
        with mock.patch.object(launch.xbl_presence, "game_publishes",
                               return_value=True):
            self.assertEqual(
                self._run(extra_settings={"mc_version": "1.26.40.1"}), 0)
        self.assertEqual(len(self.xbl_calls), 1)
        self.xbl.stop.assert_called_once_with(background=True)

    def test_an_offline_session_tells_xbox_live_nothing(self):
        # No pre-auth, no token to publish with (#160).
        self.assertEqual(self._run(preauth=False), 0)
        self.assertEqual(self.xbl_calls, [])




class GameSettingsHandoverLaunchTests(ReadyLaunchHarness, unittest.TestCase):
    """What a launch does to the game's own settings and process, in order.

    The player's Max Framerate is never set aside any more (#202): a value an
    earlier version left aside goes back once the settings file has been
    repaired and before its copy is taken, so the copy is of the file the
    game really starts from.
    """

    def _play(self, environ=None, swap_guard=False, signed_out=False,
              notices=None, account=None):
        self.commands = commands = []

        def popen(command, **_kwargs):
            commands.append(list(command))
            self.options_calls.append("game")
            proc = mock.Mock()
            proc.wait.return_value = 0
            return proc

        with tempfile.TemporaryDirectory() as td:
            return self._exercise_ready_launch(
                Path(td), popen,
                arm=lambda: "owned-token",
                disarm=lambda _token: True,
                environ=environ,
                swap_guard=swap_guard,
                signed_out=signed_out,
                notices=notices,
                account=account,
            )

    def test_a_paced_launch_leaves_the_limit_in_place(self):
        # The launcher's limiter sits under the game's own limit now; the
        # file keeps what the player chose, so the game's menu shows it.
        self.assertEqual(self._play(environ={"BOL_FRAME_RATE": "60"}), 0)
        self.assertEqual(
            self.options_calls,
            ["restore_truncated", "before_launch", "restore_frame_limits",
             "snapshot", "game",
             "restore_truncated", "patch_options", "restore_frame_limits"])

    def test_the_worlds_are_backed_up_from_the_repaired_file(self):
        # After a torn settings file is put back, so the backup is never of
        # the torn one.
        self.assertEqual(self._play(environ={"BOL_FRAME_RATE": "60"}), 0)
        calls = self.options_calls
        self.assertLess(calls.index("restore_truncated"),
                        calls.index("before_launch"))

    def test_a_session_played_signed_out_is_explained_to_the_window(self):
        notices = []
        self.assertEqual(self._play(signed_out=True, notices=notices), 0)
        self.assertEqual(notices, [launch.saves.SIGNED_OUT_NOTICE])
        self.assertIn(launch.saves.SIGNED_OUT_NOTICE, self._warnings())

    def test_a_signed_in_session_leaves_nothing_to_explain(self):
        notices = []
        self.assertEqual(self._play(signed_out=False, notices=notices), 0)
        self.assertEqual(notices, [])

    def test_playing_with_no_account_linked_is_not_called_signed_out(self):
        # That is the offline mode the launch already announced, not a
        # version that failed to sign in.
        notices = []
        self.assertEqual(self._play(signed_out=True, notices=notices,
                                    account={}), 0)
        self.assertEqual(notices, [])

    def test_an_unpaced_launch_still_puts_a_limit_left_aside_back(self):
        # A value an earlier version left aside still has to find its way
        # home.
        self.assertEqual(self._play(environ={"BOL_FRAME_RATE": "0"}), 0)
        self.assertEqual(self.options_calls[-1], "restore_frame_limits")

    def test_a_limit_left_aside_goes_back_before_the_game(self):
        # Left at Unlimited, the game would start with no limit at all and
        # show none (#314, #202).
        self.assertEqual(self._play(environ={"BOL_FRAME_RATE": "0"}), 0)
        calls = self.options_calls
        self.assertLess(calls.index("restore_frame_limits"),
                        calls.index("snapshot"))
        self.assertLess(calls.index("restore_frame_limits"),
                        calls.index("game"))

    def test_the_game_starts_inside_the_swap_guard_when_there_is_one(self):
        self.assertEqual(self._play(swap_guard=True), 0)
        self.assertEqual(self.commands,
                         [["systemd-run", "--user", "--scope", "--",
                           "fake-umu"]])

    def test_the_game_starts_unwrapped_when_there_is_none(self):
        self.assertEqual(self._play(swap_guard=False), 0)
        self.assertEqual(self.commands, [["fake-umu"]])


class GameExitStatusLaunchTests(ReadyLaunchHarness, unittest.TestCase):
    """The session ends on the game's own exit status (#486)."""

    def _play(self, status=0, editor=False):
        self.commands = []
        self.envs = []

        def popen(command, **kwargs):
            self.commands.append(list(command))
            self.envs.append(dict(kwargs["env"]))
            proc = mock.Mock()
            proc.wait.return_value = status
            return proc

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.exe = str(root / "content" / "Minecraft.Windows.exe")
            rc = self._exercise_ready_launch(
                root, popen, arm=lambda: "owned-token",
                disarm=lambda _token: True, editor=editor,
                umu_cmd_ends_on_exe=True)
            self.game_log = (root / "logs" / "minecraft.log").read_text(
                encoding="utf-8")
        return rc

    def test_start_exe_waits_for_the_game(self):
        self._play()
        self.assertEqual(self.commands, [[
            "fake-umu", launch_prefix.START_EXE, "/wait", "/unix",
            self.exe]])
        self.assertEqual(self.envs[0]["STEAM_COMPAT_INSTALL_PATH"],
                         str(Path(self.exe).parent))

    def test_the_editor_uri_still_follows_the_executable(self):
        self._play(editor=True)
        self.assertEqual(self.commands[0][-2:], [self.exe, launch.EDITOR_URI])

    def test_the_games_status_is_the_sessions(self):
        self.assertEqual(self._play(status=9), 9)
        self.launch_mocks["ok"].assert_any_call("Game closed (exit 9).")

    def test_the_game_log_ends_on_that_status(self):
        self._play(status=9)
        last = self.game_log.rstrip("\n").rsplit("\n", 1)[-1]
        self.assertRegex(
            last, r"^" + re.escape(launch.GAME_LOG_TAG)
            + r" Exit status: 9, after \d+ s$")


class StopRequestLaunchTests(ReadyLaunchHarness, unittest.TestCase):
    """A SIGTERM or SIGHUP during the session waits for the game.

    Powering off with Minecraft open stopped the launcher before its
    teardown: the game closed two seconds later, but its GPU marker stayed
    and the next boot refused PLAY. The signal is now only recorded
    (bol/supervision.py), and these tests drive the wait loop with it.
    """

    def setUp(self):
        self.addCleanup(self._reset)
        self._reset()

    @staticmethod
    def _reset():
        launch.supervision._state.update(
            active=False, signum=None, since=None)
        launch.supervision._session_over.set()

    def _play(self, ticks, prefix_idle=True, preauth=False):
        calls = []

        def popen(*_a, **_kw):
            proc = mock.Mock()

            def wait(timeout=None):
                tick = ticks.pop(0)
                if callable(tick):
                    tick = tick()
                if isinstance(tick, BaseException):
                    raise tick
                return tick

            proc.wait.side_effect = wait
            calls.append("popen")
            return proc

        def arm():
            calls.append("arm")
            return "owned-token"

        def mark(token):
            calls.append("mark")
            return True

        def disarm(token):
            calls.append("disarm")
            return True

        def record_stop(token):
            self.assertEqual(token, "owned-token")
            calls.append("stop")
            return True

        with tempfile.TemporaryDirectory() as td:
            self._exercise_ready_launch(
                Path(td), popen, arm=arm, disarm=disarm, mark=mark,
                prefix_idle=prefix_idle, preauth=preauth,
                record_stop=record_stop)
        return calls

    @staticmethod
    def _signal(signum, age=0.0):
        def tick():
            launch.supervision._on_signal(signum, None)
            if age:
                launch.supervision._state["since"] -= age
            return subprocess.TimeoutExpired("umu", 1)
        return tick

    def test_the_game_closing_inside_the_grace_clears_its_marker(self):
        calls = self._play([
            self._signal(signal.SIGTERM),
            self._signal(signal.SIGHUP),   # a session scope sends both
            0,
        ])
        # Noted once, as the request is first seen: a second signal is the
        # same shutdown.
        self.assertEqual(calls, ["arm", "popen", "stop", "mark", "disarm"])
        # Held for launch() to deliver once the session is over.
        self.assertEqual(launch.supervision._state["signum"], signal.SIGTERM)
        self.presence.stop.assert_called_once_with(timeout=0)
        self.assertTrue(any("asked to stop" in w for w in self._warnings()))

    def test_a_stopped_session_still_hands_over_its_last_posts(self):
        """Stopped with timeout=0, the Xbox presence and the last
        achievements were cut off with the process at a shutdown. They go
        out in the background, as after any session, and the process waits
        for them on its way out (bol.supervision)."""
        with mock.patch.object(launch.xbl_presence, "game_publishes",
                               return_value=False), \
                mock.patch.object(launch.gameevents, "stop_session") as ended:
            self._play([self._signal(signal.SIGTERM), 0], preauth=True)
        self.assertEqual(len(self.xbl_calls), 1)
        self.xbl.stop.assert_called_once_with(background=True)
        ended.assert_called_once()
        self.assertEqual(ended.call_args.kwargs, {"background": True})
        # Discord's socket says nothing to anyone else: it is not waited for.
        self.presence.stop.assert_called_once_with(timeout=0)

    def test_a_game_that_outlives_the_grace_keeps_its_marker(self):
        grace = launch.supervision.STOP_GRACE_S
        calls = self._play(
            [self._signal(signal.SIGTERM, age=grace + 1)]
            + [subprocess.TimeoutExpired("umu", 1)] * 5)
        # The marker stays, saying a stop request ended the session: the
        # next boot reads that as a shutdown, not a freeze (#500).
        self.assertEqual(calls, ["arm", "popen", "stop"])
        # The game is still running: scanning for an idle prefix would only
        # spend ten seconds of the shutdown saying so.
        self.launch_mocks["_prefix_stably_idle_after_wrapper"] \
            .assert_not_called()
        self.assertTrue(any("did not close within" in w
                            for w in self._warnings()))

    def test_a_stop_before_the_game_starts_starts_no_game(self):
        calls = []

        def arm():
            calls.append("arm")
            launch.supervision._on_signal(signal.SIGTERM, None)
            return "owned-token"

        def disarm(token):
            calls.append("disarm")
            return True

        def popen(*_a, **_kw):
            calls.append("popen")
            raise AssertionError("the game must not start")

        with tempfile.TemporaryDirectory() as td, \
                self.assertRaisesRegex(launch.BolError, "asked to stop"):
            self._exercise_ready_launch(
                Path(td), popen, arm=arm, disarm=disarm, preauth=False)
        self.assertEqual(calls, ["arm", "disarm"])

    def test_an_ordinary_session_is_untouched(self):
        calls = self._play([subprocess.TimeoutExpired("umu", 1), 0])
        self.assertEqual(calls, ["arm", "popen", "mark", "disarm"])
        self.presence.stop.assert_called_once_with()
        self.assertIsNone(launch.supervision._state["signum"])


class EditorLaunchTests(ReadyLaunchHarness, unittest.TestCase):
    """Bedrock Editor is the same game, asked for its Editor (#286)."""

    def _commands(self, editor):
        commands = []

        def popen(command, **_kwargs):
            commands.append(list(command))
            proc = mock.Mock()
            proc.wait.return_value = 0
            return proc

        with tempfile.TemporaryDirectory() as td:
            self._exercise_ready_launch(
                Path(td), popen, arm=lambda: "owned-token",
                disarm=lambda _token: True, editor=editor)
        return commands

    def test_the_editor_uri_follows_the_executable(self):
        self.assertEqual(self._commands(editor=True),
                         [["fake-umu", launch.EDITOR_URI]])

    def test_a_plain_launch_passes_the_game_nothing(self):
        self.assertEqual(self._commands(editor=False), [["fake-umu"]])

    def test_launch_hands_the_request_to_the_session(self):
        with mock.patch.object(launch, "launch_lock") as lock, \
                mock.patch.object(launch, "_launch_once") as once, \
                mock.patch.object(launch.supervision, "end_session"):
            lock.return_value.__enter__.return_value = ()
            launch.launch(editor=True)
        self.assertTrue(once.call_args.kwargs["editor"])


class GraphicsCardLaunchTests(unittest.TestCase):
    """The card chosen in Settings reaches the game's environment (#275)."""

    def test_a_chosen_card_is_named_in_the_log(self):
        card = mock.Mock()
        card.name = "NVIDIA GeForce RTX 3050 Mobile"
        with mock.patch.object(launch, "apply_gpu_choice",
                               return_value=card) as apply, \
                mock.patch.object(launch, "hybrid_gpu_problem") as advice, \
                mock.patch.object(launch, "info") as said:
            self.assertIs(launch._configure_gpu({}, {"gpu": "x"}), card)
        apply.assert_called_once()
        advice.assert_not_called()
        self.assertIn("RTX 3050", said.call_args.args[0])

    def test_with_no_choice_a_laptop_is_told_where_it_is(self):
        with mock.patch.object(launch, "apply_gpu_choice", return_value=None), \
                mock.patch.object(launch, "hybrid_gpu_problem",
                                  return_value="two cards") as advice, \
                mock.patch.object(launch, "warn") as warned:
            self.assertIsNone(launch._configure_gpu(
                {}, {}, environ={"DRI_PRIME": "1"}))
        self.assertEqual(advice.call_args.args[1], {"DRI_PRIME": "1"})
        self.assertEqual(advice.call_args.kwargs["renderer"], "d3d12")
        warned.assert_called_once_with("two cards")

    def test_the_legacy_renderer_is_named_to_the_advice(self):
        # Only OpenGL starts on the card the display runs on (#333).
        with mock.patch.object(launch, "apply_gpu_choice", return_value=None), \
                mock.patch.object(launch, "hybrid_gpu_problem",
                                  return_value=None) as advice:
            launch._configure_gpu({}, {"renderer": "legacy"})
        self.assertEqual(advice.call_args.kwargs["renderer"], "wined3d")

    def test_driver_files_that_are_not_here_are_left_out(self):
        # VK_DRIVER_FILES=/usr/share/vulkan/icd.d/nvidia_icd.json inside the
        # Flatpak: pressure-vessel finds no driver, the game closes (#333).
        with tempfile.TemporaryDirectory() as td:
            here = Path(td) / "intel_icd.json"
            here.write_text("{}")
            env = {"VK_DRIVER_FILES": "/nonexistent/nvidia_icd.json",
                   "VK_ADD_DRIVER_FILES": f"{here}:/nonexistent/x.json"}
            with mock.patch.object(launch, "warn") as warned, \
                    mock.patch("bol.xdg_migration.is_flatpak",
                               return_value=True):
                launch._drop_missing_driver_files(env)
        self.assertNotIn("VK_DRIVER_FILES", env)
        self.assertEqual(env["VK_ADD_DRIVER_FILES"], str(here))
        message = warned.call_args.args[0]
        self.assertIn("/nonexistent/nvidia_icd.json", message)
        self.assertIn("Flatpak", message)
        self.assertIn("Settings ▸ Advanced ▸ Graphics card", message)

    def test_driver_files_that_are_here_are_kept_without_a_word(self):
        with tempfile.TemporaryDirectory() as td:
            here = Path(td) / "nvidia_icd.json"
            here.write_text("{}")
            env = {"VK_DRIVER_FILES": str(here)}
            with mock.patch.object(launch, "warn") as warned:
                launch._drop_missing_driver_files(env)
        self.assertEqual(env, {"VK_DRIVER_FILES": str(here)})
        warned.assert_not_called()

    def test_a_wrapper_does_not_hide_the_system_s_drivers(self):
        # Guix's wrapper for GTK programs sets XDG_DATA_DIRS to its own
        # directories where it was unset: no driver in /usr/share (#249).
        gtk = "/gnu/store/x-gtk/share"
        for listed, present, expected in (
                (gtk, {"/usr/share"}, f"{gtk}:/usr/share"),
                (gtk, {"/usr/local/share", "/usr/share"},
                 f"{gtk}:/usr/local/share:/usr/share"),
                (f"/usr/share/:{gtk}", {"/usr/share"},
                 f"/usr/share/:{gtk}"),
                # NixOS has neither, and lists where its drivers are.
                ("/run/opengl-driver/share", set(),
                 "/run/opengl-driver/share")):
            with self.subTest(listed=listed, present=present), \
                    mock.patch.object(launch.os.path, "isdir",
                                      side_effect=present.__contains__):
                env = {"XDG_DATA_DIRS": listed}
                launch._keep_system_data_dirs(env)
                self.assertEqual(env, {"XDG_DATA_DIRS": expected})

    def test_an_unset_data_path_already_means_the_system_s(self):
        for env in ({}, {"XDG_DATA_DIRS": ""}):
            before = dict(env)
            launch._keep_system_data_dirs(env)
            self.assertEqual(env, before)

    def test_a_broken_inventory_never_fails_a_launch(self):
        with mock.patch.object(launch, "apply_gpu_choice",
                               side_effect=OSError("sysfs")), \
                mock.patch.object(launch, "warn") as warned:
            self.assertIsNone(launch._configure_gpu({}, {}))
        self.assertIn("default", warned.call_args.args[0])


class XcurlLogTests(ReadyLaunchHarness, unittest.TestCase):
    """The XCurl request log ends up beside the other logs (#163, #313)."""

    def _play(self, diagnostics):
        def popen(command, **kwargs):
            # The shim writes it beside XCurl.dll, in the game's folder.
            (Path(kwargs["cwd"]) / "xcurl.log").write_text("DONE rc=0\n")
            proc = mock.Mock()
            proc.wait.return_value = 0
            return proc

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._exercise_ready_launch(
                root, popen, arm=lambda: "owned-token",
                disarm=lambda _token: True,
                extra_settings={"diagnostics": diagnostics})
            return ((root / "logs" / "xcurl.log").is_file(),
                    (root / "content" / "xcurl.log").is_file())

    def test_a_diagnostics_session_moves_it_to_the_logs_folder(self):
        self.assertEqual(self._play(diagnostics=True), (True, False))

    def test_an_ordinary_session_leaves_the_game_folder_alone(self):
        self.assertEqual(self._play(diagnostics=False), (False, True))


class InjectionOnWineD3DTests(unittest.TestCase):
    """Injected clients draw through Direct3D 12, which Legacy bypasses (#291)."""

    def _warned(self, settings):
        with mock.patch.object(launch, "warn") as warn:
            said = launch._warn_injection_on_wined3d(settings)
        self.assertEqual(said, warn.called)
        return said

    def test_auto_injection_on_legacy_is_explained(self):
        self.assertTrue(self._warned(
            {"injector_auto_enable": True, "renderer": "opengl"}))
        self.assertTrue(self._warned(
            {"injector_auto_enable": True,
             "custom_env": "PROTON_USE_WINED3D=1"}))

    def test_nothing_is_said_otherwise(self):
        self.assertFalse(self._warned(
            {"injector_auto_enable": True, "renderer": "auto"}))
        self.assertFalse(self._warned(
            {"injector_auto_enable": False, "renderer": "opengl"}))
        self.assertFalse(self._warned(None))

    def _said(self, settings):
        with mock.patch.object(launch, "warn") as warn:
            launch._warn_injection_on_wined3d(settings)
        return warn.call_args.args[0]

    def test_the_advice_names_what_turned_legacy_on(self):
        """#465: Legacy came from PROTON_USE_WINED3D in the custom
        environment while the Renderer setting said Automatic, and the
        warning told the player to turn off a Legacy that Settings did not
        show."""
        said = self._said({"injector_auto_enable": True, "renderer": "auto",
                           "custom_env": "PROTON_USE_WINED3D=1"})
        self.assertIn("PROTON_USE_WINED3D in the custom environment", said)
        self.assertNotIn("Turn Legacy off in Settings", said)
        said = self._said({"injector_auto_enable": True,
                           "renderer": "legacy"})
        self.assertIn("Turn Legacy off in Settings", said)
        self.assertNotIn("PROTON_USE_WINED3D", said)
        # Both at once: both have to go.
        said = self._said({"injector_auto_enable": True, "renderer": "legacy",
                           "custom_env": "PROTON_USE_WINED3D=1"})
        self.assertIn("Turn Legacy off in Settings and remove "
                      "PROTON_USE_WINED3D", said)


class AutomaticLegacyTests(unittest.TestCase):
    """A GPU the default renderer's DXVK cannot use starts on Legacy, where
    the game used to close at start on a read of 0x20 in dxgi.dll (#444,
    #449, #462)."""

    WHY = ("Mesa 23.2.1 gives the Intel UHD Graphics 128 bytes of push data, "
           "and DXVK needs 256, which Intel's Vulkan driver has from Mesa "
           "25.0 on")

    def test_automatic_takes_legacy_where_dxvk_refuses(self):
        for settings in ({}, {"renderer": "auto"}, None):
            self.assertEqual(launch._automatic_legacy(
                settings, refusal=lambda s: self.WHY), self.WHY)
        self.assertIsNone(launch._automatic_legacy(
            {}, refusal=lambda s: None))

    def test_the_card_chosen_in_settings_reaches_the_check(self):
        refusal = mock.Mock(return_value=None)
        launch._automatic_legacy({"gpu": "0000:00:02.0"}, refusal=refusal)
        self.assertEqual(refusal.call_args.args[0]["gpu"], "0000:00:02.0")

    def test_a_renderer_chosen_by_hand_is_kept(self):
        refusal = mock.Mock(return_value=self.WHY)
        for settings in ({"renderer": "opengl"}, {"renderer": "d3d12"},
                         {"custom_env": "PROTON_USE_WINED3D=0"},
                         {"custom_env": "PROTON_USE_WINED3D=1"}):
            self.assertIsNone(
                launch._automatic_legacy(settings, refusal=refusal), settings)
        refusal.assert_not_called()

    def test_a_check_that_fails_starts_the_default_renderer(self):
        def broken(settings):
            raise OSError("sysfs")
        self.assertIsNone(launch._automatic_legacy({}, refusal=broken))

    def _compat(self, automatic_legacy=None, settings=None):
        env = {}
        with mock.patch.object(launch, "warn") as warned:
            launch._configure_runtime_compat(
                env, settings or {}, "x11", False, host_env={},
                steam_deck=False, automatic_legacy=automatic_legacy)
        return env, warned

    def test_the_launch_turns_legacy_on_and_says_why(self):
        env, warned = self._compat(self.WHY)
        self.assertEqual(env["PROTON_USE_WINED3D"], "1")
        said = warned.call_args.args[0]
        self.assertIn("Legacy compatibility renderer: " + self.WHY, said)
        self.assertIn("PROTON_USE_WINED3D=0", said)
        self.assertTrue(launch._renders_through_wined3d({}, env))

    def test_without_a_reason_the_default_renderer_stays(self):
        env, warned = self._compat(None)
        self.assertNotIn("PROTON_USE_WINED3D", env)
        warned.assert_not_called()
        self.assertFalse(launch._renders_through_wined3d({}, env))

    def test_the_custom_environment_still_has_the_last_word(self):
        self.assertFalse(launch._renders_through_wined3d(
            {"custom_env": "PROTON_USE_WINED3D=0"},
            {"PROTON_USE_WINED3D": "1"}))

    def test_the_496_computer_starts_on_legacy(self):
        # A GeForce GTX 760 on NVIDIA's 470.256.02: Vulkan 1.2, no adapter
        # for DXVK, and a page fault in dxgi.dll at every PLAY.
        from bol import gpus
        gtx_760 = gpus.Gpu("0000:01:00.0", "10de", "1187", "nvidia", True,
                           "NVIDIA GeForce GTX 760")
        with mock.patch.object(launch, "dxvk_refusal", lambda settings: (
                gpus.dxvk_refusal(settings, [gtx_760],
                                  nvidia=lambda: "470.256.02"))):
            why = launch._automatic_legacy({"ray_tracing": False})
        env, warned = self._compat(why)
        self.assertEqual(env["PROTON_USE_WINED3D"], "1")
        self.assertIn("NVIDIA's driver 470.256.02 gives the NVIDIA GeForce "
                      "GTX 760 no Vulkan 1.3", warned.call_args.args[0])

    def test_dxvk_says_why_it_refuses_a_gpu(self):
        # Its "Skipping: Device does not support 256 of push data" is the
        # only account of a game that closes before any window.
        env, _ = self._compat()
        self.assertEqual(env["DXVK_LOG_LEVEL"], "info")

    def test_injection_on_automatic_legacy_names_the_launchers_choice(self):
        with mock.patch.object(launch, "warn") as warned:
            self.assertTrue(launch._warn_injection_on_wined3d(
                {"injector_auto_enable": True},
                {"PROTON_USE_WINED3D": "1"}))
        said = warned.call_args.args[0]
        self.assertIn("The launcher chose Legacy itself", said)
        self.assertNotIn("Turn Legacy off", said)


class NoGpuForDxvkTests(ReadyLaunchHarness, unittest.TestCase):
    """#526: a system update left RADV out of the game's container. DXVK had
    no Vulkan at all, and the game crashed in dxgi.dll at every PLAY. OpenGL
    was whole, so the launcher starts the game again on Legacy."""

    LOG = (
        b"x86_64-linux-gnu-capsule-capture-libs: warning: Dependencies of "
        b"libvulkan_radeon.so not found, ignoring: Missing dependencies: "
        b"Could not find \"libdisplay-info.so.3\" in LD_LIBRARY_PATH \"\", "
        b"ld.so.cache, DT_RUNPATH or fallback /lib:/usr/lib\n"
        b"info:  Game: Minecraft.Windows.exe\n"
        b"info:  DXVK: v3.0.1\n"
        b"err:   DxvkInstance::createInstance: Failed to create Vulkan "
        b"instance\n"
        b"err:   Failed to initialize DXVK.\n"
        b"wine: Unhandled page fault on read access to 0000000000000020 at "
        b"address 00006FFFFC9184C2 (thread 0118), starting debugger...\n")
    WHY = ("the game has no Vulkan driver it can load, because "
           "libvulkan_radeon.so needs libdisplay-info.so.3, which this "
           "system does not have")

    def setUp(self):
        self.addCleanup(self._reset)
        self._reset()

    @staticmethod
    def _reset():
        launch.supervision._state.update(
            active=False, signum=None, since=None)
        launch.supervision._session_over.set()

    def _no_gpu(self, rc=5):
        """What a launch without a GPU ends on, nobody having stopped it."""
        return launch.NoGpuForDxvk(self.WHY, rc,
                                   launch.prefix_mod.kill_requests)

    def _kill(self, *_args, **_kwargs):
        """KILL, with no process of the game left to stop."""
        with mock.patch.object(launch.prefix_mod, "stop_prefix_procs",
                               return_value=(0, 0)), \
                mock.patch.object(launch.prefix_mod, "active_prefix"), \
                mock.patch.object(launch.prefix_mod, "WINE_UWP_PREFIX",
                                  Path("/nonexistent")), \
                mock.patch.object(launch.prefix_mod, "info"), \
                mock.patch("bol.sessionkeeper.ask", return_value={}):
            launch.prefix_mod.kill_wine()
        return True

    @staticmethod
    def _power_off(*_args, **_kwargs):
        launch.supervision._on_signal(signal.SIGTERM, None)
        return True

    def _play(self, rc=5, log=LOG, engine_log=None, **options):
        """What the launch returned or raised, and the game's environment:
        empty when it was not started."""
        seen = {}

        def popen(_cmd, **kwargs):
            seen.update(kwargs["env"])
            os.write(kwargs["stdout"].fileno(), log)
            if engine_log is not None:
                (Path(td) / "logs" / "steam-default.log").write_bytes(
                    engine_log)
            proc = mock.Mock()
            proc.wait.return_value = rc
            return proc

        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(launch, "dxvk_refusal", return_value=None):
            try:
                result = self._exercise_ready_launch(
                    Path(td), popen, arm=lambda: "owned-token",
                    disarm=lambda _token: True, **options)
            except launch.NoGpuForDxvk as exc:
                result = exc
            game_log = Path(td) / "logs" / "minecraft.log"
            self.game_log = game_log.read_text(encoding="utf-8")
        return result, seen

    def test_a_launch_without_a_gpu_asks_for_legacy(self):
        result, env = self._play()
        self.assertIsInstance(result, launch.NoGpuForDxvk)
        self.assertEqual((str(result), result.rc), (self.WHY, 5))
        self.assertFalse(result.overtaken())
        self.assertNotIn("PROTON_USE_WINED3D", env)
        self.assertNotIn("Renderer: Legacy", self.game_log)

    def test_so_does_one_whose_lines_are_in_protons_log(self):
        # With diagnostics on, as in #526.
        driver, dxvk = self.LOG.split(b"\n", 1)
        result, _env = self._play(log=driver + b"\n", engine_log=dxvk)
        self.assertEqual(str(result), self.WHY)

    def test_the_second_start_is_on_legacy_and_the_last(self):
        # The same log again: whatever happens on Legacy, no third start.
        result, env = self._play(legacy=self._no_gpu())
        self.assertEqual(result, 5)
        self.assertEqual(env["PROTON_USE_WINED3D"], "1")
        # The log that showed it was the first start's.
        self.assertIn(f"Renderer: Legacy, because {self.WHY}.",
                      self.game_log)
        said = [call.args[0]
                for call in self.launch_mocks["warn"].call_args_list]
        self.assertTrue(any("Legacy compatibility renderer: " + self.WHY
                            in line for line in said), said)

    def test_a_renderer_the_player_chose_is_kept(self):
        for settings in ({"renderer": "d3d12"},
                         {"custom_env": "PROTON_USE_WINED3D=0"}):
            result, _env = self._play(extra_settings=settings)
            self.assertEqual(result, 5, settings)
            # Chosen between the two starts, it still has the last word.
            _result, env = self._play(extra_settings=settings,
                                      legacy=self._no_gpu())
            self.assertNotEqual(env.get("PROTON_USE_WINED3D"), "1", settings)

    def test_a_game_that_was_stopped_does_not_start_again(self):
        # KILL, pressed while Wine writes the crash down.
        for rc in (-15, -9, 143, 137, 241, 247):
            self.assertEqual(self._play(rc=rc)[0], rc)
        # Pressed once the game is gone, or the PC powered off then.
        for stop in (self._kill, self._power_off):
            result, _once, lines = self._launch([
                launch.NoGpuForDxvk(self.WHY, 5,
                                    launch.prefix_mod.kill_requests)],
                before=stop)
            self.assertEqual((result, lines), (5, []))
            self._reset()

    def test_nor_does_one_stopped_while_its_second_start_is_prepared(self):
        for stop in (self._kill, self._power_off):
            # The first start's session goes on until the second one is over.
            launch.supervision.begin_session()
            first = self._no_gpu()
            result, env = self._play(legacy=first, boot=stop)
            self.assertIs(result, first)
            self.assertEqual(env, {}, "the game was started")
            self._reset()
        # What the first start had to say is then the last word.
        notices = []

        def start(*_args, legacy=None, **_kwargs):
            if legacy is not None:
                notices.append("second")
                raise legacy
            notices.append("first")
            raise self._no_gpu()

        self.assertEqual(self._launch(start, notices)[0], 5)
        self.assertEqual(notices, ["first"])

    def test_a_prefix_still_busy_is_left_alone(self):
        self.assertEqual(self._play(prefix_idle=False)[0], 5)

    def test_any_other_crash_leaves_the_launch_to_return(self):
        self.assertEqual(self._play(
            log=b"info:  Found device: AMD Radeon RX 7600\n"
                b"wine: Unhandled page fault on read access to "
                b"0000000000000020 at address 0000000140001000\n")[0], 5)

    def _launch(self, outcomes, notices=None, before=None):
        """What launch() returned, its starts, and what it said. ``before``
        is what happens between the end of a start and what follows it."""
        lines = []
        if before is not None:
            endings = iter(outcomes)

            def outcomes(*_args, **_kwargs):
                launch.supervision.begin_session()
                before()
                raise next(endings)

        with mock.patch.object(launch, "play_problem", return_value=None), \
                mock.patch.object(launch, "launch_lock") as lock, \
                mock.patch.object(launch, "_launch_once",
                                  side_effect=outcomes) as once, \
                mock.patch.object(launch.supervision, "end_session"), \
                mock.patch.object(launch, "info", side_effect=lines.append):
            lock.return_value.__enter__.return_value = (71, 72)
            result = launch.launch(notices=notices)
        # Each start holds the files itself: another profile may have joined
        # the first one, and the second then has to join it.
        self.assertEqual(lock.call_args_list,
                         [mock.call(join=True)] * once.call_count)
        return result, once, lines

    def test_play_starts_the_game_once_more(self):
        no_gpu = self._no_gpu()
        result, once, lines = self._launch([no_gpu, 0])
        self.assertEqual(result, 0)
        self.assertEqual([call.args for call in once.call_args_list],
                         [((71, 72),)] * 2)
        first, second = [call.kwargs for call in once.call_args_list]
        self.assertNotIn("legacy", first)
        self.assertEqual(second, {**first, "legacy": no_gpu})
        # In the words the window's status line knows a start by.
        self.assertIn("Starting Minecraft once more, on the Legacy", lines[0])
        self.assertNotIn("game closed", lines[0].lower())

    def test_play_shows_only_what_the_game_played_left_to_say(self):
        notices = ["from before"]

        def first(*_args, **_kwargs):
            notices.append("signed out")
            raise self._no_gpu()

        def second(*_args, **_kwargs):
            notices.append("Drowned")
            return 0

        starts = iter((first, second))
        self._launch(lambda *a, **k: next(starts)(*a, **k), notices)
        self.assertEqual(notices, ["from before", "Drowned"])

    def test_any_other_launch_starts_once(self):
        result, once, lines = self._launch([5])
        self.assertEqual((result, once.call_count, lines), (5, 1, []))


class ParallelMsaRefreshTests(unittest.TestCase):
    """The token refresh runs beside the prefix work, and is never dropped."""

    def test_a_refreshed_token_is_saved_and_used(self):
        saved = []
        with mock.patch.object(launch, "msa_refresh",
                               return_value={"refresh_token": "new",
                                             "access_token": "a"}), \
                mock.patch.object(launch, "msa_save_for_account_epoch",
                                  side_effect=lambda data, epoch:
                                  saved.append((data["refresh_token"], epoch))
                                  or True):
            future = launch._start_msa_refresh("old")
            fresh, tok, unreachable, failure = launch._finish_msa_refresh(
                future, "old", "epoch-1")
        self.assertEqual(tok, "new")
        self.assertEqual(fresh["access_token"], "a")
        self.assertFalse(unreachable)
        self.assertIsNone(failure)
        self.assertEqual(saved, [("new", "epoch-1")])

    def test_a_transport_failure_keeps_the_cached_token(self):
        with mock.patch.object(launch, "msa_refresh",
                               side_effect=OSError("offline")), \
                mock.patch.object(launch, "warn"):
            future = launch._start_msa_refresh("old")
            fresh, tok, unreachable, failure = launch._finish_msa_refresh(
                future, "old", "epoch-1")
        self.assertEqual((fresh, tok, unreachable), (None, "old", True))
        # #516: what failed, for the game log.
        self.assertEqual(failure, "OSError: offline")

    def test_a_refusal_raises_nothing_to_report(self):
        # Microsoft's refusal (invalid_grant) is the pre-auth's "signin"
        # advice already; only a refresh that raised has a cause to add.
        with mock.patch.object(launch, "msa_refresh", return_value=None):
            future = launch._start_msa_refresh("old")
            self.assertEqual(
                launch._finish_msa_refresh(future, "old", "epoch-1"),
                (None, "old", False, None))

    def test_the_failure_is_scrubbed_before_the_game_log(self):
        blob = "EwAIA+pvBAAUKods63Ys1fGlwiccIFJ+qE1hANsAAeDthXGhSnzUvSb8Ph"
        line = launch._refresh_failure_line(RuntimeError(
            "xodus-cli xbl-ticket failed for /home/steve/.local/share "
            f"with t={blob}\nsecond line"))
        self.assertTrue(line.startswith("RuntimeError: xodus-cli xbl-ticket "
                                        "failed for "), line)
        self.assertNotIn(blob, line)
        self.assertNotIn("steve", line)
        self.assertNotIn("\n", line)
        self.assertEqual(launch._refresh_failure_line(TimeoutError()),
                         "TimeoutError")

    def test_no_account_starts_nothing(self):
        self.assertIsNone(launch._start_msa_refresh(None))
        self.assertEqual(launch._finish_msa_refresh(None, None, "e"),
                         (None, None, False, None))

    def test_the_token_is_saved_even_when_the_prefix_fails(self):
        saved = []

        class Stop(Exception):
            pass

        with tempfile.TemporaryDirectory() as td:
            game = Path(td)
            (game / "Minecraft.Windows.exe").write_bytes(b"MZ")
            patches = [
                mock.patch.object(launch, "load_settings",
                                  return_value={"game_dir": str(game)}),
                mock.patch.object(launch, "proton_path", return_value=game),
                mock.patch.object(launch, "_prepare_launch_engine"),
                mock.patch.object(launch, "_warn_if_dgc_unavailable"),
                mock.patch.object(launch, "_warn_if_inproc_sync_unavailable"),
                mock.patch.object(launch, "_warn_if_performance_degraded"),
                mock.patch.object(launch, "retire_idle_current_boot_marker"),
                mock.patch.object(launch, "require_safe_graphics_session"),
                mock.patch.object(launch, "msa_session_snapshot",
                                  return_value=({"refresh_token": "old"},
                                                "epoch-1")),
                mock.patch.object(launch, "msa_refresh",
                                  return_value={"refresh_token": "new"}),
                mock.patch.object(launch, "msa_save_for_account_epoch",
                                  side_effect=lambda data, epoch:
                                  saved.append(data["refresh_token"]) or True),
                mock.patch.object(launch, "boot_prefix", side_effect=Stop),
            ]
            for patch in patches:
                patch.start()
                self.addCleanup(patch.stop)
            with self.assertRaises(Stop):
                launch._launch_once()
        self.assertEqual(saved, ["new"])


class ContainerLocalesLaunchTests(ReadyLaunchHarness, unittest.TestCase):
    """The kept locales follow the environment the game really starts with."""

    def test_built_from_the_final_environment(self):
        def popen(_cmd, **kwargs):
            self.started_env = kwargs["env"]
            proc = mock.Mock()
            proc.wait.return_value = 0
            return proc

        with tempfile.TemporaryDirectory() as td:
            self._exercise_ready_launch(
                Path(td), popen, arm=lambda: "owned-token",
                disarm=lambda _token: True,
                umu_env={"LANG": "fr_FR.UTF-8"},
                # The Advanced field is where another game language comes
                # from, and it is applied last.
                extra_settings={"custom_env": "LANG=de_DE.UTF-8"})
        self.assertEqual(self.locales_env["LANG"], "de_DE.UTF-8")
        self.assertEqual(self.started_env["LANG"], "de_DE.UTF-8")

    def test_the_kept_copy_reaches_the_game(self):
        self.locales_update = {"LOCPATH": "/kept/locales",
                               "PRESSURE_VESSEL_GENERATE_LOCALES": "0"}
        self.test_built_from_the_final_environment()
        self.assertEqual(self.started_env["LOCPATH"], "/kept/locales")
        self.assertEqual(
            self.started_env["PRESSURE_VESSEL_GENERATE_LOCALES"], "0")


class GameLogKeptAcrossLaunchesTests(ReadyLaunchHarness, unittest.TestCase):
    """#447: the log of a launch that failed is still there to report.

    The player's first launch, on the pinned engine, did not start the game;
    they chose an older engine, played, and reported from there, and the
    first launch's log had been written over. Each launch now keeps the one
    before as minecraft.log.prev, and names its engine at the top.
    """

    def _play(self, root, engine):
        def popen(_command, **kwargs):
            os.write(kwargs["stdout"].fileno(), b"INFO: umu-launcher\n")
            proc = mock.Mock()
            proc.wait.return_value = 0
            return proc

        with mock.patch.object(launch, "managed_engine",
                               return_value=engine):
            rc = self._exercise_ready_launch(
                root, popen, lambda: "owned-token", lambda _token: True)
        self.assertEqual(rc, 0)
        logs = root / "logs"
        return ((logs / "minecraft.log").read_text(),
                (logs / "minecraft.log.prev").read_text()
                if (logs / "minecraft.log.prev").exists() else None)

    def test_the_last_launchs_log_is_kept_and_each_names_its_engine(self):
        from bol import engine_arch
        out = Path("/nowhere/GDK-Proton-xuser")
        pinned = engine_arch.Engine(engine_arch.X86_64, "wow64-archs-native31",
                                    "a" * 64, out)
        chosen = engine_arch.Engine(engine_arch.X86_64, "wow64-archs-native27",
                                    "", out, reviewed=False)
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            first, previous = self._play(root, pinned)
            self.assertIsNone(previous)
            self.assertIn("[BedrockOnLinux] Engine: wow64-archs-native31\n",
                          first)
            second, previous = self._play(root, chosen)
        self.assertEqual(previous, first)
        self.assertIn("[BedrockOnLinux] Engine: wow64-archs-native27, chosen "
                      "in Settings\n", second)
        self.assertNotIn("native31", second)


class CrashRecordLaunchTests(ReadyLaunchHarness, unittest.TestCase):
    """A crash leaves crash.txt, which says the module no log names (#444).

    The prefix's debugger writes a minidump when the game crashes; the
    launcher reads it once the game has closed.
    """

    def _play(self, root, crash):
        prefix = root / "pfx"
        dump = crashdump.dump_path(prefix)

        def popen(_command, **kwargs):
            os.write(kwargs["stdout"].fileno(), b"INFO: umu-launcher\n")
            # The launch made room for this session's dump, and none from
            # an earlier crash is left to be taken for it.
            self.assertTrue(dump.parent.is_dir())
            self.assertFalse(dump.exists())
            if crash:
                dump.write_bytes(minidump())
            proc = mock.Mock()
            proc.wait.return_value = 0
            return proc

        with mock.patch.object(launch, "active_prefix", return_value=prefix):
            rc = self._exercise_ready_launch(
                root, popen, lambda: "owned-token", lambda _token: True)
        self.assertEqual(rc, 0)
        return dump, root / "logs"

    def _booted(self, root):
        (root / "pfx" / "drive_c" / "windows").mkdir(parents=True)
        return crashdump.dump_path(root / "pfx")

    def test_a_crash_is_recorded_and_its_dump_removed(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._booted(root)
            dump, logs = self._play(root, crash=True)
            record = (logs / "crash.txt").read_text()
            self.assertFalse(dump.exists())
        self.assertTrue(record.startswith(
            "Minecraft stopped on a memory access violation (exception "
            "0xc0000005) in d3d12core.dll at +0x84c2"), record)

    def test_a_session_without_a_crash_keeps_the_last_one_aside(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stale = self._booted(root)
            stale.parent.mkdir()
            stale.write_bytes(minidump())
            logs = root / "logs"
            logs.mkdir()
            (logs / "crash.txt").write_text("the crash before\n")
            dump, logs = self._play(root, crash=False)
            self.assertFalse(dump.exists())
            self.assertFalse((logs / "crash.txt").exists())
            self.assertEqual((logs / "crash.txt.prev").read_text(),
                             "the crash before\n")


class XboxSigninExplainedLaunchTests(ReadyLaunchHarness, unittest.TestCase):
    """#375: the game says only "Drowned"; the launcher says why.

    Minecraft names E_FAIL "Drowned", and E_FAIL is all the engine's XUser
    answers when the launcher prepared no Xbox Live session. The log a player
    attaches is the game's own output, so it has to carry the pre-auth's
    verdict, and the window explains the session once the game has closed.
    """

    REFUSED = {"stage": "sisu-profile", "category": "account",
               "http_status": 401, "error_code": 0x8015DC09}
    ADVICE = ("This Microsoft account has no Xbox profile yet. "
              "(Xbox error 0x8015DC09)")

    def _play(self, preauth=True, diagnostic=None, advice=None,
              signed_out=False, account=None, refresh_error=None):
        notices = []

        def popen(_command, **kwargs):
            # The game writes through its own descriptor, not the launcher's
            # buffered file object.
            os.write(kwargs["stdout"].fileno(), b"INFO: umu-launcher\n")
            proc = mock.Mock()
            proc.wait.return_value = 0
            return proc

        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(launch, "xbl_preauth_diagnostic",
                                  return_value=diagnostic), \
                mock.patch.object(launch, "xbl_preauth_error_message",
                                  return_value=advice):
            rc = self._exercise_ready_launch(
                Path(td), popen, lambda: "owned-token", lambda _token: True,
                preauth=preauth, signed_out=signed_out, notices=notices,
                account=account, refresh_error=refresh_error)
            log = (Path(td) / "logs" / "minecraft.log").read_text()
        self.assertEqual(rc, 0)
        return log, notices

    def test_a_refused_session_is_named_at_the_top_of_the_game_log(self):
        log, _notices = self._play(preauth=False, diagnostic=self.REFUSED,
                                   advice=self.ADVICE)
        lines = log.splitlines()
        self.assertEqual(lines[0], "[BedrockOnLinux] BedrockOnLinux "
                         + launch.VERSION)
        self.assertTrue(lines[1].startswith(
            "[BedrockOnLinux] Xbox Live: session NOT prepared "
            "(stage: sisu-profile, HTTP 401). This Microsoft account has no "
            "Xbox profile yet. (Xbox error 0x8015DC09)"), lines[1])
        self.assertIn("Error Code: Drowned", lines[1])
        # Before the game's own output, not after it.
        self.assertEqual(lines[2], "INFO: umu-launcher")
        warning = "\n".join(self._warnings())
        self.assertIn("stage: sisu-profile, HTTP 401", warning)
        self.assertIn("Error Code: Drowned", warning)

    def test_a_prepared_session_says_so_and_leaves_nothing_to_explain(self):
        log, notices = self._play()
        self.assertIn("[BedrockOnLinux] Xbox Live: session prepared for the "
                      "linked Microsoft account.\n", log)
        self.assertNotIn("Drowned", log)
        self.assertEqual(notices, [])

    def test_a_licence_from_another_account_is_said(self):
        # #463: the game played as the Xbox Live account while the account
        # that owns Minecraft was linked for the download alone.
        with mock.patch.object(launch, "download_account_differs",
                               return_value=True):
            log, _notices = self._play()
        self.assertIn("[BedrockOnLinux] Xbox Live: session prepared for the "
                      "linked Microsoft account. The game's licence comes "
                      "from another Microsoft account, linked for the "
                      "download only.\n", log)

    def test_no_linked_account_is_told_apart_from_a_refused_one(self):
        log, notices = self._play(account={}, signed_out=True)
        self.assertIn("[BedrockOnLinux] Xbox Live: no Microsoft account is "
                      "linked for online play", log)
        self.assertNotIn("Drowned", log)
        self.assertEqual(notices, [])

    def test_the_window_gets_the_cause_instead_of_the_version_advice(self):
        _log, notices = self._play(preauth=False, diagnostic=self.REFUSED,
                                   advice=self.ADVICE, signed_out=True)
        self.assertEqual(len(notices), 1)
        self.assertNotEqual(notices[0], launch.saves.SIGNED_OUT_NOTICE)
        self.assertIn("Error Code: Drowned", notices[0])
        self.assertIn("no Xbox profile yet", notices[0])
        self.assertIn("still in your account's folder", notices[0])
        self.assertNotIn("version of Minecraft", notices[0])

    def test_a_refusal_is_explained_even_when_no_world_went_missing(self):
        _log, notices = self._play(preauth=False, diagnostic=self.REFUSED,
                                   advice=self.ADVICE, signed_out=False)
        self.assertEqual(
            notices, [launch.XboxSigninFailure(self.REFUSED,
                                               self.ADVICE).notice()])

    def test_playing_offline_on_purpose_is_not_a_dialog_every_time(self):
        unreachable = {"stage": "device-auth", "category": "network"}
        log, notices = self._play(preauth=False, diagnostic=unreachable,
                                  advice="Xbox Live could not be reached.")
        self.assertIn("session NOT prepared (stage: device-auth). Xbox Live "
                      "could not be reached.", log)
        self.assertEqual(notices, [])
        # Unless the session also hid the player's worlds.
        _log, notices = self._play(preauth=False, diagnostic=unreachable,
                                   advice="Xbox Live could not be reached.",
                                   signed_out=True)
        self.assertEqual(len(notices), 1)
        self.assertIn("could not be reached", notices[0])

    def test_a_refresh_that_raised_says_what_failed(self):
        """#516: "Xbox Live could not be reached" at the top of the log,
        from a refresh whose exception only the console saw."""
        unreachable = {"stage": "microsoft-token", "category": "network"}
        log, _notices = self._play(
            preauth=False, diagnostic=unreachable,
            advice="Xbox Live could not be reached.",
            refresh_error=RuntimeError("xodus-cli xbl-ticket exited 101"))
        self.assertIn(
            "[BedrockOnLinux] Xbox Live: session NOT prepared (stage: "
            "microsoft-token). Xbox Live could not be reached. The token "
            "refresh failed: RuntimeError: xodus-cli xbl-ticket exited 101. "
            "The game shows this as ", log)
        # A refresh that went through has nothing to add.
        log, _notices = self._play(preauth=False, diagnostic=unreachable,
                                   advice="Xbox Live could not be reached.")
        self.assertNotIn("token refresh", log)

    def test_a_failure_without_a_diagnostic_still_reads_sensibly(self):
        log, _notices = self._play(preauth=False)
        self.assertIn("session NOT prepared. Check the Microsoft "
                      "account/network connection and try again.", log)
