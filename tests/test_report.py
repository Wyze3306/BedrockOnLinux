"""Collecting a problem report and getting it out: relay and browser.

The relay tests post to a real relay on loopback that files into a fake
GitHub (tests/reportharness.py). No request leaves the machine.
"""
# SPDX-License-Identifier: MIT

import importlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, unquote, urlsplit

from bol import report, scrub
from tests import reportharness
from tests.test_scrub import KNOWN, SECRETS, TRAPPED

SETTINGS = {
    "proton_source": "winegdk", "renderer": "opengl",
    "limit_frame_rate": False, "mc_version": "1.26.60.5",
    "game_dir": "/data/people/marguerite/Jeux de Marguerite/mc",
    "injector_dll_path": "/data/people/marguerite/Mods/secret.dll",
    "injector_dll_url": "https://mods.example.net/x.dll?key=abc",
    "proton_dir": "", "gamescope": "-f -W 2560",
    "custom_env": ("VKD3D_CONFIG=dxr MANGOHUD=1 MY_API_KEY=s3cr3tvalue "
                   "HTTP_PROXY=http://marguerite:pw@proxy WINEDEBUG=+gdkc"),
}


class CollectionCase(unittest.TestCase):
    """A report collected from a logs folder full of traps."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.logs = Path(self.directory.name) / "logs"
        self.logs.mkdir()
        (self.logs / "minecraft.log").write_text(TRAPPED, encoding="utf-8")
        (self.logs / "proton.log").write_text(TRAPPED, encoding="utf-8")
        (self.logs / "store-login.log").write_text(TRAPPED, encoding="utf-8")
        # Never part of a report, whatever is in the folder.
        (self.logs / "xcurl.log").write_text(
            "GET /users/me -> {\"gamertag\": \"xXDragonSlayer42Xx\"}")
        (self.logs / "notes.txt").write_text("marguerite's notes")
        # The row only appears where the driver is loaded; the runner's
        # hardware is not what this case is about.
        nvidia = mock.patch.object(report, "nvidia_driver_version",
                                   return_value="580.95.05")
        nvidia.start()
        self.addCleanup(nvidia.stop)
        # Likewise Mesa: a build sandbox (Guix, #404) has none installed.
        mesa = mock.patch.object(report, "mesa_version",
                                 return_value="25.2.8")
        mesa.start()
        self.addCleanup(mesa.stop)
        self.report = report.collect(
            activity_log=TRAPPED, settings=dict(SETTINGS),
            logs_dir=self.logs, identity=list(KNOWN))
        self.report.set_message(
            "Crash for marguerite.duval@courriel.example",
            "It crashed on La Ferme de Mamie.\n" + TRAPPED)


class UwpLaunchReportTests(unittest.TestCase):
    """After a UWP build's launch (wine-uwp), proton.log is an earlier GDK
    launch's and goes unticked; wine-uwp's own logs go in (#419, #422-#424)."""

    def _collect(self, game_log):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        logs = Path(directory.name)
        (logs / "minecraft.log").write_text(game_log, encoding="utf-8")
        (logs / "proton.log").write_text("Proton: GE-Proton10-32\n",
                                         encoding="utf-8")
        (logs / "wine-uwp-install.log").write_text(
            "STAGE Reading the package\n"
            + "".join(f"PROGRESS {n} 9000\n" for n in range(0, 9000, 3))
            + "INSTALLED 0.14.2.1\n", encoding="utf-8")
        (logs / "wine-uwp-prefix.log").write_text(
            "STAGE Resolving Windows symbols\nTimeoutError: The read "
            "operation timed out\n", encoding="utf-8")
        with mock.patch.object(report, "nvidia_driver_version",
                               return_value=None), \
                mock.patch.object(report, "mesa_version", return_value=None):
            return report.collect(activity_log="", settings={},
                                  logs_dir=logs, identity=[])

    def test_the_engine_log_of_an_earlier_launch_is_left_unticked(self):
        collected = self._collect(
            "[BedrockOnLinux] BedrockOnLinux 3.0.1\n"
            "[BedrockOnLinux] Engine: wine-uwp v2026.11.17, Minecraft for "
            "Windows (UWP) 1.21.51.1\n")
        proton = collected.piece("log:proton.log")
        self.assertFalse(proton.included)
        self.assertIn("earlier launch", proton.title)

    def test_after_a_gdk_launch_the_engine_log_goes_in(self):
        collected = self._collect("[BedrockOnLinux] BedrockOnLinux 3.0.1\n")
        self.assertTrue(collected.piece("log:proton.log").included)

    def test_wine_uwps_logs_go_in_without_the_progress_lines(self):
        collected = self._collect("")
        install = collected.piece("log:wine-uwp-install.log")
        self.assertTrue(install.included)
        self.assertNotIn("PROGRESS", install.text)
        self.assertIn("INSTALLED 0.14.2.1", install.text)
        self.assertIn("timed out",
                      collected.piece("log:wine-uwp-prefix.log").text)

class RunningGameEngineLogTests(unittest.TestCase):
    """A report sent with the game still open (#418).

    Proton writes steam-<appid>.log until the game closes and the launcher
    renames it proton.log, so that one is the engine log to attach then.
    """

    def collect(self, files):
        with tempfile.TemporaryDirectory() as td:
            logs = Path(td)
            for name, (text, mtime) in files.items():
                (logs / name).write_text(text, encoding="utf-8")
                os.utime(logs / name, (mtime, mtime))
            with mock.patch.object(report, "nvidia_driver_version",
                                   return_value="595.71.05"), \
                    mock.patch.object(report, "mesa_version",
                                      return_value="26.3.1"):
                return report.collect(settings={}, logs_dir=logs,
                                      identity=[])

    def test_the_running_games_log_is_attached_as_the_engine_log(self):
        collected = self.collect({
            "minecraft.log": ("Proton: run\n", 2_000_000),
            "steam-default.log": ("info:vkd3d-proton:vkd3d_instance_init: "
                                  "vkd3d-proton - build: 1\n", 2_000_000)})
        piece = collected.piece("log:proton.log")
        self.assertIsNotNone(piece)
        self.assertEqual(piece.title, "Engine log (game still running)")
        self.assertIn("vkd3d-proton - build", piece.text)

    def test_a_closed_games_proton_log_wins_over_an_older_leftover(self):
        collected = self.collect({
            "proton.log": ("the last launch\n", 2_000_000),
            "steam-default.log": ("a launch that never closed\n", 1_000_000)})
        piece = collected.piece("log:proton.log")
        self.assertEqual(piece.title, "Engine log (proton.log)")
        self.assertIn("the last launch", piece.text)


class PreviousGameLogTests(unittest.TestCase):
    """#447: the player switched engines after a launch that failed.

    The report then comes from the launch that worked; the one that failed
    is minecraft.log.prev, and it is attached unasked when its engine is
    another one.
    """

    def collect(self, current, previous):
        with tempfile.TemporaryDirectory() as td:
            logs = Path(td)
            (logs / "minecraft.log").write_text(current, encoding="utf-8")
            (logs / "minecraft.log.prev").write_text(previous,
                                                     encoding="utf-8")
            with mock.patch.object(report, "nvidia_driver_version",
                                   return_value=None), \
                    mock.patch.object(report, "mesa_version",
                                      return_value="26.1.2"):
                return report.collect(settings={}, logs_dir=logs,
                                      identity=[]).piece(
                                          "log:minecraft.log.prev")

    def test_a_launch_on_another_engine_is_attached(self):
        piece = self.collect(
            "[BedrockOnLinux] Engine: wow64-archs-native27, chosen in "
            "Settings\nntsync: up and running.\n",
            "[BedrockOnLinux] Engine: wow64-archs-native31\n"
            "wine: the launch that failed\n")
        self.assertTrue(piece.included)
        self.assertEqual(piece.title,
                         "Previous game log (engine wow64-archs-native31)")
        self.assertIn("the launch that failed", piece.text)

    def test_a_launch_on_the_same_engine_stays_a_choice(self):
        piece = self.collect(
            "[BedrockOnLinux] Engine: wow64-archs-native31\nnow\n",
            "[BedrockOnLinux] Engine: wow64-archs-native31\nbefore\n")
        self.assertFalse(piece.included)
        self.assertEqual(piece.title, "Previous game log")


class CrashRecordTests(unittest.TestCase):
    """crash.txt says which module a crash was in, which no log names."""

    def collect(self, **files):
        with tempfile.TemporaryDirectory() as td:
            logs = Path(td)
            (logs / "minecraft.log").write_text("ntsync: up and running.\n",
                                                encoding="utf-8")
            for name, text in files.items():
                (logs / name.replace("_", ".")).write_text(text,
                                                           encoding="utf-8")
            with mock.patch.object(report, "nvidia_driver_version",
                                   return_value=None), \
                    mock.patch.object(report, "mesa_version",
                                      return_value="26.1.2"):
                return report.collect(settings={}, logs_dir=logs, identity=[])

    def test_the_last_crash_is_attached(self):
        collected = self.collect(crash_txt=(
            "Minecraft stopped on a memory access violation (exception "
            "0xc0000005) in d3d12core.dll at +0x84c2.\n"))
        piece = collected.piece("log:crash.txt")
        self.assertTrue(piece.included)
        self.assertEqual(piece.title, "Where Minecraft crashed (crash.txt)")
        self.assertIn("d3d12core.dll at +0x84c2", piece.text)

    def test_the_crash_before_is_offered(self):
        collected = self.collect(crash_txt_prev="in ntdll.dll at +0x3a2d5\n")
        piece = collected.piece("log:crash.txt.prev")
        self.assertFalse(piece.included)
        self.assertIn("ntdll.dll at +0x3a2d5", piece.text)


class DefaultRendererRowTests(unittest.TestCase):
    """A report says when the launcher starts Legacy on its own (#444)."""

    def _graphics(self, refusal):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch("bol.gpus.list_gpus", return_value=[]), \
                mock.patch("bol.gpus.platform_gpus", return_value=[]), \
                mock.patch("bol.gpus.dxvk_refusal",
                           side_effect=refusal) as asked, \
                mock.patch.object(report, "mesa_version",
                                  return_value="23.2.1"), \
                mock.patch.object(report, "nvidia_driver_version",
                                  return_value=None):
            text = report._collect_graphics({"gpu": "auto"}, Path(td))
        self.assertEqual(asked.call_args.args[0], {"gpu": "auto"})
        return text

    def test_a_gpu_dxvk_cannot_use_is_named(self):
        text = self._graphics(lambda settings: "Mesa 23.2.1 gives ...")
        self.assertIn("DXVK cannot use the GPU: Mesa 23.2.1 gives ...; "
                      "Automatic starts Legacy", text)

    def test_nothing_is_said_otherwise(self):
        for refusal in (lambda settings: None, OSError("sysfs")):
            self.assertNotIn("default renderer", self._graphics(refusal))


class SparseRowTests(unittest.TestCase):
    """A report says where the game leaves Direct3D 12 (#482, #548)."""

    def _graphics(self, answer, settings=None):
        settings = settings or {"gpu": "auto"}
        with tempfile.TemporaryDirectory() as td, \
                mock.patch("bol.gpus.list_gpus", return_value=[]), \
                mock.patch("bol.gpus.platform_gpus", return_value=[]), \
                mock.patch("bol.gpus.intel_without_sparse",
                           side_effect=answer) as asked, \
                mock.patch.object(report, "mesa_version",
                                  return_value="26.2.7"), \
                mock.patch.object(report, "nvidia_driver_version",
                                  return_value=None):
            text = report._collect_graphics({"gpu": "auto"}, Path(td))
        self.assertEqual(asked.call_args.args[0], {"gpu": "auto"})
        return text

    def test_an_intel_chip_without_sparse_is_named(self):
        text = self._graphics(lambda settings: "Intel UHD Graphics 600")
        self.assertIn("none on the Intel UHD Graphics 600 before Gen12; "
                      "Minecraft draws with Direct3D 11", text)

    def test_nothing_is_said_otherwise(self):
        for answer in (lambda settings: None, OSError("sysfs")):
            self.assertNotIn("sparse resources", self._graphics(answer))


class ContentLogTests(unittest.TestCase):
    """The game's content log says what it made of a server's packs (#476):
    the newest one goes in, dated and scrubbed, from either prefix."""

    ROAMING = "drive_c/users/steamuser/AppData/Roaming"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.logs = root / "logs"
        self.logs.mkdir()
        (self.logs / "minecraft.log").write_text("ntsync: up and running.\n",
                                                 encoding="utf-8")
        self.pfx = root / "pfx"
        self.uwp = root / "wine-uwp-prefix"
        self.pfx.mkdir()
        self.uwp.mkdir()

    def write(self, folder, name, text, age=0, prefix=None):
        path = (prefix or self.pfx) / folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        when = 1_765_000_000 - age
        os.utime(path, (when, when))
        return path

    def collect(self):
        with mock.patch("bol.prefix.active_prefix", return_value=self.pfx), \
                mock.patch.object(report, "WINE_UWP_PREFIX", self.uwp), \
                mock.patch.object(report, "nvidia_driver_version",
                                  return_value=None), \
                mock.patch.object(report, "mesa_version",
                                  return_value="26.1.2"):
            return report.collect(settings={}, logs_dir=self.logs,
                                  identity=list(KNOWN))

    def test_the_newest_content_log_is_attached_scrubbed(self):
        logs = self.ROAMING + "/Minecraft Bedrock/logs"
        self.write(logs, "ContentLog__Mon_Dec_08_2026__20_01_10.txt",
                   "[Texture][error]-an older session\n", age=86_400)
        self.write(self.ROAMING + "/Minecraft Bedrock Preview/logs",
                   "ContentLog__Tue_Dec_09_2026__18_00_00.txt",
                   "[Texture][error]-a preview session\n", age=3_600)
        self.write(logs, "ClientCorrelation2535416128702156.dat", "{}")
        self.write(logs, "ContentLog__Thu_Dec_11_2026__15_20_01.txt",
                   "[Pack][error]-textures/blocks/nationsglory_ore.png not "
                   "found in the pack La Ferme de Mamie\n" + TRAPPED)
        piece = self.collect().piece("log:content-log")
        self.assertIsNotNone(piece)
        self.assertTrue(piece.included)
        self.assertEqual(piece.kind, "log")
        self.assertTrue(piece.title.startswith("Minecraft content log ("),
                        piece.title)
        self.assertIn("nationsglory_ore.png not found", piece.text)
        self.assertNotIn("an older session", piece.text)
        self.assertNotIn("a preview session", piece.text)
        outgoing = piece.text.lower()
        leaked = {what: value for what, value in SECRETS.items()
                  if value.lower() in outgoing and what != "private folder"}
        self.assertEqual(leaked, {})

    def test_a_uwp_builds_content_log_is_found_in_its_own_prefix(self):
        self.write("drive_c/users/user/AppData/Local/Packages/"
                   "Microsoft.MinecraftUWP_8wekyb3d8bbwe/LocalState/logs",
                   "ContentLog__Wed_Dec_10_2026__12_00_00.txt",
                   "[Json][error]-a UWP session\n", prefix=self.uwp)
        piece = self.collect().piece("log:content-log")
        self.assertIn("a UWP session", piece.text)

    def test_no_content_log_adds_nothing(self):
        self.write(self.ROAMING + "/Minecraft Bedrock/logs",
                   "ClientCorrelation2535416128702156.dat", "{}")
        self.assertIsNone(self.collect().piece("log:content-log"))

    def test_the_summary_says_whether_the_game_keeps_one(self):
        options = (self.ROAMING + "/Minecraft Bedrock/Users/Shared/games/"
                   "com.mojang/minecraftpe")
        for value, expected in (
                ("0", "content log file : off (Creator settings: Enable "
                      "Content Log File)"),
                ("1", "content log file : on")):
            with self.subTest(content_log_file=value):
                self.write(options, "options.txt",
                           f"gfx_viewdistance:256\ncontent_log_file:{value}\n")
                piece = self.collect().piece("options")
                self.assertEqual(piece.title, "In-game settings")
                self.assertIn(expected, piece.text)


class CollectionTests(CollectionCase):
    def outgoing(self):
        """Every form the report can leave in, joined."""
        payload = json.dumps(self.report.payload(), ensure_ascii=False)
        return "\n".join((payload, self.report.full_text(),
                          report.issue_url(self.report, attached="r.txt")))

    def test_nothing_personal_is_in_anything_that_leaves(self):
        outgoing = self.outgoing()
        outgoing = (outgoing + unquote(outgoing)).lower()
        leaked = {what: value for what, value in SECRETS.items()
                  if value.lower() in outgoing
                  # Typed by the player, in prose the relay cannot name:
                  # removed on the launcher because the launcher knows them.
                  and what not in ("private folder",)}
        self.assertEqual(leaked, {})
        for secret in ("s3cr3tvalue", "MY_API_KEY", "HTTP_PROXY", "secret.dll",
                       "Jeux de Marguerite", "mods.example.net"):
            self.assertNotIn(secret.lower(), outgoing, secret)

    def test_the_pieces_a_diagnosis_needs_are_there(self):
        keys = [piece.key for piece in self.report.pieces]
        for key in ("launcher", "system", "graphics", "components", "game",
                    "settings", "checks", "activity", "log:minecraft.log",
                    "log:proton.log", "log:store-login.log"):
            self.assertIn(key, keys)
        summary = self.report.summary()
        for needle in (f"version {report.VERSION}", "engine pinned",
                       report.WINEGDK_BUILD_REV, "xodus pinned",
                       report.XODUS_REV, "kernel", "distribution", "session",
                       "cpu", "memory", "fast sync", "renderer",
                       "limit_frame_rate", "gpu", "mesa version",
                       "nvidia driver", "install"):
            self.assertIn(needle, summary)

    def test_the_checks_say_which_accounts_are_signed_in(self):
        # #463: whether the game plays as the account that downloads it.
        self.assertIn("accounts", self.report.piece("checks").text)

    def test_only_listed_logs_are_read(self):
        text = self.report.full_text()
        self.assertNotIn("notes", text)
        self.assertFalse(any("xcurl" in piece.key
                             for piece in self.report.pieces))

    def test_only_listed_settings_and_variables_are_reported(self):
        settings = self.report.piece("settings").text
        self.assertIn("renderer", settings)
        self.assertIn("opengl", settings)
        self.assertIn("VKD3D_CONFIG=dxr", settings)
        self.assertIn("WINEDEBUG=+gdkc", settings)
        self.assertIn("2 other variable(s) not reported", settings)
        for hidden in ("game_dir", "injector_dll_path", "injector_dll_url",
                       "MY_API_KEY", "HTTP_PROXY"):
            self.assertNotIn(hidden, settings)

    def test_an_unticked_piece_is_in_nothing(self):
        self.report.piece("log:minecraft.log").included = False
        self.report.piece("settings").included = False
        names = [name for name, _ in self.report.attachments()]
        self.assertNotIn("Game log (minecraft.log)", names)
        self.assertNotIn("Launcher settings", self.report.summary())
        self.assertNotIn("Game log (minecraft.log)", self.report.full_text())
        self.assertNotIn("renderer", report.issue_url(self.report))

    def test_the_message_is_bounded_and_single_lined(self):
        self.report.set_message("a\nb  c" + "x" * 500, "y" * 9000)
        self.assertNotIn("\n", self.report.title)
        self.assertLessEqual(len(self.report.title), report.MAX_TITLE)
        self.assertLessEqual(len(self.report.comment), report.MAX_COMMENT)

    def test_what_was_removed_is_summarised(self):
        self.assertIn("tokens", self.report.removed())
        self.assertIn("lines removed", self.report.removed())

    def test_a_broken_collector_costs_one_piece_not_the_report(self):
        with mock.patch.object(report, "_collect_graphics",
                               side_effect=RuntimeError("no sysfs")):
            broken = report.collect(settings={}, logs_dir=self.logs,
                                    identity=list(KNOWN))
        self.assertIn("unavailable: RuntimeError", broken.piece("graphics").text)
        self.assertIsNotNone(broken.piece("system"))

    def test_the_payload_fits_one_request(self):
        (self.logs / "minecraft.log").write_text(
            "\n".join(f"{i} unique line of a very long log" for i in
                      range(200_000)))
        (self.logs / "proton.log").write_text(
            "\n".join(f"{i} another unique line" for i in range(200_000)))
        big = report.collect(settings={}, logs_dir=self.logs,
                             identity=list(KNOWN))
        big.set_message("big", "c" * 4000)
        self.assertLess(len(json.dumps(big.payload())),
                        report.MAX_PAYLOAD + 20_000)


class AccountsLineTests(unittest.TestCase):
    """#463: the account that owns Minecraft was linked for the download
    alone, and the report gave no hint the game played as another one."""

    def _line(self, xbox, download, differs=None):
        from bol import auth, xodus
        with mock.patch.object(auth, "msa_signed_in", return_value=xbox), \
                mock.patch.object(xodus, "signed_in", return_value=download), \
                mock.patch.object(auth, "download_account_differs",
                                  return_value=differs):
            return report._accounts_line()

    def test_each_state_reads_on_its_own(self):
        self.assertEqual(self._line(True, True, True),
                         "Xbox Live and download on different Microsoft "
                         "accounts")
        self.assertEqual(self._line(True, True, False),
                         "Xbox Live and download on the same Microsoft "
                         "account")
        self.assertEqual(self._line(True, True, None),
                         "Xbox Live and download (accounts not comparable)")
        self.assertEqual(self._line(True, False),
                         "Xbox Live only (download signed out)")
        self.assertEqual(self._line(False, True),
                         "download only (Xbox Live signed out)")
        self.assertEqual(self._line(False, False), "signed out")


class LogReadingTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "x.log"

    def test_a_short_log_is_read_whole(self):
        self.path.write_text("a\nb\nc\n")
        self.assertEqual(report.read_log(self.path, 1000), "a\nb\nc")

    def test_a_long_log_keeps_its_head_and_its_tail(self):
        self.path.write_text("\n".join(f"line {i}" for i in range(20000)))
        text = report.read_log(self.path, 4000)
        self.assertLess(len(text), 4400)
        self.assertTrue(text.startswith("line 0\nline 1\n"))
        self.assertTrue(text.endswith("line 19999"))
        self.assertIn("line(s) omitted", text)

    def test_a_flood_of_one_message_is_folded(self):
        flood = [f"{i}.000:0118:fixme:d3d:stub unimplemented" for i in range(500)]
        self.path.write_text("start\n" + "\n".join(flood) + "\nend\n")
        self.assertEqual(report.read_log(self.path, 4000).split("\n"), [
            "start", "0.000:0118:fixme:d3d:stub unimplemented",
            "    [repeated 499 more time(s)]", "end"])

    def test_a_huge_log_is_not_read_whole(self):
        with self.path.open("wb") as handle:
            handle.write(b"first line\n")
            handle.seek(50_000_000)
            handle.write(b"\nlast line\n")
        text = report.read_log(self.path, 2000)
        self.assertIn("first line", text)
        self.assertTrue(text.endswith("last line"))

    def test_a_missing_log_is_empty(self):
        self.assertEqual(report.read_log(self.path, 100), "")


class ProbeTests(unittest.TestCase):
    def test_the_session_is_named(self):
        self.assertEqual(report.session_summary(
            {"XDG_CURRENT_DESKTOP": "KDE", "XDG_SESSION_TYPE": "wayland",
             "WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}),
            ("KDE", "wayland (XWayland available)"))
        self.assertEqual(report.session_summary(
            {"XDG_CURRENT_DESKTOP": "gamescope", "SteamDeck": "1",
             "DISPLAY": ":0"}),
            ("gamescope", "x11 (inside Gamescope, SteamOS)"))
        self.assertEqual(report.session_summary({}), ("unknown", "none"))

    def test_the_nvidia_version_is_read_without_loading_the_driver(self):
        with tempfile.TemporaryDirectory() as directory:
            proc = Path(directory) / "version"
            proc.write_text("NVRM version: NVIDIA UNIX x86_64 Kernel Module  "
                            "550.163.01  Tue Apr  8 12:41:17 UTC 2026\n")
            self.assertEqual(report.nvidia_driver_version(
                proc, Path(directory) / "none"), "550.163.01")
            self.assertIsNone(report.nvidia_driver_version(
                Path(directory) / "none", Path(directory) / "none"))

    def test_the_mesa_version_comes_from_a_file_name(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "libgallium-25.0.7-2.so").write_text("")
            self.assertEqual(report.mesa_version([directory]), "25.0.7-2")
            with mock.patch.object(report.shutil, "which", return_value=None):
                self.assertIsNone(report.mesa_version([directory + "/none"]))

    def test_a_launcher_with_no_game_yet_still_describes_it(self):
        # A fresh install has no game_dir, so no edition: the section used
        # to read "(unavailable: AttributeError ...)" in every such report.
        from bol import games
        with mock.patch.object(games, "installed_builds", return_value=[]):
            text = report._collect_game({"game_dir": ""})
            self.assertIn("none selected", text)
            self.assertIn("builds on disk", text)
            with tempfile.TemporaryDirectory() as directory, \
                    mock.patch.object(games, "mc_version_str",
                                      return_value="1.26.63.1"):
                text = report._collect_game({"game_dir": directory})
        self.assertIn("did not install", text)
        self.assertIn("1.26.63.1", text)

    def test_the_installed_engine_is_read_from_its_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "engine-manifest.json").write_text(json.dumps(
                {"build_rev": "wow64-archs-native23",
                 "components": {"dxvk": "3.0.1"}}))
            self.assertEqual(report.installed_engine(directory),
                             ("wow64-archs-native23", {"dxvk": "3.0.1"}))
            self.assertEqual(report.installed_engine(directory + "/none"),
                             (None, {}))

    def test_identity_names_the_player_without_reporting_them(self):
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            (data / "winegdk-preauth").mkdir()
            (data / "winegdk-preauth" / "device.json").write_text(json.dumps({
                "xbl_gamertag": "xXDragonSlayer42Xx",
                "xbl_xuid": "2535428504219876", "xbl_uhs": "13371337133713",
                "xbl_token": "eyJ0b2tlbi1ib2R5", "xbl_token_expiry": "2026-01-01",
            }))
            game = (data / "pfx/drive_c/users/steamuser/AppData/Roaming/"
                    "Minecraft Bedrock/Users/123/games/com.mojang")
            (game / "minecraftpe").mkdir(parents=True)
            (game / "minecraftpe" / "options.txt").write_text("gfx_vsync:1\n")
            (game / "minecraftpe" / "external_servers.txt").write_text(
                "1:Le Serveur du Lycée:play.lycee-hugo.example:19132:170000\n")
            (game / "minecraftWorlds" / "abc=").mkdir(parents=True)
            (game / "minecraftWorlds" / "abc=" / "levelname.txt").write_text(
                "La Ferme de Mamie")
            with mock.patch("bol.profiles.list_profiles", return_value=[
                    {"name": "Compte de Papa", "slug": "compte-de-papa"}]):
                known = dict(report.local_identity(
                    data=data, prefix=data / "pfx",
                    environ={"USER": "marguerite"}))
        self.assertEqual(known["xXDragonSlayer42Xx"], "<gamertag>")
        self.assertEqual(known["2535428504219876"], "<xuid>")
        self.assertEqual(known["eyJ0b2tlbi1ib2R5"], "<redacted>")
        self.assertNotIn("2026-01-01", known)
        self.assertEqual(known["La Ferme de Mamie"], "<world>")
        self.assertEqual(known["Le Serveur du Lycée"], "<server>")
        self.assertEqual(known["play.lycee-hugo.example"], "<server>")
        self.assertEqual(known["Compte de Papa"], "<profile>")
        self.assertEqual(known["compte-de-papa"], "<profile>")
        self.assertEqual(known["marguerite"], "<user>")
        self.assertEqual(known[str(data)], "<data>")

    def test_a_short_gamertag_is_known_and_leaves_no_comment(self):
        """A modern gamertag may have three to five letters: it was left out
        with the short values of the token cache, and the player's comment
        "I play as Zed42" went out with it."""
        with tempfile.TemporaryDirectory() as directory:
            data = Path(directory)
            (data / "winegdk-preauth").mkdir()
            (data / "winegdk-preauth" / "device.json").write_text(json.dumps({
                "xbl_gamertag": "Zed421234", "xbl_modern_gamertag": "Zed42",
                "xbl_modern_gamertag_suffix": "1234",
                "xbl_unique_modern_gamertag": "Zed42#1234",
                "xbl_xuid": "2535428504219876"}))
            with mock.patch("bol.profiles.list_profiles", return_value=[]):
                known = dict(report.local_identity(
                    data=data, prefix=data / "pfx", environ={}))
        self.assertEqual(known.get("Zed42"), "<gamertag>")
        self.assertEqual(known.get("Zed42#1234"), "<gamertag>")
        # The suffix alone is four digits found in any log.
        self.assertNotIn("1234", known)
        sending = report.Report(scrub.Scrubber(list(known.items())))
        sending.set_message("Crash", "I play as Zed42 since Monday.")
        self.assertEqual(sending.comment, "I play as <gamertag> since Monday.")


class RelayChoiceTests(unittest.TestCase):
    def test_no_relay_means_the_browser(self):
        with mock.patch.object(report, "RELAY_URL", ""):
            self.assertIsNone(report.relay_url({}))
            self.assertIn("Nothing is sent by the launcher",
                          report.destination({}))

    def test_a_relay_is_only_ever_reached_over_tls(self):
        env = report.RELAY_ENV
        self.assertEqual(report.relay_url({env: "https://r.example/v1/report"}),
                         "https://r.example/v1/report")
        self.assertIsNone(report.relay_url({env: "http://r.example/v1/report"}))
        self.assertIsNone(report.relay_url({env: "ftp://r.example/x"}))
        self.assertEqual(report.relay_url({env: "http://127.0.0.1:8787/v1/report"}),
                         "http://127.0.0.1:8787/v1/report")
        with mock.patch.object(report, "RELAY_URL", "https://r.example/x"):
            self.assertIsNone(report.relay_url({env: "off"}))

    def test_the_destination_names_the_host(self):
        text = report.destination(
            {report.RELAY_ENV: "https://reports.example/v1/report"})
        self.assertIn("reports.example", text)
        self.assertIn("public issue", text)
        self.assertIn("github.com/Wyze3306/BedrockOnLinux", text)


class DisclosureTests(unittest.TestCase):
    def test_the_browser_route_is_on_the_list_of_hosts(self):
        from bol import netpolicy
        try:
            with mock.patch.object(report, "RELAY_URL", ""):
                importlib.reload(netpolicy)
                entries = [e for e in netpolicy.ENDPOINTS
                           if e.group == "report"]
                self.assertEqual([e.hosts for e in entries],
                                 [("github.com",)])
                self.assertIn("Reporting a problem",
                              netpolicy.disclosure_text())
        finally:
            importlib.reload(netpolicy)

    def test_the_project_relay_is_on_the_list_of_hosts(self):
        from bol import netpolicy
        hosts = [host for e in netpolicy.ENDPOINTS
                 if e.group == "report" for host in e.hosts]
        self.assertEqual(hosts, ["github.com", "reports.linesia.net"])

    def test_a_deployed_relay_is_listed_the_day_it_is_named(self):
        from bol import netpolicy
        try:
            with mock.patch.object(report, "RELAY_URL",
                                   "https://reports.example/v1/report"):
                importlib.reload(netpolicy)
                hosts = [host for e in netpolicy.ENDPOINTS
                         if e.group == "report" for host in e.hosts]
                self.assertEqual(hosts, ["github.com", "reports.example"])
                self.assertIn("reports.example", netpolicy.disclosure_text())
        finally:
            importlib.reload(netpolicy)


class BrowserTests(CollectionCase):
    def test_the_form_is_filled_in_and_the_report_saved(self):
        opened = []
        path, url, did_open = report.open_in_browser(
            self.report, directory=Path(self.directory.name) / "out",
            runner=lambda u: opened.append(u) or True)
        self.assertTrue(did_open)
        self.assertEqual(opened, [url])
        parts = urlsplit(url)
        self.assertEqual((parts.scheme, parts.netloc, parts.path),
                         ("https", "github.com",
                          "/Wyze3306/BedrockOnLinux/issues/new"))
        query = parse_qs(parts.query)
        self.assertEqual(query["title"], ["Crash for <email>"])
        self.assertIn("It crashed on <world>.", query["body"][0])
        self.assertIn(path.name, query["body"][0])
        self.assertNotIn(self.directory.name, query["body"][0])
        self.assertLessEqual(len(url), report.MAX_URL)
        saved = path.read_text(encoding="utf-8")
        self.assertEqual(saved, self.report.full_text())
        self.assertIn("Game log (minecraft.log)", saved)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_the_form_has_room_for_the_file_outside_the_code_block(self):
        # #554: dropped right under the sentence, the logs landed inside the
        # summary's code block, and GitHub kept none of them.
        url = report.issue_url(self.report, attached="r.txt")
        body = parse_qs(urlsplit(url).query)["body"][0]
        asked, summary = body.split("```text", 1)
        self.assertIn("`r.txt`", asked)
        self.assertTrue(asked.endswith("\n\n\n\n---\n\n"), asked)
        self.assertIn("== Launcher ==", summary)

    def test_a_long_summary_is_cut_to_what_a_url_holds(self):
        self.report.add("extra", "Extra", "\n".join(
            f"row {i} of padding" for i in range(2000)))
        url = report.issue_url(self.report, attached="r.txt")
        self.assertLessEqual(len(url), report.MAX_URL)
        self.assertIn("see the attached report", parse_qs(
            urlsplit(url).query)["body"][0])


class _Answer:
    """What urlopen returns, with a JSON body."""

    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def read(self, _limit):
        return json.dumps(self.payload).encode()


# The relay harness signs and checks its keys with the openssl command,
# which a minimal build environment (Guix, #457) may not have.
needs_openssl = unittest.skipUnless(reportharness.HAVE_OPENSSL,
                                    "needs the openssl command")


class SendTests(CollectionCase):
    @classmethod
    def setUpClass(cls):
        cls.keys = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.keys.cleanup)

    @needs_openssl
    def test_send_files_one_issue_and_returns_its_link(self):
        with reportharness.running_relay(self.keys.name) as (url, _r, github):
            link = report.send(self.report, url)
            self.assertEqual(
                link, "https://github.com/Wyze3306/BedrockOnLinux/issues/401")
            self.assertEqual(len(github.issues), 1)
            filed = json.dumps(github.issues + github.comments,
                               ensure_ascii=False).lower()
            leaked = {what: value for what, value in SECRETS.items()
                      if value.lower() in filed and what != "private folder"}
            self.assertEqual(leaked, {})
            self.assertIn("game log (minecraft.log)", filed)
            self.assertIn("ntsync: up and running.", filed)

    @needs_openssl
    def test_the_build_in_a_title_reaches_the_issue(self):
        """The summary names 1.26.60.5 as the chosen build: a title naming
        it keeps it in the window and on the filed issue, and an address
        beside it is gone from both."""
        self.report.set_message("Crash on 1.26.60.5 joining 1.36.188.20", "")
        self.assertEqual(self.report.title, "Crash on 1.26.60.5 joining <ip>")
        with reportharness.running_relay(self.keys.name) as (url, _r, github):
            report.send(self.report, url)
            self.assertEqual(github.issues[0]["title"],
                             "Crash on 1.26.60.5 joining <ip>")

    @needs_openssl
    def test_a_filed_report_is_not_a_duplicate(self):
        with reportharness.running_relay(self.keys.name) as (url, _r, _g):
            link = report.send(self.report, url)
        self.assertIsInstance(link, report.Filed)
        self.assertFalse(link.duplicate)
        self.assertEqual(link.number, 401)
        self.assertIs(self.report.payload()["auto"], False)

    @needs_openssl
    def test_an_error_already_reported_is_said_to_be(self):
        """The launcher's automatic error, sent from two machines: the second
        is pointed at the first one's issue."""
        self.report.set_message(
            "Minecraft could not start",
            "The launcher showed this error:\nCannot start Minecraft: "
            "shared Minecraft files are in use by another BedrockOnLinux "
            "profile or are being updated.")
        self.report.automatic = True
        with reportharness.running_relay(self.keys.name) as (url, _r, github):
            first = report.send(self.report, url)
            self.report.piece("system").text += "\nanother machine"
            again = report.send(self.report, url)
            self.assertEqual(len(github.issues), 1)
        self.assertFalse(first.duplicate)
        self.assertTrue(again.duplicate)
        self.assertEqual(again, first)
        self.assertEqual(again.number, 401)

    def test_a_relay_older_than_duplicates_still_files(self):
        """Its answer has no "duplicate": the report was filed."""
        for answer in ({"url": report.ISSUES_URL + "/7", "number": 7},
                       {"url": report.ISSUES_URL + "/7", "duplicate": "yes"}):
            link = report.send(self.report, "http://127.0.0.1:9/x",
                               opener=lambda _r, timeout, a=answer: _Answer(a))
            self.assertEqual((link, link.duplicate, link.number),
                             (report.ISSUES_URL + "/7", False, 7))

    @needs_openssl
    def test_a_refusal_is_a_sentence_for_the_player(self):
        with reportharness.running_relay(
                self.keys.name, BOL_RELAY_PER_SENDER_HOUR="0") as (url, _r, _g):
            with self.assertRaises(report.ReportError) as caught:
                report.send(self.report, url)
            self.assertIn("browser", str(caught.exception))

    def test_a_relay_that_is_down_is_a_sentence_too(self):
        with self.assertRaises(report.ReportError) as caught:
            report.send(self.report, "http://127.0.0.1:9/v1/report", timeout=2)
        self.assertIn("could not be reached", str(caught.exception))

    def test_an_offline_computer_is_told_so_in_plain_words(self):
        """Offline, the window said "The report relay could not be reached
        (<urlopen error [Errno -3] Temporary failure in name
        resolution>)."."""
        import socket  # noqa: PLC0415
        import urllib.error  # noqa: PLC0415

        def offline(_request, timeout):
            raise urllib.error.URLError(socket.gaierror(
                -3, "Temporary failure in name resolution"))

        with self.assertRaises(report.ReportError) as caught:
            report.send(self.report, "https://reports.example/v1/report",
                        opener=offline)
        said = str(caught.exception)
        self.assertEqual(said, "The report relay could not be reached. "
                               "reports.example could not be found, so this "
                               "computer looks offline.")

    def test_a_page_that_is_not_the_relays_is_said_to_be(self):
        """A Wi-Fi sign-in page answering in the relay's place: the window
        said "The report relay could not be reached (Expecting value: line
        1 column 1 (char 0))."; without TLS or with the network's own
        certificate, the raw "[SSL: WRONG_VERSION_NUMBER] …" or "[SSL:
        CERTIFICATE_VERIFY_FAILED] …"."""
        import ssl  # noqa: PLC0415
        import urllib.error  # noqa: PLC0415

        class Page(_Answer):
            def read(self, _limit):
                return b"<html><body>Sign in to Hotel Wi-Fi</body></html>"

        def portal(_request, timeout):
            return Page(None)

        def plain_http(_request, timeout):
            error = ssl.SSLError(1, "[SSL: WRONG_VERSION_NUMBER] wrong "
                                    "version number")
            error.reason = "WRONG_VERSION_NUMBER"
            raise urllib.error.URLError(error)

        def certificate(_request, timeout):
            raise urllib.error.URLError(ssl.SSLCertVerificationError(
                1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify "
                   "failed: self-signed certificate"))

        another = ("The answer did not come from the report relay: this "
                   "network may ask you to sign in first, as hotel and "
                   "school Wi-Fi do, or a proxy is in the way.")
        unproven = ("The report relay could not prove who it is: this "
                    "network may ask you to sign in first, as hotel and "
                    "school Wi-Fi do, a proxy may be in the way, or this "
                    "computer's date or certificates may be wrong.")
        for opener, said in ((portal, another), (plain_http, another),
                             (certificate, unproven)):
            with self.subTest(opener.__name__):
                with self.assertRaises(report.ReportError) as caught:
                    report.send(self.report,
                                "https://reports.example/v1/report",
                                opener=opener)
                self.assertEqual(str(caught.exception), said)

    def test_a_report_without_a_title_is_not_sent(self):
        self.report.set_message("", "x")
        with self.assertRaises(report.ReportError):
            report.send(self.report, "http://127.0.0.1:9/v1/report")

    def test_only_a_link_into_the_projects_issues_is_accepted(self):
        """A relay, or whatever answers in its place, cannot hand the
        launcher an arbitrary link to show and open."""
        class Answer:
            def __init__(self, payload):
                self.payload = payload

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def read(self, _limit):
                return json.dumps(self.payload).encode()

        for bad in ({"url": "https://evil.example/issues/1"},
                    {"url": "https://github.com/Wyze3306/BedrockOnLinux/"
                            "issues/1/../../../evil"},
                    {"url": "javascript:alert(1)"}, {}, [1]):
            with self.assertRaises(report.ReportError):
                report.send(self.report, "http://127.0.0.1:9/x",
                            opener=lambda _request, timeout, bad=bad: Answer(bad))



class StaleGameLogTests(unittest.TestCase):
    """#412: a reading of a minecraft.log an older launcher wrote."""

    def _reading(self, log_text, hits=("Store sign-in refused",)):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "minecraft.log"
            if log_text is not None:
                log.write_text(log_text)
            with mock.patch("bol.gamesetup.diagnose", return_value=list(hits)):
                return report._collect_diagnosis(log)

    def test_a_log_from_before_the_version_line_is_flagged(self):
        said = self._reading("thread 'main' panicked\n")
        self.assertIn("older than 3.0.0", said)
        self.assertIn("Store sign-in refused", said)

    def test_a_log_from_another_version_is_flagged(self):
        said = self._reading("[BedrockOnLinux] BedrockOnLinux 2.3.1\n")
        self.assertIn("BedrockOnLinux 2.3.1", said)

    def test_this_versions_log_is_read_as_it_is(self):
        said = self._reading(
            f"[BedrockOnLinux] BedrockOnLinux {report.VERSION}\n")
        self.assertEqual(said, "- Store sign-in refused")

    def test_no_cause_needs_no_note(self):
        self.assertEqual(self._reading("old\n", hits=()), "no known cause")


if __name__ == "__main__":
    unittest.main()
