"""Name the causes of "the game lags" that live outside the engine.

Exhausted memory, a full data directory, windowed vsync on a compositing
desktop and a render distance past what Bedrock's main thread can feed all
cost frame rate while leaving nothing in a Wine, Proton or vkd3d log. They
are therefore reported as engine or GPU faults. These tests hold the
detection honest in both directions: it must fire on the starved machine and
stay quiet on the healthy one, since an advisory users learn to ignore is
worth nothing when it finally matters.
"""
# SPDX-License-Identifier: MIT

import inspect
import locale
import os
import tempfile
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

from bol import launch, perfcheck

_Usage = namedtuple("_Usage", "total used free")
# Kept before setUpModule replaces it for the rest of the module.
_real_locale_available = perfcheck.locale_available


def setUpModule():
    # Whether this host has the container's locales is not what the other
    # tests are about; ContainerLocaleTests asks it directly.
    patcher = mock.patch.object(perfcheck, "locale_available",
                                return_value=True)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)
    # Nor which edition this machine's own settings would launch.
    edition = mock.patch.object(perfcheck, "_launched_edition",
                                return_value=None)
    edition.start()
    unittest.addModuleCleanup(edition.stop)

_OPTIONS_RELATIVE = (
    "drive_c/users/steamuser/AppData/Roaming/Minecraft Bedrock/Users/"
    "15576315838024289709/games/com.mojang/minecraftpe/options.txt"
)


def _meminfo(root, available_mib, swap_total_mib=0, swap_free_mib=0):
    """A fake /proc/meminfo carrying only the fields that are read."""
    path = Path(root) / "meminfo"
    path.write_text(
        "MemTotal:       %8d kB\n"
        "MemFree:         %8d kB\n"
        "MemAvailable:   %8d kB\n"
        "SwapTotal:      %8d kB\n"
        "SwapFree:       %8d kB\n"
        % (16 * 1024 * 1024, 256 * 1024, available_mib * 1024,
           swap_total_mib * 1024, swap_free_mib * 1024))
    return path


def _prefix(root, relative=_OPTIONS_RELATIVE, **options):
    """A prefix tree holding one options.txt with the given settings."""
    path = Path(root) / "pfx" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join("%s:%s\n" % item for item in options.items())
    # Real files carry hundreds of unrelated keys; keep one so the parser is
    # never exercised on a file containing only what it looks for.
    path.write_text("keyboard_type_0_key.screenshot:113\n" + body)
    return Path(root) / "pfx"


class MemoryPressureTests(unittest.TestCase):
    def test_starved_host_is_reported_with_the_number(self):
        with tempfile.TemporaryDirectory() as td:
            problem = perfcheck.low_memory_problem(_meminfo(td, 900))
        self.assertIsNotNone(problem)
        self.assertIn("900 MiB", problem)

    def test_healthy_host_stays_quiet(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertIsNone(perfcheck.low_memory_problem(_meminfo(td, 9000)))

    def test_swap_already_in_use_is_named_as_where_the_game_goes(self):
        with tempfile.TemporaryDirectory() as td:
            meminfo = _meminfo(td, 500, swap_total_mib=16384,
                               swap_free_mib=16384 - 4700)
            problem = perfcheck.low_memory_problem(meminfo)
        self.assertIn("4.6 GiB is already in swap", problem)

    def test_reclaimable_cache_counts_as_available(self):
        # MemFree is deliberately tiny in the fixture: reading it instead of
        # MemAvailable would fire on every healthy machine.
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(
                perfcheck.available_memory_mib(_meminfo(td, 7000)), 7000)

    def test_unreadable_meminfo_is_unknown_not_a_defect(self):
        self.assertIsNone(perfcheck.available_memory_mib("/nonexistent/mem"))
        self.assertIsNone(perfcheck.low_memory_problem("/nonexistent/mem"))

    def test_swap_free_of_a_swapless_host_is_zero_not_none(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(perfcheck.swap_used_mib(_meminfo(td, 8000)), 0)

    def test_total_memory_is_the_machines_not_what_is_left(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(
                perfcheck.total_memory_mib(_meminfo(td, 900)), 16 * 1024)
        self.assertIsNone(perfcheck.total_memory_mib("/nonexistent/mem"))


class DiskSpaceTests(unittest.TestCase):
    def _usage(self, free_mib, total_mib=246 * 1024):
        return _Usage(total=total_mib << 20,
                      used=(total_mib - free_mib) << 20,
                      free=free_mib << 20)

    def test_nearly_full_volume_is_reported_with_the_percentage(self):
        with mock.patch.object(perfcheck.shutil, "disk_usage",
                               return_value=self._usage(2048)):
            problem = perfcheck.free_disk_problem("/data")
        self.assertIsNotNone(problem)
        self.assertIn("2048 MiB", problem)
        self.assertIn("99% full", problem)

    def test_roomy_volume_stays_quiet(self):
        with mock.patch.object(perfcheck.shutil, "disk_usage",
                               return_value=self._usage(80 * 1024)):
            self.assertIsNone(perfcheck.free_disk_problem("/data"))

    def test_the_shader_cache_is_named_as_the_cost(self):
        with mock.patch.object(perfcheck.shutil, "disk_usage",
                               return_value=self._usage(100)):
            problem = perfcheck.free_disk_problem("/data")
        self.assertIn("shader cache", problem)

    def test_unreadable_path_is_unknown_not_a_defect(self):
        with mock.patch.object(perfcheck.shutil, "disk_usage",
                               side_effect=OSError):
            self.assertIsNone(perfcheck.free_disk_problem("/data"))
        self.assertIsNone(perfcheck.free_disk_problem(None))


class GameOptionsTests(unittest.TestCase):
    def test_options_are_found_in_the_roaming_layout(self):
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td, gfx_viewdistance="256")
            found = perfcheck.find_options_file(prefix)
            self.assertIsNotNone(found)
            self.assertEqual(
                perfcheck.read_game_options(found)["gfx_viewdistance"], "256")

    def test_options_are_found_in_the_uwp_package_layout(self):
        relative = (
            "drive_c/users/steamuser/AppData/Local/Packages/"
            "Microsoft.MinecraftUWP_8wekyb3d8bbwe/LocalState/games/"
            "com.mojang/minecraftpe/options.txt")
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td, relative=relative, gfx_vsync="1")
            found = perfcheck.find_options_file(prefix)
            self.assertIsNotNone(found)
            self.assertEqual(
                perfcheck.read_game_options(found)["gfx_vsync"], "1")

    def test_preview_reads_its_own_settings_not_the_stable_games(self):
        preview = _OPTIONS_RELATIVE.replace(
            "/Minecraft Bedrock/", "/Minecraft Bedrock Preview/")
        self.assertNotEqual(preview, _OPTIONS_RELATIVE)
        with tempfile.TemporaryDirectory() as td:
            _prefix(td, relative=preview, gfx_max_framerate="60")
            prefix = _prefix(td, gfx_max_framerate="144")
            # The stable file is the newer one, as after a stable session.
            stable = perfcheck.find_options_file(prefix, "release")
            os.utime(stable, (stable.stat().st_mtime + 60,) * 2)
            self.assertEqual(perfcheck.read_game_options(
                perfcheck.find_options_file(prefix, "preview"))
                ["gfx_max_framerate"], "60")
            self.assertEqual(perfcheck.read_game_options(
                perfcheck.find_options_file(prefix))["gfx_max_framerate"],
                "144")
            with mock.patch.object(perfcheck, "_launched_edition",
                                   return_value="preview"):
                self.assertEqual(perfcheck.read_game_options(
                    perfcheck.find_options_file(prefix))
                    ["gfx_max_framerate"], "60")
            self.assertEqual(len(perfcheck.find_options_files(prefix)), 2)
            self.assertEqual(len(perfcheck.find_game_data_dirs(prefix)), 2)

    def test_the_login_link_to_steamuser_is_not_a_second_profile(self):
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td)
            os.symlink("steamuser", prefix / "drive_c/users/player")
            self.assertEqual(len(perfcheck.find_options_files(prefix)), 1)
            self.assertEqual(len(perfcheck.find_game_data_dirs(prefix)), 1)

    def test_a_prefix_before_the_first_launch_is_silent(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertIsNone(perfcheck.find_options_file(Path(td)))
            self.assertEqual(perfcheck.read_game_options(None), {})
            self.assertEqual(perfcheck.performance_problems(
                Path(td), None, environ={}, meminfo_path="/nonexistent"), [])

    def test_values_holding_a_colon_keep_it(self):
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td)
            path = perfcheck.find_options_file(prefix)
            path.write_text("keyboard_type_1_key.lookUp:38:2\ngfx_vsync:1\n")
            options = perfcheck.read_game_options(path)
        self.assertEqual(options["keyboard_type_1_key.lookUp"], "38:2")
        self.assertEqual(options["gfx_vsync"], "1")

    def test_malformed_values_are_ignored_rather_than_raising(self):
        options = {"gfx_viewdistance": "", "gfx_vsync": "yes"}
        self.assertIsNone(perfcheck.render_distance_chunks(options))
        self.assertIsNone(perfcheck.render_distance_problem(options))
        self.assertIsNone(perfcheck.windowed_vsync_problem(
            options, {"XDG_CURRENT_DESKTOP": "X-Cinnamon"}))


class RenderDistanceTests(unittest.TestCase):
    def test_blocks_are_converted_to_the_chunks_the_slider_shows(self):
        self.assertEqual(
            perfcheck.render_distance_chunks({"gfx_viewdistance": "640"}), 40)

    def test_extreme_distance_is_reported_in_chunks(self):
        problem = perfcheck.render_distance_problem(
            {"gfx_viewdistance": "640"})
        self.assertIsNotNone(problem)
        self.assertIn("40 chunks", problem)
        self.assertIn("main thread", problem)

    def test_ordinary_distance_stays_quiet(self):
        for blocks in ("128", "256", "384"):
            self.assertIsNone(perfcheck.render_distance_problem(
                {"gfx_viewdistance": blocks}), blocks)

    def test_the_threshold_itself_is_not_flagged(self):
        blocks = str(perfcheck.EXTREME_RENDER_CHUNKS * perfcheck.CHUNK_BLOCKS)
        self.assertIsNone(
            perfcheck.render_distance_problem({"gfx_viewdistance": blocks}))

    def test_absent_setting_is_silent(self):
        self.assertIsNone(perfcheck.render_distance_problem({}))


class WindowedVsyncTests(unittest.TestCase):
    WINDOWED_VSYNC = {"gfx_vsync": "1", "gfx_fullscreen": "0"}

    def test_compositing_desktop_with_windowed_vsync_is_reported(self):
        problem = perfcheck.windowed_vsync_problem(
            self.WINDOWED_VSYNC, {"XDG_CURRENT_DESKTOP": "X-Cinnamon"})
        self.assertIsNotNone(problem)
        self.assertIn("vsync", problem)

    def test_fullscreen_is_never_flagged(self):
        self.assertIsNone(perfcheck.windowed_vsync_problem(
            {"gfx_vsync": "1", "gfx_fullscreen": "1"},
            {"XDG_CURRENT_DESKTOP": "GNOME"}))

    def test_windowed_without_vsync_is_never_flagged(self):
        self.assertIsNone(perfcheck.windowed_vsync_problem(
            {"gfx_vsync": "0", "gfx_fullscreen": "0"},
            {"XDG_CURRENT_DESKTOP": "GNOME"}))

    def test_wayland_always_composites(self):
        self.assertTrue(perfcheck.session_is_composited(
            {"XDG_SESSION_TYPE": "wayland"}))
        self.assertTrue(perfcheck.session_is_composited(
            {"WAYLAND_DISPLAY": "wayland-0"}))

    def test_desktops_whose_compositor_is_optional_stay_unknown(self):
        # XFCE can run with or without compositing, and guessing wrong would
        # nag a user whose setup is fine.
        for desktop in ("XFCE", "MATE", "LXQt", ""):
            self.assertIsNone(perfcheck.session_is_composited(
                {"XDG_SESSION_TYPE": "x11", "XDG_CURRENT_DESKTOP": desktop}),
                desktop)
            self.assertIsNone(perfcheck.windowed_vsync_problem(
                self.WINDOWED_VSYNC,
                {"XDG_SESSION_TYPE": "x11",
                 "XDG_CURRENT_DESKTOP": desktop}), desktop)

    def test_desktop_name_is_matched_case_insensitively(self):
        self.assertTrue(perfcheck.session_is_composited(
            {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}))


class AggregateReportTests(unittest.TestCase):
    def test_every_condition_is_reported_at_once(self):
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td, gfx_viewdistance="640", gfx_vsync="1",
                             gfx_fullscreen="0")
            meminfo = _meminfo(td, 500)
            environ = {"XDG_CURRENT_DESKTOP": "X-Cinnamon"}
            with mock.patch.object(
                    perfcheck.shutil, "disk_usage",
                    return_value=_Usage(total=1 << 40, used=1 << 40, free=0)):
                problems = perfcheck.performance_problems(
                    prefix, "/data", environ=environ, meminfo_path=meminfo)
                summary = perfcheck.performance_summary(
                    prefix, "/data", environ, meminfo)
        self.assertEqual(len(problems), 4)
        self.assertEqual(summary, "4 notices")

    def test_memory_is_reported_before_the_render_distance(self):
        # Ordered by what it costs: no amount of lowering the render distance
        # rescues a host that is paging the game out.
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td, gfx_viewdistance="640")
            problems = perfcheck.performance_problems(
                prefix, None, environ={}, meminfo_path=_meminfo(td, 500))
        self.assertIn("memory is available", problems[0])
        self.assertIn("render distance", problems[1])

    def test_healthy_machine_reports_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td, gfx_viewdistance="256", gfx_vsync="1",
                             gfx_fullscreen="1")
            meminfo = _meminfo(td, 9000)
            with mock.patch.object(
                    perfcheck.shutil, "disk_usage",
                    return_value=_Usage(total=1 << 40, used=0,
                                        free=200 << 30)):
                environ = {"XDG_CURRENT_DESKTOP": "X-Cinnamon"}
                self.assertEqual(perfcheck.performance_problems(
                    prefix, "/data", environ=environ,
                    meminfo_path=meminfo), [])
                self.assertEqual(perfcheck.performance_summary(
                    prefix, "/data", environ, meminfo), "OK (nothing found)")

    def test_an_unreachable_prefix_or_volume_never_raises_at_launch(self):
        # This runs on the launch path before the game starts; a missing
        # prefix or an unreadable mount must cost a silent report, not a
        # traceback in front of a player trying to press PLAY.
        with mock.patch.object(perfcheck.shutil, "disk_usage",
                               side_effect=OSError):
            self.assertEqual(perfcheck.performance_problems(
                Path("/nonexistent/pfx"), "/nonexistent/data", environ={},
                meminfo_path="/nonexistent/meminfo"), [])

    def test_one_condition_is_summarised_in_the_singular(self):
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td, gfx_viewdistance="640")
            summary = perfcheck.performance_summary(
                prefix, None, {}, _meminfo(td, 9000))
        self.assertEqual(summary, "1 notice")


class UnlimitedFrameRateTests(unittest.TestCase):
    """Nothing pacing the render loop is what pins the GPU in the menu (#150).

    Measured on an RTX 4060: with vsync off and Max Framerate on Unlimited the
    main menu runs at ~1800 FPS for 58-72% of the card; with Max Framerate at
    60 the same menu is 60.0 FPS. The detection has to separate that case from
    every settings file where the player did choose a limit.
    """

    def test_vsync_off_and_slider_unlimited_is_unpaced(self):
        self.assertTrue(perfcheck.frame_rate_is_unlimited(
            {"gfx_vsync": "0", "gfx_max_framerate": "0"}))

    def test_vsync_alone_paces_the_loop(self):
        self.assertFalse(perfcheck.frame_rate_is_unlimited(
            {"gfx_vsync": "1", "gfx_max_framerate": "0"}))

    def test_the_slider_alone_paces_the_loop(self):
        self.assertFalse(perfcheck.frame_rate_is_unlimited(
            {"gfx_vsync": "0", "gfx_max_framerate": "60"}))

    def test_settings_never_written_are_not_unlimited(self):
        # Before the first launch there is no options.txt at all, and a
        # guess there would cap a player who never chose anything.
        self.assertFalse(perfcheck.frame_rate_is_unlimited({}))

    def test_a_file_without_the_slider_is_not_unlimited(self):
        self.assertFalse(perfcheck.frame_rate_is_unlimited(
            {"gfx_vsync": "0"}))

    def test_a_malformed_value_is_not_unlimited(self):
        self.assertFalse(perfcheck.frame_rate_is_unlimited(
            {"gfx_vsync": "0", "gfx_max_framerate": "unlimited"}))

    def test_a_missing_vsync_key_still_counts_as_off(self):
        self.assertTrue(perfcheck.frame_rate_is_unlimited(
            {"gfx_max_framerate": "0"}))

    def test_it_reads_the_condition_out_of_a_real_prefix(self):
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td, gfx_vsync="0", gfx_max_framerate="0")
            options = perfcheck.read_game_options(
                perfcheck.find_options_file(prefix))
        self.assertTrue(perfcheck.frame_rate_is_unlimited(options))


class GameFrameLimiterTests(unittest.TestCase):
    """Minecraft's own limiter spins in Wine's message pump (#173).

    It used to be reported before every launch. The launcher now holds the
    player's limit itself (FrameRateLimitTests below), so a Max Framerate is
    no longer a condition to name — it is one that has been dealt with.
    """

    def test_a_max_framerate_is_no_longer_reported(self):
        for vsync in ("0", "1"):
            with tempfile.TemporaryDirectory() as td:
                prefix = _prefix(td, gfx_vsync=vsync, gfx_max_framerate="60",
                                 gfx_fullscreen="1")
                problems = perfcheck.performance_problems(
                    prefix, None, environ={}, meminfo_path=_meminfo(td, 9000))
            self.assertEqual(problems, [], vsync)


class FrameRateLimitTests(unittest.TestCase):
    """The cap the launcher hands vkd3d-proton, and when it declines to."""

    def _apply(self, environ=None, refresh_hz=143.85, env=None,
               settings=None, xwayland=False, winewayland=False, **options):
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td, **options) if options else None
            with mock.patch.object(launch, "info"), \
                    mock.patch.object(launch, "warn") as warned:
                applied = launch._configure_frame_rate_limit(
                    env if env is not None else {},
                    {} if settings is None else settings, prefix,
                    environ=environ or {},
                    refresh_probe=lambda: refresh_hz,
                    xwayland=xwayland, winewayland=winewayland)
        return applied, warned

    def test_an_unpaced_loop_is_capped_at_the_display(self):
        env = {}
        applied, _ = self._apply(env=env, gfx_vsync="0",
                                 gfx_max_framerate="0")
        # Rounded up, and whole: the limiter reads "143.85" as no limit.
        self.assertEqual(applied, 144)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "144")

    def test_a_whole_refresh_rate_is_not_rounded_past(self):
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=60.0, gfx_vsync="0",
                                 gfx_max_framerate="0")
        self.assertEqual(applied, 60)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "60")

    def test_a_paced_loop_is_left_alone(self):
        env = {}
        applied, _ = self._apply(env=env, gfx_vsync="1",
                                 gfx_max_framerate="0")
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)

    def test_no_settings_file_means_no_cap(self):
        env = {}
        applied, _ = self._apply(env=env)
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)

    def test_an_unreadable_refresh_rate_warns_instead_of_guessing(self):
        env = {}
        applied, warned = self._apply(env=env, refresh_hz=None,
                                      gfx_vsync="0", gfx_max_framerate="0")
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)
        self.assertTrue(warned.called)

    def test_the_cap_can_be_turned_off(self):
        env = {}
        applied, _ = self._apply(env=env, environ={"BOL_FRAME_RATE": "0"},
                                 gfx_vsync="0", gfx_max_framerate="0")
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)

    def test_the_settings_switch_turns_it_off(self):
        env = {}
        applied, _ = self._apply(env=env, settings={"limit_frame_rate": False},
                                 gfx_vsync="0", gfx_max_framerate="0")
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)

    def test_the_switch_is_on_for_an_installation_that_predates_it(self):
        # Settings written before the switch existed carry no key, and the
        # uncapped menu they produce is the bug report, not a preference.
        env = {}
        applied, _ = self._apply(env=env, settings={}, gfx_vsync="0",
                                 gfx_max_framerate="0")
        self.assertEqual(applied, 144)

    def test_an_explicit_rate_outranks_the_switch(self):
        env = {}
        applied, _ = self._apply(env=env, settings={"limit_frame_rate": False},
                                 environ={"BOL_FRAME_RATE": "90"},
                                 gfx_vsync="0", gfx_max_framerate="0")
        self.assertEqual(applied, 90)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "90")

    def test_the_switch_off_needs_no_display_probe(self):
        probed = []
        env = {}
        with mock.patch.object(launch, "info"), mock.patch.object(launch, "warn"):
            applied = launch._configure_frame_rate_limit(
                env, {"limit_frame_rate": False}, None, environ={},
                refresh_probe=lambda: probed.append(1) or 143.85)
        self.assertIsNone(applied)
        self.assertEqual(probed, [])

    def test_an_explicit_rate_applies_to_a_paced_loop_too(self):
        env = {}
        applied, _ = self._apply(env=env, environ={"BOL_FRAME_RATE": "45"},
                                 gfx_vsync="1", gfx_max_framerate="60")
        self.assertEqual(applied, 45)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "45")

    def test_an_explicit_rate_never_lifts_the_players_own_limit(self):
        # The game's limiter still holds its 60, so the launcher's sits just
        # under it rather than above, where the game would spin (#173).
        env = {}
        applied, _ = self._apply(env=env, environ={"BOL_FRAME_RATE": "90"},
                                 gfx_vsync="1", gfx_max_framerate="60")
        self.assertEqual(applied, 59.88)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "59.88")

    def test_an_explicit_rate_needs_no_display_and_no_settings(self):
        env = {}
        applied, _ = self._apply(env=env, environ={"BOL_FRAME_RATE": "75"},
                                 refresh_hz=None)
        self.assertEqual(applied, 75)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "75")

    def test_a_typo_falls_back_to_the_automatic_behaviour(self):
        env = {}
        applied, warned = self._apply(
            env=env, environ={"BOL_FRAME_RATE": "sixty"},
            gfx_vsync="0", gfx_max_framerate="0")
        self.assertEqual(applied, 144)
        self.assertTrue(warned.called)

    def test_infinity_means_no_cap_rather_than_a_crash(self):
        # float("inf") parses, and the rate is rounded up to whole frames:
        # math.ceil(inf) raised OverflowError and the launch failed.
        env = {}
        applied, _ = self._apply(env=env, environ={"BOL_FRAME_RATE": "inf"},
                                 gfx_vsync="0", gfx_max_framerate="0")
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)

    def test_an_inherited_limit_is_never_overridden(self):
        env = {"VKD3D_FRAME_RATE": "30"}
        applied, _ = self._apply(env=env, gfx_vsync="0",
                                 gfx_max_framerate="0")
        self.assertIsNone(applied)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "30")

    def test_a_limit_set_by_hand_in_the_custom_environment_is_kept(self):
        # Applied to the launch environment after this runs, so it is only
        # visible through the overlaid environ — and is an answer already.
        env = {}
        applied, _ = self._apply(env=env, environ={"VKD3D_FRAME_RATE": "45"},
                                 gfx_vsync="1", gfx_max_framerate="60")
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)

    def test_the_players_own_limit_is_paced_just_under(self):
        # Under it, so the game's own limiter finds its deadline already
        # passed and never spins; it stays on, so the game's menu shows the
        # player's 60 instead of Unlimited (#202).
        env = {}
        applied, _ = self._apply(env=env, gfx_vsync="0",
                                 gfx_max_framerate="60")
        self.assertEqual(applied, 59.88)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "59.88")

    def test_the_players_own_limit_is_never_rewritten(self):
        # Rewritten as Unlimited for a session, it could never be set back to
        # Unlimited in game: that choice read like the launcher's own write,
        # and the old value came back after the game (#202).
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td, gfx_vsync="0", gfx_max_framerate="60")
            options = perfcheck.find_options_file(prefix)
            before = options.read_bytes()
            with mock.patch.object(launch, "info"), \
                    mock.patch.object(launch, "warn"):
                launch._configure_frame_rate_limit(
                    {}, {}, prefix, environ={}, refresh_probe=lambda: 60.0)
            self.assertEqual(options.read_bytes(), before)
            self.assertEqual(
                list(options.parent.glob("*.bol-max-framerate")), [])

    def test_the_players_own_limit_is_held_with_vsync_on_too(self):
        # Measured in a loaded world: vsync on, Max Framerate 60 on a 144 Hz
        # display, and the main thread at 99% of a core, about 70 points of
        # it in the kernel. The present never waits when the cap is under the
        # refresh rate, so vsync does not save the game from its own spin.
        env = {}
        applied, _ = self._apply(env=env, gfx_vsync="1",
                                 gfx_max_framerate="60")
        self.assertEqual(applied, 59.88)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "59.88")

    def test_vsync_at_the_players_limit_is_paced_just_under_it(self):
        # A display a hair faster than the game's 60 leaves its own limiter
        # waiting, spinning a core (#173); one a hair slower may be reported
        # as 60. vkd3d-proton's limiter costs a twentieth of a core instead
        # (native23, #202).
        for refresh in (60.0, 59.94, 60.05):
            env = {}
            applied, _ = self._apply(env=env, refresh_hz=refresh,
                                     gfx_vsync="1", gfx_max_framerate="60")
            self.assertEqual(applied, 59.88, refresh)
            self.assertEqual(env["VKD3D_FRAME_RATE"], "59.88", refresh)

    def test_vsync_well_under_the_players_limit_needs_no_limiter(self):
        # Vsync holds the game below its own limit, which then never waits.
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=60.0, gfx_vsync="1",
                                 gfx_max_framerate="144")
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)

    def test_vsync_on_a_fast_display_holds_a_matching_limit(self):
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=143.85, gfx_vsync="1",
                                 gfx_max_framerate="144")
        # 143.85 Hz is within the margin of the game's 144.
        self.assertEqual(applied, 143.71)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "143.71")

    def test_a_limit_under_the_refresh_rate_is_still_held(self):
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=60.0, gfx_vsync="1",
                                 gfx_max_framerate="59")
        self.assertEqual(applied, 58.88)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "58.88")

    def test_vsync_off_still_needs_the_launchers_limiter(self):
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=60.0, gfx_vsync="0",
                                 gfx_max_framerate="60")
        self.assertEqual(applied, 59.88)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "59.88")

    def test_an_unmeasured_display_keeps_the_launchers_limiter(self):
        env = {}
        applied, warned = self._apply(env=env, refresh_hz=None, gfx_vsync="1",
                                      gfx_max_framerate="60")
        self.assertEqual(applied, 59.88)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "59.88")
        self.assertFalse(warned.called)

    def test_a_display_probe_that_raises_keeps_the_launchers_limiter(self):
        def boom():
            raise OSError("no display")
        env = {}
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td, gfx_vsync="1", gfx_max_framerate="60")
            with mock.patch.object(launch, "info"), \
                    mock.patch.object(launch, "warn"):
                applied = launch._configure_frame_rate_limit(
                    env, {}, prefix, environ={}, refresh_probe=boom)
        self.assertEqual(applied, 59.88)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "59.88")

    def test_a_limit_an_older_version_left_aside_is_paced_too(self):
        env = {}
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td, gfx_vsync="1", gfx_max_framerate="0")
            options = perfcheck.find_options_file(prefix)
            options.with_name(options.name + ".bol-max-framerate") \
                .write_text("60\n")
            with mock.patch.object(launch, "info"), \
                    mock.patch.object(launch, "warn"):
                applied = launch._configure_frame_rate_limit(
                    env, {}, prefix, environ={}, refresh_probe=lambda: 60.0)
        # restore_game_frame_limits writes the 60 back before the game starts.
        self.assertEqual(applied, 59.88)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "59.88")

    def test_the_players_own_limit_needs_no_display_probe(self):
        env = {}
        applied, warned = self._apply(env=env, refresh_hz=None,
                                      gfx_vsync="0", gfx_max_framerate="75")
        self.assertEqual(applied, 74.85)
        self.assertFalse(warned.called)

    def test_the_display_switch_does_not_drop_the_players_own_limit(self):
        # The switch turns off the cap at the display's rate; the rate the
        # player chose in game is theirs, not the launcher's.
        env = {}
        applied, _ = self._apply(env=env, settings={"limit_frame_rate": False},
                                 gfx_vsync="0", gfx_max_framerate="60")
        self.assertEqual(applied, 59.88)

    def test_uncapped_on_request_leaves_the_game_to_pace_itself(self):
        env = {}
        applied, _ = self._apply(env=env, environ={"BOL_FRAME_RATE": "0"},
                                 gfx_vsync="0", gfx_max_framerate="60")
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)

    def test_a_limit_left_aside_by_an_unfinished_session_still_applies(self):
        env = {}
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td, gfx_vsync="0", gfx_max_framerate="0")
            options = perfcheck.find_options_file(prefix)
            options.with_name(options.name + ".bol-max-framerate") \
                .write_text("60\n")
            with mock.patch.object(launch, "info"), \
                    mock.patch.object(launch, "warn"):
                applied = launch._configure_frame_rate_limit(
                    env, {}, prefix, environ={},
                    refresh_probe=lambda: 143.85)
        # The player's 60, not the display's 144 the file alone would give.
        self.assertEqual(applied, 59.88)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "59.88")

    def test_the_legacy_renderer_leaves_the_game_its_own_limit(self):
        # Proton leaves vkd3d-proton out of the prefix for WineD3D, so a
        # VKD3D_FRAME_RATE holds nothing there: setting the game's limiter
        # aside left the session with no limit at all (#314).
        for vsync, framerate in (("0", "60"), ("1", "60"), ("0", "0")):
            env = {}
            applied, warned = self._apply(
                env=env, settings={"renderer": "opengl"},
                gfx_vsync=vsync, gfx_max_framerate=framerate)
            self.assertIsNone(applied, (vsync, framerate))
            self.assertNotIn("VKD3D_FRAME_RATE", env)
            self.assertFalse(warned.called)

    def test_the_legacy_renderer_set_by_hand_counts_too(self):
        env = {}
        applied, _ = self._apply(
            env=env, settings={"custom_env": "PROTON_USE_WINED3D=1"},
            gfx_vsync="0", gfx_max_framerate="60")
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)

    def test_the_legacy_renderer_the_launcher_chose_counts_too(self):
        # A GPU DXVK cannot use (#444): the launch put the switch in its env.
        env = {"PROTON_USE_WINED3D": "1"}
        applied, _ = self._apply(env=env, gfx_vsync="0",
                                 gfx_max_framerate="60")
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)

    def test_the_legacy_renderer_turned_off_by_hand_is_not_it(self):
        # Read the way Proton reads it: "0" turns it off, and the field has
        # the last word over the Renderer setting.
        env = {}
        applied, _ = self._apply(
            env=env, settings={"renderer": "opengl",
                               "custom_env": "PROTON_USE_WINED3D=0"},
            gfx_vsync="0", gfx_max_framerate="60")
        self.assertEqual(applied, 59.88)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "59.88")

    def test_an_inherited_legacy_switch_is_not_the_launchs(self):
        # The launch drops an inherited PROTON_USE_WINED3D before Proton
        # sees it; only the Renderer setting and the field decide.
        env = {}
        applied, _ = self._apply(
            env=env, environ={"PROTON_USE_WINED3D": "1"},
            gfx_vsync="0", gfx_max_framerate="60")
        self.assertEqual(applied, 59.88)

    def test_an_explicit_rate_is_named_as_ignored_by_the_legacy_renderer(self):
        env = {}
        applied, warned = self._apply(
            env=env, settings={"renderer": "opengl"},
            environ={"BOL_FRAME_RATE": "90"})
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)
        self.assertIn("Legacy compatibility renderer",
                      warned.call_args.args[0])

    # #202: under Xwayland the present-wait completes before the frame is
    # shown, so vsync alone lets frames queue: measured 139 ms from a mouse
    # movement to the moved picture at 60 Hz in gamescope, against 75 ms with
    # the game paced just under the display's rate.

    def test_xwayland_paces_an_unlimited_vsync_game_under_the_display(self):
        env = {}
        applied, warned = self._apply(env=env, refresh_hz=60.0, xwayland=True,
                                      gfx_vsync="1", gfx_max_framerate="0")
        self.assertEqual(env["VKD3D_FRAME_RATE"], "59.88")
        self.assertEqual(applied, 59.88)
        self.assertFalse(warned.called)

    def test_xwayland_paces_a_limit_vsync_already_keeps(self):
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=59.94, xwayland=True,
                                 gfx_vsync="1", gfx_max_framerate="60")
        self.assertEqual(env["VKD3D_FRAME_RATE"], "59.82")
        self.assertEqual(applied, 59.82)

    def test_the_pace_always_lands_under_the_display(self):
        for refresh in (23.976, 59.94, 59.95, 60.0, 74.97, 120.0, 143.85,
                        144.0, 165.0, 240.0, 360.0):
            env = {}
            self._apply(env=env, refresh_hz=refresh, xwayland=True,
                        gfx_vsync="1", gfx_max_framerate="0")
            rate = float(env["VKD3D_FRAME_RATE"])
            self.assertLess(rate, refresh * 0.9985, refresh)
            # Close enough that a repeated frame stays rare: one in 400+.
            self.assertGreater(rate, refresh * 0.9975, refresh)

    def test_a_fast_display_is_paced_with_its_decimals(self):
        env = {}
        self._apply(env=env, refresh_hz=143.85, xwayland=True,
                    gfx_vsync="1", gfx_max_framerate="0")
        self.assertEqual(env["VKD3D_FRAME_RATE"], "143.56")

    def test_plain_x11_leaves_vsync_alone(self):
        # Not measured there: the queue is an Xwayland one.
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=60.0, xwayland=False,
                                 gfx_vsync="1", gfx_max_framerate="0")
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)

    def test_the_switch_leaves_vsync_alone_under_xwayland(self):
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=60.0, xwayland=True,
                                 settings={"limit_frame_rate": False},
                                 gfx_vsync="1", gfx_max_framerate="0")
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=60.0, xwayland=True,
                                 settings={"limit_frame_rate": False},
                                 gfx_vsync="1", gfx_max_framerate="60")
        # Vsync and the game's own limiter both at 60: the game would spin
        # whenever the display runs a hair faster, so the launcher still
        # sits just under the player's limit. The switch is about the
        # display's rate, not the player's.
        self.assertEqual(applied, 59.88)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "59.88")

    def test_xwayland_paces_a_limit_under_the_display_just_under_it(self):
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=60.0, xwayland=True,
                                 gfx_vsync="1", gfx_max_framerate="30")
        self.assertEqual(applied, 29.94)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "29.94")

    def test_xwayland_keeps_the_cap_of_an_unpaced_loop_as_it_is(self):
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=143.85, xwayland=True,
                                 gfx_vsync="0", gfx_max_framerate="0")
        self.assertEqual(applied, 144)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "144")

    def test_an_unmeasured_display_leaves_vsync_to_pace_alone(self):
        env = {}
        applied, warned = self._apply(env=env, refresh_hz=None, xwayland=True,
                                      gfx_vsync="1", gfx_max_framerate="0")
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)
        self.assertFalse(warned.called)

    def test_an_explicit_or_inherited_rate_still_wins_under_xwayland(self):
        env = {}
        applied, _ = self._apply(env=env, environ={"BOL_FRAME_RATE": "90"},
                                 refresh_hz=60.0, xwayland=True,
                                 gfx_vsync="1", gfx_max_framerate="0")
        self.assertEqual(applied, 90)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "90")
        env = {}
        applied, _ = self._apply(env=env, environ={"VKD3D_FRAME_RATE": "45"},
                                 refresh_hz=60.0, xwayland=True,
                                 gfx_vsync="1", gfx_max_framerate="0")
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)

    def test_the_legacy_renderer_is_not_paced_under_xwayland(self):
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=60.0, xwayland=True,
                                 settings={"renderer": "opengl"},
                                 gfx_vsync="1", gfx_max_framerate="0")
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)

    # #494: through winewayland the present-wait means shown, and vkd3d-proton
    # waits on it under FIFO only. With the game's frame latency of one, an
    # 18 ms frame at 60 Hz then waits for the refresh after next: 30 FPS,
    # measured. Mailbox paced under the display kept 55.

    def test_winewayland_presents_a_vsync_game_in_paced_mailbox(self):
        env = {}
        applied, warned = self._apply(env=env, refresh_hz=60.0,
                                      winewayland=True,
                                      gfx_vsync="1", gfx_max_framerate="0")
        self.assertEqual(applied, 59.88)
        self.assertEqual(env["VKD3D_FRAME_RATE"], "59.88")
        self.assertEqual(env["VKD3D_SWAPCHAIN_PRESENT_MODE"], "MAILBOX")
        self.assertFalse(warned.called)

    def test_winewayland_paces_mailbox_under_a_lower_own_limit(self):
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=60.0, winewayland=True,
                                 gfx_vsync="1", gfx_max_framerate="30")
        self.assertEqual(applied, 29.94)
        self.assertEqual(env["VKD3D_SWAPCHAIN_PRESENT_MODE"], "MAILBOX")
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=60.0, winewayland=True,
                                 gfx_vsync="1", gfx_max_framerate="144")
        self.assertEqual(applied, 59.88)
        self.assertEqual(env["VKD3D_SWAPCHAIN_PRESENT_MODE"], "MAILBOX")

    def test_winewayland_without_vsync_keeps_its_present_mode(self):
        # vkd3d-proton already presents an unsynced game in mailbox or
        # immediate, without waiting on the present.
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=60.0, winewayland=True,
                                 gfx_vsync="0", gfx_max_framerate="0")
        self.assertEqual(applied, 60)
        self.assertNotIn("VKD3D_SWAPCHAIN_PRESENT_MODE", env)

    def test_the_switch_leaves_vsync_alone_under_winewayland(self):
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=60.0, winewayland=True,
                                 settings={"limit_frame_rate": False},
                                 gfx_vsync="1", gfx_max_framerate="0")
        self.assertIsNone(applied)
        self.assertEqual(env, {})

    def test_a_present_mode_set_by_hand_is_left_alone(self):
        env = {}
        applied, _ = self._apply(
            env=env, refresh_hz=60.0, winewayland=True,
            environ={"VKD3D_SWAPCHAIN_PRESENT_MODE": "FIFO"},
            gfx_vsync="1", gfx_max_framerate="0")
        self.assertIsNone(applied)
        self.assertEqual(env, {})

    def test_winewayland_keeps_fifo_on_an_unmeasured_display(self):
        # Mailbox without a pace would draw as fast as the GPU goes.
        env = {}
        applied, warned = self._apply(env=env, refresh_hz=None,
                                      winewayland=True,
                                      gfx_vsync="1", gfx_max_framerate="0")
        self.assertIsNone(applied)
        self.assertEqual(env, {})
        self.assertFalse(warned.called)

    def test_an_explicit_rate_or_the_legacy_renderer_keep_fifo(self):
        env = {}
        applied, _ = self._apply(env=env, environ={"BOL_FRAME_RATE": "90"},
                                 refresh_hz=60.0, winewayland=True,
                                 gfx_vsync="1", gfx_max_framerate="0")
        self.assertEqual(applied, 90)
        self.assertNotIn("VKD3D_SWAPCHAIN_PRESENT_MODE", env)
        env = {}
        applied, _ = self._apply(env=env, refresh_hz=60.0, winewayland=True,
                                 settings={"renderer": "opengl"},
                                 gfx_vsync="1", gfx_max_framerate="0")
        self.assertIsNone(applied)
        self.assertEqual(env, {})

    def test_a_display_probe_that_raises_never_fails_a_launch(self):
        env = {}
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td, gfx_vsync="0", gfx_max_framerate="0")
            with mock.patch.object(launch, "_screen_refresh_hz",
                                   side_effect=OSError) as probed, \
                    mock.patch.object(launch, "warn"):
                applied = launch._configure_frame_rate_limit(
                    env, {}, prefix, environ={})
        # The real probe is what a launch with no seam supplied reaches for.
        self.assertTrue(probed.called)
        self.assertIsNone(applied)
        self.assertNotIn("VKD3D_FRAME_RATE", env)


class XwaylandDetectionTests(unittest.TestCase):
    """Which sessions get vsync paced under the refresh rate."""

    def test_an_x11_game_on_a_wayland_desktop(self):
        with mock.patch.object(launch, "in_gamescope_session",
                               return_value=False):
            self.assertTrue(launch._draws_through_xwayland(
                "x11", "wayland-0", False, {}))

    def test_the_gamescope_the_launcher_starts(self):
        with mock.patch.object(launch, "in_gamescope_session",
                               return_value=False):
            self.assertTrue(launch._draws_through_xwayland(
                "x11", None, True, {}))

    def test_steam_game_mode_gives_x11_clients_no_wayland_display(self):
        # Where the bench ran: gamescope's Xwayland, no WAYLAND_DISPLAY.
        self.assertTrue(launch._draws_through_xwayland(
            "x11", None, False,
            {"GAMESCOPE_WAYLAND_DISPLAY": "gamescope-0", "DISPLAY": ":1"}))

    def test_winewayland_draws_to_the_compositor_itself(self):
        with mock.patch.object(launch, "in_gamescope_session",
                               return_value=True):
            self.assertFalse(launch._draws_through_xwayland(
                "wayland", "wayland-0", True, {}))

    def test_a_plain_x11_server(self):
        with mock.patch.object(launch, "in_gamescope_session",
                               return_value=False) as probed:
            self.assertFalse(launch._draws_through_xwayland(
                "x11", None, False, {"DISPLAY": ":0"}))
        probed.assert_called_once_with({"DISPLAY": ":0"})


class GameWindowNoteTests(unittest.TestCase):
    """The launch log names the game's window (#494)."""

    def note(self, backend, wl, disp, own_gamescope=False, environ=None):
        return launch._game_window_note(backend, wl, disp, own_gamescope,
                                        {} if environ is None else environ)

    def test_an_x11_game_on_a_wayland_desktop_is_named_xwayland(self):
        note = self.note("x11", "wayland-0", ":0")
        self.assertTrue(note.startswith("Game window: XWayland"))
        self.assertIn("Settings ▸ Advanced ▸ Game window", note)

    def test_winewayland_is_named(self):
        note = self.note("wayland", "wayland-0", ":0")
        self.assertTrue(note.startswith("Game window: Wayland"))
        self.assertIn("winewayland", note)
        self.assertIn("Settings ▸ Advanced ▸ Game window", note)

    def test_xwayland_is_not_offered_where_there_is_no_x_display(self):
        # A Wayland desktop without XWayland (#592).
        note = self.note("wayland", "wayland-0", None)
        self.assertTrue(note.startswith("Game window: Wayland"))
        self.assertIn("no X display", note)
        self.assertNotIn("Settings", note)

    def test_gamescope_is_named_whoever_started_it(self):
        self.assertEqual(self.note("x11", "wayland-0", ":1", True),
                         "Game window: X11, in gamescope.")
        self.assertEqual(
            self.note("x11", None, ":1",
                      environ={"GAMESCOPE_WAYLAND_DISPLAY": "gamescope-0"}),
            "Game window: X11, in gamescope.")

    def test_a_plain_x11_server_has_nothing_to_choose(self):
        self.assertIsNone(self.note("x11", None, ":0"))

    def test_wayland_asked_without_a_compositor_is_not_named_wayland(self):
        self.assertIsNone(self.note("wayland", None, ":0"))


class FrameRateDeliveryTests(unittest.TestCase):
    """How a limit with decimals gets past Proton to vkd3d-proton.

    Proton turns VKD3D_FRAME_RATE into DXVK's whole-number dxgi.maxFrameRate,
    where 59.88 means no limit at all; Wine adds the prefix's HKCU\\Environment
    to the game's environment behind Proton's back.
    """

    def _prefix(self, root, user=None):
        from tests.test_wine_registry import SYSTEM, USER
        prefix = Path(root) / "pfx"
        prefix.mkdir()
        (prefix / "system.reg").write_bytes(SYSTEM)
        (prefix / "user.reg").write_bytes(user or USER)
        return prefix

    def _user_value(self, prefix):
        for line in (prefix / "user.reg").read_text().splitlines():
            if line.startswith('"VKD3D_FRAME_RATE"='):
                return line.split("=", 1)[1].strip('"')
        return None

    def test_a_rate_with_decimals_moves_into_the_prefix(self):
        with tempfile.TemporaryDirectory() as td:
            prefix = self._prefix(td)
            env = {"VKD3D_FRAME_RATE": "59.88", "OTHER": "1"}
            delivered = launch._deliver_frame_rate_limit(env, prefix)
            self.assertEqual(delivered, "59.88")
            self.assertEqual(self._user_value(prefix), "59.88")
            # Gone from what Proton sees, which would make it no limit.
            self.assertEqual(env, {"OTHER": "1"})
            # The prefix's other environment values are untouched.
            self.assertIn('"TEMP"=', (prefix / "user.reg").read_text())

    def test_a_whole_rate_stays_with_proton(self):
        with tempfile.TemporaryDirectory() as td:
            prefix = self._prefix(td)
            env = {"VKD3D_FRAME_RATE": "60"}
            self.assertIsNone(launch._deliver_frame_rate_limit(env, prefix))
            self.assertEqual(env, {"VKD3D_FRAME_RATE": "60"})
            self.assertIsNone(self._user_value(prefix))

    def test_the_previous_sessions_pace_does_not_outlive_it(self):
        # Otherwise it would outrank the whole-number limit Proton passes on.
        for env in ({}, {"VKD3D_FRAME_RATE": "144"}):
            with tempfile.TemporaryDirectory() as td:
                prefix = self._prefix(td)
                launch._deliver_frame_rate_limit(
                    {"VKD3D_FRAME_RATE": "59.88"}, prefix)
                self.assertEqual(self._user_value(prefix), "59.88")
                self.assertIsNone(
                    launch._deliver_frame_rate_limit(dict(env), prefix))
                self.assertIsNone(self._user_value(prefix), env)

    def test_a_running_prefix_costs_the_pace_not_the_launch(self):
        from bol.log import BolError
        with tempfile.TemporaryDirectory() as td:
            prefix = self._prefix(td)
            env = {"VKD3D_FRAME_RATE": "59.88"}
            with mock.patch("bol.prefix.require_prefix_idle",
                            side_effect=BolError("prefix active")), \
                    mock.patch.object(launch, "warn") as warned:
                self.assertIsNone(launch._deliver_frame_rate_limit(env, prefix))
            # Through Proton it would mean no limit; vsync still paces.
            self.assertNotIn("VKD3D_FRAME_RATE", env)
            self.assertTrue(warned.called)
            self.assertIsNone(self._user_value(prefix))

    def test_a_running_prefix_with_nothing_to_deliver_is_quiet(self):
        from bol.log import BolError
        with tempfile.TemporaryDirectory() as td:
            prefix = self._prefix(td)
            env = {"VKD3D_FRAME_RATE": "60"}
            with mock.patch("bol.prefix.require_prefix_idle",
                            side_effect=BolError("prefix active")), \
                    mock.patch.object(launch, "warn") as warned:
                self.assertIsNone(launch._deliver_frame_rate_limit(env, prefix))
            self.assertEqual(env, {"VKD3D_FRAME_RATE": "60"})
            self.assertFalse(warned.called)

    def test_the_launch_delivers_after_the_custom_environment(self):
        # A rate with decimals typed into the Advanced field is applied by
        # apply_custom_env, and must still be moved past Proton.
        # The GDK launch: a UWP build runs on wine-uwp, without Proton.
        source = inspect.getsource(launch._launch_once)
        custom = source.index("apply_custom_env(env, s.get(")
        deliver = source.index("_deliver_frame_rate_limit(env)")
        started = source.index("glog = _open_game_log()")
        self.assertLess(custom, deliver)
        self.assertLess(deliver, started)


class LateFramesOverlapTests(unittest.TestCase):
    """The rate vkd3d-proton lets frames overlap under (#494)."""

    NAME = "VKD3D_SWAPCHAIN_ADAPTIVE_LATENCY_RATE"

    def _apply(self, env, refresh_hz=60.0, settings=None, environ=None):
        rate = launch._let_late_frames_overlap(
            env, settings or {}, environ=environ or {},
            refresh_probe=lambda: refresh_hz)
        return rate, env.get(self.NAME)

    def test_it_is_the_displays_rate(self):
        self.assertEqual(self._apply({}, 143.85), (143.85, "143.85"))

    def test_a_lower_pace_wins_over_the_display(self):
        self.assertEqual(self._apply({"VKD3D_FRAME_RATE": "59.88"}, 144.0),
                         (59.88, "59.88"))

    def test_a_cap_above_the_display_does_not_raise_it(self):
        # A frame that makes the display is on time, whatever the cap.
        self.assertEqual(self._apply({"VKD3D_FRAME_RATE": "240"}, 60.0),
                         (60.0, "60.00"))

    def test_a_pace_set_by_hand_counts(self):
        self.assertEqual(
            self._apply({}, 60.0, environ={"VKD3D_FRAME_RATE": "30"}),
            (30.0, "30.00"))

    def test_an_unmeasured_display_leaves_the_pace(self):
        self.assertEqual(self._apply({"VKD3D_FRAME_RATE": "75"}, None),
                         (75.0, "75.00"))

    def test_nothing_known_changes_nothing(self):
        self.assertEqual(self._apply({}, None), (None, None))

    def test_a_probe_that_raises_costs_nothing(self):
        def boom():
            raise OSError("no display")
        env = {}
        self.assertIsNone(launch._let_late_frames_overlap(
            env, {}, environ={}, refresh_probe=boom))
        self.assertEqual(env, {})

    def test_a_value_set_by_hand_is_left_alone(self):
        self.assertEqual(self._apply({self.NAME: "0"}), (None, "0"))
        self.assertEqual(self._apply({}, environ={self.NAME: "0"}),
                         (None, None))

    def test_the_legacy_renderer_has_no_use_for_it(self):
        self.assertEqual(self._apply({}, settings={"renderer": "opengl"}),
                         (None, None))

    def test_the_launch_sets_it_once_the_pace_is_known(self):
        source = inspect.getsource(launch._launch_once)
        self.assertLess(source.index("_configure_frame_rate_limit("),
                        source.index("_let_late_frames_overlap("))
        self.assertLess(source.index("_let_late_frames_overlap("),
                        source.index("_deliver_frame_rate_limit(env)"))


class LaunchWiringTests(unittest.TestCase):
    def _warn_once(self, environ, problems=("something costs frames",)):
        with mock.patch.object(launch, "performance_problems",
                               return_value=list(problems)) as detected, \
                mock.patch.object(launch, "active_prefix",
                                  return_value=Path("/pfx")), \
                mock.patch.object(launch, "warn") as warned, \
                mock.patch.dict(os.environ, environ, clear=True):
            launch._warn_if_performance_degraded()
        return detected, warned

    def test_each_condition_is_warned_about_at_launch(self):
        _, warned = self._warn_once({}, ("first cost", "second cost"))
        self.assertEqual(warned.call_count, 2)
        self.assertEqual(warned.call_args_list[0][0][0], "first cost")

    def test_a_clean_machine_launches_without_a_word(self):
        _, warned = self._warn_once({}, ())
        self.assertFalse(warned.called)

    def test_the_check_can_be_silenced(self):
        detected, warned = self._warn_once({"BOL_SKIP_PERF_CHECK": "1"})
        self.assertFalse(warned.called)
        # Silenced means not even looked at: no statvfs, no prefix walk.
        self.assertFalse(detected.called)

    def test_it_reads_the_live_prefix_and_data_directory(self):
        detected, _ = self._warn_once({})
        self.assertEqual(detected.call_args[0][0], Path("/pfx"))
        self.assertEqual(detected.call_args[0][1], launch.DATA)

    def test_the_launch_passes_its_settings_and_says_it_is_launching(self):
        settings = {"renderer": "opengl"}
        with mock.patch.object(launch, "performance_problems",
                               return_value=[]) as detected, \
                mock.patch.object(launch, "active_prefix",
                                  return_value=Path("/pfx")), \
                mock.patch.dict(os.environ, {}, clear=True):
            launch._warn_if_performance_degraded(settings=settings)
        kwargs = detected.call_args[1]
        self.assertIs(kwargs["settings"], settings)
        self.assertTrue(kwargs["launching"])
        self.assertIs(kwargs["refresh_probe"], launch._screen_refresh_hz)
        source = inspect.getsource(launch._launch_once)
        self.assertIn("_warn_if_performance_degraded(settings=s)", source)


if __name__ == "__main__":
    unittest.main()


class ContainerLocaleTests(unittest.TestCase):
    """A locale the host lacks is rebuilt by pressure-vessel at every launch."""

    def _problem(self, environ, present, flatpak=False, kept="failed"):
        with tempfile.TemporaryDirectory() as td:
            info = Path(td) / ".flatpak-info"
            if flatpak:
                info.write_text("[Application]\n")
            return perfcheck.container_locale_problem(
                environ, available=lambda name: name in present,
                flatpak_info=info, kept_state=kept)

    def test_quiet_while_the_launcher_keeps_or_will_keep_a_copy(self):
        # bol.slr_locales builds the locales once and hands them over at
        # every later launch: only a copy it could not build still costs.
        for kept in ("cached", "pending", "none-needed", None):
            self.assertIsNone(self._problem(
                {"LANG": "fr_FR.UTF-8"}, {"fr_FR.UTF-8"}, kept=kept), kept)
        problem = self._problem({"LANG": "fr_FR.UTF-8"}, {"fr_FR.UTF-8"})
        self.assertIn("slr-locales.log", problem)

    def test_a_missing_en_us_is_named_with_the_fix(self):
        problem = self._problem({"LANG": "fr_FR.UTF-8"}, {"fr_FR.UTF-8"})
        self.assertIn("en_US.UTF-8", problem)
        self.assertNotIn("fr_FR", problem)
        self.assertIn("locale-gen", problem)

    def test_the_players_own_locale_counts_too(self):
        problem = self._problem({"LANG": "de_DE.UTF-8"}, {"en_US.UTF-8"})
        self.assertIn("de_DE.UTF-8", problem)

    def test_quiet_when_everything_is_there_or_cannot_be_helped(self):
        both = {"en_US.UTF-8", "fr_FR.UTF-8"}
        self.assertIsNone(self._problem({"LANG": "fr_FR.UTF-8"}, both))
        self.assertIsNone(self._problem({"LANG": "C.UTF-8"}, {"en_US.UTF-8"}))
        self.assertIsNone(self._problem({"LANG": "fr_FR.UTF-8"}, set(),
                                        flatpak=True))
        self.assertIsNone(self._problem(
            {"LANG": "fr_FR.UTF-8", "PRESSURE_VESSEL_GENERATE_LOCALES": "0"},
            set()))

    def test_an_unknown_answer_says_nothing(self):
        self.assertIsNone(perfcheck.container_locale_problem(
            {"LANG": "fr_FR.UTF-8"}, available=lambda _name: None,
            flatpak_info=Path("/nonexistent/.flatpak-info"),
            kept_state="failed"))

    def test_glibc_is_asked_without_changing_this_process(self):
        before = locale.setlocale(locale.LC_CTYPE)
        self.assertIn(_real_locale_available("C.UTF-8"), (True, None))
        self.assertIn(_real_locale_available("xx_NOWHERE.UTF-8"),
                      (False, None))
        self.assertEqual(locale.setlocale(locale.LC_CTYPE), before)


def _sys(root, files):
    """A fake /sys holding ``files`` ({relative path: content})."""
    root = Path(root) / "sys"
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content + "\n")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _policies(count=2, **fields):
    """cpufreq policy files, the same fields in every policy."""
    return {"devices/system/cpu/cpufreq/policy%d/%s" % (n, name): value
            for n in range(count) for name, value in fields.items()}


_EPP_DESKTOP = _policies(scaling_driver="amd-pstate-epp",
                         scaling_governor="powersave",
                         energy_performance_preference="balance_performance",
                         scaling_max_freq="5000000",
                         cpuinfo_max_freq="5000000")


class PowerSavingTests(unittest.TestCase):
    """A power-saving mode halves a laptop's frame rate silently (#493)."""

    def _reasons(self, files):
        with tempfile.TemporaryDirectory() as td:
            return perfcheck.power_saving_reasons(_sys(td, files))

    def test_a_desktop_on_its_default_governor_is_left_alone(self):
        # amd-pstate-epp and intel_pstate run "powersave" by default, and it
        # still raises the clock under load.
        self.assertEqual(self._reasons(_EPP_DESKTOP), [])
        self.assertEqual(self._reasons(_policies(
            scaling_driver="intel_pstate", scaling_governor="powersave",
            energy_performance_preference="balance_power")), [])
        self.assertEqual(self._reasons({}), [])

    def test_the_power_saver_profile_is_named(self):
        files = dict(_EPP_DESKTOP)
        files["firmware/acpi/platform_profile"] = "low-power"
        self.assertEqual(self._reasons(files),
                         ['the power profile is "low-power"'])
        files["firmware/acpi/platform_profile"] = "balanced"
        self.assertEqual(self._reasons(files), [])

    def test_an_energy_preference_of_power_on_every_core_is_named(self):
        files = dict(_EPP_DESKTOP)
        files.update(_policies(energy_performance_preference="power"))
        self.assertIn("energy preference", self._reasons(files)[0])
        # One core left on another preference is not a mode.
        files["devices/system/cpu/cpufreq/policy0/"
              "energy_performance_preference"] = "balance_performance"
        self.assertEqual(self._reasons(files), [])

    def test_a_generic_powersave_governor_pins_the_clock(self):
        reasons = self._reasons(_policies(scaling_driver="acpi-cpufreq",
                                          scaling_governor="powersave"))
        self.assertEqual(len(reasons), 1)
        self.assertIn("acpi-cpufreq", reasons[0])
        self.assertEqual(self._reasons(_policies(
            scaling_driver="acpi-cpufreq", scaling_governor="schedutil")), [])

    def test_turbo_turned_off_is_named(self):
        for files in ({"devices/system/cpu/intel_pstate/no_turbo": "1"},
                      {"devices/system/cpu/cpufreq/boost": "0"}):
            self.assertEqual(self._reasons(files),
                             ["the processor's turbo boost is turned off"])
        self.assertEqual(self._reasons(
            {"devices/system/cpu/intel_pstate/no_turbo": "0",
             "devices/system/cpu/cpufreq/boost": "1"}), [])

    def test_a_clock_ceiling_far_under_the_top_is_named(self):
        files = dict(_EPP_DESKTOP)
        files.update(_policies(scaling_max_freq="2000000"))
        self.assertEqual(self._reasons(files),
                         ["the processor is held to 40% of its top clock"])
        self.assertEqual(self._reasons(
            {"devices/system/cpu/intel_pstate/max_perf_pct": "30"}),
            ["the processor is held to 30% of its top clock"])
        files.update(_policies(scaling_max_freq="4500000"))
        self.assertEqual(self._reasons(files), [])

    def test_graphics_held_to_their_lowest_clocks_are_named(self):
        amd = self._reasons({
            "class/drm/card0/device/power_dpm_force_performance_level": "low",
            "class/drm/card0-eDP-1/status": "connected"})
        self.assertEqual(amd, ["the AMD graphics card is forced to its "
                               "lowest clocks"])
        self.assertEqual(self._reasons({
            "class/drm/card0/device/power_dpm_force_performance_level":
                "auto"}), [])
        intel = self._reasons({"class/drm/card1/gt_max_freq_mhz": "300",
                               "class/drm/card1/gt_RP0_freq_mhz": "1300"})
        self.assertEqual(intel, ["the Intel graphics are held to 300 of "
                                 "their 1300 MHz"])
        xe = self._reasons({
            "class/drm/card1/device/tile0/gt0/freq0/max_freq": "400",
            "class/drm/card1/device/tile0/gt0/freq0/rp0_freq": "1500"})
        self.assertEqual(len(xe), 1)

    def test_the_advice_says_how_to_leave_the_mode_and_mentions_battery(self):
        files = {"firmware/acpi/platform_profile": "low-power",
                 "class/power_supply/BAT0/type": "Battery",
                 "class/power_supply/BAT0/status": "Discharging",
                 "class/power_supply/hidpp_battery_0/type": "Battery",
                 "class/power_supply/hidpp_battery_0/scope": "Device",
                 "class/power_supply/hidpp_battery_0/status": "Discharging"}
        with tempfile.TemporaryDirectory() as td:
            root = _sys(td, files)
            problem = perfcheck.power_saving_problem(root)
            self.assertTrue(perfcheck.on_battery(root))
        self.assertIn("on battery", problem)
        self.assertIn("Balanced or Performance", problem)
        self.assertIn("BOL_SKIP_PERF_CHECK=1", problem)

    def test_a_mouse_battery_is_not_the_laptops(self):
        files = {"class/power_supply/hidpp_battery_0/type": "Battery",
                 "class/power_supply/hidpp_battery_0/scope": "Device",
                 "class/power_supply/hidpp_battery_0/status": "Discharging",
                 "class/power_supply/AC/type": "Mains"}
        with tempfile.TemporaryDirectory() as td:
            self.assertIsNone(perfcheck.on_battery(_sys(td, files)))
            self.assertIsNone(perfcheck.power_saving_problem(_sys(td, {})))


class LowFrameCapTests(unittest.TestCase):
    """"30 FPS whatever I lower" is usually a limit someone set (#493)."""

    def _problem(self, options=None, settings=None, environ=None,
                 refresh=None, files=None):
        probe = mock.Mock(return_value=refresh)
        with tempfile.TemporaryDirectory() as td:
            for name, text in (files or {}).items():
                path = Path(td) / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            problem = perfcheck.low_frame_cap_problem(
                options or {}, settings or {}, environ or {}, probe,
                config_home=td)
        return problem, probe

    def test_a_frame_rate_variable_of_30_is_named_where_it_was_set(self):
        problem, _ = self._problem(environ={"BOL_FRAME_RATE": "30"})
        self.assertIn("BOL_FRAME_RATE=30 in the launcher's environment",
                      problem)
        problem, _ = self._problem(
            settings={"custom_env": "VKD3D_FRAME_RATE=24 DXVK_HUD=fps"})
        self.assertIn("VKD3D_FRAME_RATE=24 in the custom environment",
                      problem)

    def test_ordinary_limits_are_not_reported(self):
        for environ in ({"BOL_FRAME_RATE": "60"}, {"BOL_FRAME_RATE": "0"},
                        {"BOL_FRAME_RATE": "off"},
                        {"VKD3D_FRAME_RATE": "59.88"}):
            self.assertIsNone(self._problem(environ=environ)[0], environ)
        for limit in ("0", "60", "", "junk"):
            self.assertIsNone(self._problem(
                {"gfx_max_framerate": limit, "gfx_vsync": "0"})[0], limit)

    def test_the_games_own_slider_is_named(self):
        problem, _ = self._problem({"gfx_max_framerate": "30"})
        self.assertIn("Max Framerate of 30 FPS", problem)
        self.assertIn("cannot raise the frame rate past it", problem)

    def test_mangohud_fps_limit_counts_only_while_mangohud_is_on(self):
        inline = {"MANGOHUD": "1", "MANGOHUD_CONFIG": "fps,fps_limit=30"}
        self.assertIn("MangoHud's fps_limit of 30 FPS",
                      self._problem(environ=inline)[0])
        self.assertIsNone(self._problem(
            environ={"MANGOHUD_CONFIG": "fps_limit=30"})[0])
        conf = {"MangoHud/MangoHud.conf": "# fps_limit=60\nfps_limit=25+60\n"}
        self.assertIn("fps_limit of 25 FPS", self._problem(
            environ={"MANGOHUD": "1"}, files=conf)[0])
        self.assertIn("fps_limit of 25 FPS", self._problem(
            environ={"MANGOHUD": "1", "MANGOHUD_CONFIG": "read_cfg,fps"},
            files=conf)[0])
        # Without read_cfg, MANGOHUD_CONFIG replaces the file.
        self.assertIsNone(self._problem(
            environ={"MANGOHUD": "1", "MANGOHUD_CONFIG": "fps"},
            files=conf)[0])

    def test_a_30_hz_display_holds_a_vsynced_game(self):
        problem, probe = self._problem({"gfx_vsync": "1"}, refresh=30.0)
        self.assertIn("cannot draw more than 30 frames per second", problem)
        self.assertIn("vsync holds it to", problem)
        self.assertIn("60 Hz or more", problem)
        self.assertIsNone(self._problem({"gfx_vsync": "1"}, refresh=59.95)[0])

    def test_and_so_does_the_launchers_cap_at_its_rate(self):
        unlimited = {"gfx_vsync": "0", "gfx_max_framerate": "0"}
        problem, _ = self._problem(unlimited, refresh=30.0)
        self.assertIn("the launcher caps it at", problem)
        # Where the launcher does not cap, the display does not bind.
        for settings, environ in (({"limit_frame_rate": False}, {}),
                                  ({"renderer": "opengl"}, {}),
                                  ({}, {"BOL_FRAME_RATE": "0"}),
                                  ({}, {"VKD3D_FRAME_RATE": "144"})):
            self.assertIsNone(self._problem(
                unlimited, settings, environ, refresh=30.0)[0], settings)

    def test_the_display_is_not_asked_when_its_rate_cannot_bind(self):
        _, probe = self._problem({"gfx_vsync": "0", "gfx_max_framerate": "90"},
                                 refresh=30.0)
        self.assertFalse(probe.called)
        _, probe = self._problem({"gfx_vsync": "1",
                                  "gfx_max_framerate": "20"}, refresh=30.0)
        self.assertFalse(probe.called)

    def test_a_display_that_cannot_be_read_says_nothing(self):
        probe = mock.Mock(side_effect=OSError("no display"))
        self.assertIsNone(perfcheck.low_frame_cap_problem(
            {"gfx_vsync": "1"}, {}, {}, probe))


class LegacyRendererTests(unittest.TestCase):
    """Legacy copied from an old issue costs a card with Vulkan 1.3 (#493)."""

    CASES = (
        ({"renderer": "auto"}, ()),
        ({"renderer": "opengl"}, ("setting",)),
        ({"custom_env": "PROTON_USE_WINED3D=1"}, ("custom",)),
        ({"renderer": "legacy", "custom_env": "PROTON_USE_WINED3D=1"},
         ("custom", "setting")),
        ({"renderer": "opengl", "custom_env": "PROTON_USE_WINED3D=0"}, ()),
        ({"renderer": "opengl", "custom_env": "PROTON_USE_WINED3D="}, ()),
        (None, ()),
    )

    def test_what_turns_it_on_matches_what_the_launch_does(self):
        for settings, sources in self.CASES:
            self.assertEqual(perfcheck.legacy_renderer_sources(settings),
                             sources, settings)
            self.assertEqual(launch._renders_through_wined3d(settings),
                             bool(sources), settings)

    def test_the_advice_names_the_place_to_turn_it_off(self):
        setting = perfcheck.legacy_renderer_problem({"renderer": "opengl"})
        self.assertIn("turn that switch off", setting)
        # The switch sits in the Graphics section, not on the card row.
        self.assertIn("Settings ▸ Advanced ▸ Graphics turns", setting)
        custom = perfcheck.legacy_renderer_problem(
            {"custom_env": "PROTON_USE_WINED3D=1"})
        self.assertIn("remove PROTON_USE_WINED3D", custom)
        self.assertNotIn("switch", custom)
        both = perfcheck.legacy_renderer_problem(
            {"renderer": "opengl", "custom_env": "PROTON_USE_WINED3D=1"})
        self.assertIn("both its switch", both)
        self.assertIsNone(perfcheck.legacy_renderer_problem({}))


class SettingsAwareReportTests(unittest.TestCase):
    """The launcher-side checks run only for callers passing the settings."""

    def _problems(self, settings, files=None, launching=False, gpus=(),
                  rendered=None):
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td, gfx_viewdistance="256", gfx_vsync="0",
                             gfx_max_framerate="60")
            with mock.patch("bol.gpus.rendered_on",
                            return_value=rendered or []):
                return perfcheck.performance_problems(
                    prefix, None, environ={},
                    meminfo_path=_meminfo(td, 9000), settings=settings,
                    sys_root=_sys(td, files or {}), gpus=list(gpus),
                    logs_dir=td, launching=launching,
                    refresh_probe=lambda: 60.0)

    def test_a_healthy_machine_still_reports_nothing(self):
        self.assertEqual(self._problems({}), [])

    def test_legacy_and_a_power_saving_mode_are_both_reported(self):
        problems = self._problems(
            {"renderer": "opengl"},
            {"firmware/acpi/platform_profile": "low-power"})
        self.assertEqual(len(problems), 2)
        self.assertIn("Legacy compatibility renderer", problems[0])
        self.assertIn("low-power", problems[1])

    def test_without_settings_the_launcher_side_is_not_looked_at(self):
        with tempfile.TemporaryDirectory() as td:
            prefix = _prefix(td, gfx_max_framerate="30")
            with mock.patch.object(perfcheck, "power_saving_problem") as p:
                self.assertEqual(perfcheck.performance_problems(
                    prefix, None, environ={},
                    meminfo_path=_meminfo(td, 9000)), [])
        self.assertFalse(p.called)

    def test_a_check_that_breaks_costs_only_its_own_notice(self):
        with mock.patch.object(perfcheck, "power_saving_problem",
                               side_effect=RuntimeError("sysfs")):
            problems = self._problems({"renderer": "opengl"})
        self.assertEqual(len(problems), 1)

    def test_a_launch_leaves_out_a_card_choice_the_log_predates(self):
        from bol import gpus as gpu_module
        cards = [gpu_module.Gpu("0000:00:02.0", "8086", "3e9b", "i915", True,
                                "Intel UHD Graphics 630"),
                 gpu_module.Gpu("0000:01:00.0", "10de", "25a2", "nvidia",
                                False, "NVIDIA GeForce RTX 3050 Mobile")]
        settings = {"gpu": "0000:01:00.0"}
        drew = [("Intel(R) UHD Graphics 630 (CFL GT2)", "8086:3e9b")]
        later = self._problems(settings, gpus=cards, rendered=drew)
        self.assertEqual(len(later), 1)
        self.assertIn("could not reach the chosen card", later[0])
        self.assertEqual(self._problems(settings, gpus=cards, rendered=drew,
                                        launching=True), [])
        # With the system's choice the log answers at launch too.
        auto = self._problems({}, gpus=cards, rendered=drew, launching=True)
        self.assertIn("not on the NVIDIA GeForce RTX 3050 Mobile", auto[0])
