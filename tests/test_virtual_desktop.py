"""Minecraft inside Wine's virtual desktop (#189, #202).

The desktop "Keep the mouse inside the window" runs the game in is as large
as the screen. Minimized from the title bar Wine draws for it, the game
shrank inside the desktop and the desktop stayed on screen; these tests hold
the launcher to minimizing the desktop then, and to giving the game back
when the desktop is back. Switched to fullscreen, the game's picture stayed
below the title bar Wine no longer drew; they also hold the launcher to
moving the picture to the client area the bridge reports. Fullscreen on
the monitor at the screen's top-left corner rather than on the primary one,
the desktop put the game on the wrong monitor at the wrong size (#503); they
hold the launcher to asking the window manager for the primary monitor.
"""
# SPDX-License-Identifier: MIT

import io
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from bol import prefix, virtual_desktop


class _Output:
    """A bridge's output: these lines, then nothing until the test ends."""

    def __init__(self, lines, done):
        self._lines = list(lines)
        self._done = done

    def __iter__(self):
        yield from self._lines
        self._done.wait(10)


class _Bridge:
    def __init__(self, lines, done):
        self.stdout = _Output(lines, done)
        self.stdin = io.StringIO()

    def poll(self):
        return None


class RequestedTests(unittest.TestCase):
    def test_the_setting_or_the_variable_asks_for_it(self):
        self.assertTrue(virtual_desktop.requested({"confine_cursor": True}, {}))
        self.assertTrue(virtual_desktop.requested(
            {}, {"BOL_CONFINE_CURSOR": "1"}))
        self.assertFalse(virtual_desktop.requested({}, {}))
        self.assertFalse(virtual_desktop.requested(
            {"confine_cursor": False}, {"BOL_CONFINE_CURSOR": "0"}))

    def test_a_session_without_one_starts_no_bridge(self):
        with mock.patch.object(virtual_desktop, "_watch") as watched:
            self.assertIsNone(virtual_desktop.start({}, environ={},
                                                    display=":0"))
            self.assertIsNone(virtual_desktop.start(
                {"confine_cursor": True}, environ={}, display=None))
        watched.assert_not_called()

    def test_a_session_with_one_is_bridged(self):
        edition = {"id": "preview", "name": "Minecraft Preview for Windows"}
        with mock.patch.object(virtual_desktop, "_watch") as watched:
            watcher = virtual_desktop.start({"confine_cursor": True},
                                            environ={}, display=":0",
                                            edition=edition)
            watcher.join(5)
        watched.assert_called_once_with(":0", edition)


class FollowTests(unittest.TestCase):
    def _follow(self, lines, shown, polls=8, iconified=1):
        done = threading.Event()
        self.addCleanup(done.set)
        bridge = _Bridge(lines, done)
        running = iter([True] * polls + [False])
        with mock.patch.object(virtual_desktop, "_mc_running",
                               side_effect=lambda: next(running)), \
                mock.patch.object(virtual_desktop, "_POLL", 0.01), \
                mock.patch.object(virtual_desktop, "LOGS", Path(self.tmp)), \
                mock.patch.object(virtual_desktop.x11, "iconify_windows",
                                  return_value=iconified) as iconify, \
                mock.patch.object(virtual_desktop.x11,
                                  "find_presentable_window",
                                  side_effect=shown) as looked:
            virtual_desktop._follow(bridge, ":0")
        return bridge.stdin.getvalue(), iconify, looked

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.tmp = holder.name

    def test_a_minimized_game_takes_the_desktop_with_it_and_comes_back(self):
        # Minimized; the window manager hides the desktop; the player brings
        # the desktop back from the taskbar.
        sent, iconify, _ = self._follow(
            ["iconic\n"], shown=[False, False, True] + [True] * 10)
        iconify.assert_called_once_with("explorer.exe", ":0")
        self.assertEqual(sent, "restore\n")

    def test_the_game_is_not_restored_before_the_desktop_ever_left(self):
        # A window manager slow to act still shows the desktop at first.
        sent, _, _ = self._follow(["iconic\n"], shown=[True, True, False,
                                                        True] + [True] * 10,
                                  polls=10)
        self.assertEqual(sent, "restore\n")
        with mock.patch.object(virtual_desktop, "_ICONIFY_GRACE", 0):
            sent, _, _ = self._follow(["iconic\n"],
                                      shown=lambda *a: True)
        self.assertEqual(sent, "")

    def test_a_game_restored_inside_the_desktop_needs_nothing(self):
        sent, _, looked = self._follow(["iconic\n", "normal\n"],
                                       shown=lambda *a: True)
        self.assertEqual(sent, "")
        looked.assert_not_called()

    def test_no_desktop_window_means_nothing_to_wait_for(self):
        sent, _, looked = self._follow(["iconic\n"], shown=lambda *a: True,
                                       iconified=0)
        self.assertEqual(sent, "")
        looked.assert_not_called()


class ClientAreaTests(unittest.TestCase):
    """The bridge reports where the game's client area starts in its X
    window; the launcher puts the picture there (#202)."""

    GAME = 0x1200001

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.tmp = holder.name

    def _follow(self, lines, placed, polls=8):
        done = threading.Event()
        self.addCleanup(done.set)
        bridge = _Bridge(lines, done)
        running = iter([True] * polls + [False])
        with mock.patch.object(virtual_desktop, "_mc_running",
                               side_effect=lambda: next(running)), \
                mock.patch.object(virtual_desktop, "_POLL", 0.01), \
                mock.patch.object(virtual_desktop, "LOGS", Path(self.tmp)), \
                mock.patch.object(virtual_desktop.x11,
                                  "place_child_windows",
                                  side_effect=placed) as place:
            virtual_desktop._follow(bridge, ":0")
        log = Path(self.tmp) / "virtual-desktop.log"
        return place, log.read_text() if log.exists() else ""

    def test_a_client_line_is_read(self):
        read = virtual_desktop._client_area
        self.assertEqual(read("client 0x1200001 3 3"), (self.GAME, 3, 3))
        self.assertEqual(read("client 0x1200001 4 30"), (self.GAME, 4, 30))
        for line in ("", "iconic", "client", "client 0x1200001 3",
                     "client nope 3 3", "client 0x1200001 3 3 3",
                     "client 0 3 3", "client 0x1200001 -1 3",
                     "client 0x1200001 3 99999"):
            self.assertIsNone(read(line), line)

    def test_fullscreen_moves_the_picture_to_the_client_area(self):
        place, log = self._follow(["client 0x1200001 3 3\n"],
                                  placed=[1])
        place.assert_called_once_with(self.GAME, 3, 3, ":0")
        self.assertIn("client area at 3,3", log)

    def test_a_picture_already_in_place_is_not_logged(self):
        place, log = self._follow(["client 0x1200001 4 30\n"],
                                  placed=[0])
        place.assert_called_once_with(self.GAME, 4, 30, ":0")
        self.assertEqual(log, "")

    def test_the_picture_is_placed_once_the_game_has_made_it(self):
        # The window is reported before the swap chain exists.
        place, _ = self._follow(["client 0x1200001 3 3\n"],
                                placed=[None, None, 1], polls=10)
        self.assertEqual(place.call_count, 3)

    def test_a_picture_that_never_comes_is_given_up(self):
        with mock.patch.object(virtual_desktop, "_PLACE_GRACE", 0):
            place, log = self._follow(["client 0x1200001 3 3\n"],
                                      placed=lambda *a: None)
        place.assert_called_once()
        self.assertIn("no X window", log)

    def test_back_to_windowed_puts_it_below_the_title_bar_again(self):
        place, _ = self._follow(["client 0x1200001 3 3\n",
                                 "client 0x1200001 4 30\n"],
                                placed=[1, 1])
        self.assertEqual(place.call_args_list,
                         [mock.call(self.GAME, 3, 3, ":0"),
                          mock.call(self.GAME, 4, 30, ":0")])

    def test_minimizing_still_works_alongside(self):
        done = threading.Event()
        self.addCleanup(done.set)
        bridge = _Bridge(["client 0x1200001 4 30\n", "iconic\n"], done)
        running = iter([True] * 8 + [False])
        with mock.patch.object(virtual_desktop, "_mc_running",
                               side_effect=lambda: next(running)), \
                mock.patch.object(virtual_desktop, "_POLL", 0.01), \
                mock.patch.object(virtual_desktop, "LOGS", Path(self.tmp)), \
                mock.patch.object(virtual_desktop.x11, "place_child_windows",
                                  return_value=0), \
                mock.patch.object(virtual_desktop.x11, "iconify_windows",
                                  return_value=1) as iconify, \
                mock.patch.object(virtual_desktop.x11,
                                  "find_presentable_window",
                                  side_effect=[False, True] + [True] * 10):
            virtual_desktop._follow(bridge, ":0")
        iconify.assert_called_once_with("explorer.exe", ":0")
        self.assertEqual(bridge.stdin.getvalue(), "restore\n")


class WatchTests(unittest.TestCase):
    def test_a_game_that_never_starts_runs_no_bridge(self):
        with mock.patch.object(virtual_desktop, "_mc_running",
                               return_value=False), \
                mock.patch.object(virtual_desktop, "_PROCESS_CEILING", 0), \
                mock.patch.object(virtual_desktop.subprocess,
                                  "Popen") as spawned:
            virtual_desktop._watch(":0")
        spawned.assert_not_called()

    def test_the_bridge_is_ended_by_closing_its_input(self):
        proc = mock.Mock()
        with mock.patch.object(virtual_desktop, "_mc_running",
                               return_value=True), \
                mock.patch.object(virtual_desktop.winehelper, "command",
                                  return_value=(["wine", "bridge.exe"], {})), \
                mock.patch.object(virtual_desktop.subprocess, "Popen",
                                  return_value=proc), \
                mock.patch.object(virtual_desktop, "_Monitor") as monitor, \
                mock.patch.object(virtual_desktop, "_Identity") as identity, \
                mock.patch.object(virtual_desktop, "_follow") as followed:
            virtual_desktop._watch(":0")
        monitor.assert_called_once_with(":0")
        identity.assert_called_once_with(":0", None)
        followed.assert_called_once_with(
            proc, ":0", monitor.return_value, identity.return_value)
        proc.stdin.close.assert_called_once_with()
        proc.wait.assert_called_once_with(5)

    def test_the_helper_is_shipped_with_the_package(self):
        helper = Path(virtual_desktop.__file__).with_name(virtual_desktop.EXE)
        self.assertEqual(helper.read_bytes()[:2], b"MZ")


class PrimaryMonitorTests(unittest.TestCase):
    """The desktop is fullscreen on the primary monitor (#503)."""

    PRIMARY = (1920, 0, 2560, 1440)

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.tmp = holder.name

    def _follow(self, away, primary=(1, PRIMARY), polls=8):
        done = threading.Event()
        self.addCleanup(done.set)
        bridge = _Bridge([], done)
        running = iter([True] * polls + [False])
        with mock.patch.object(virtual_desktop, "_mc_running",
                               side_effect=lambda: next(running)), \
                mock.patch.object(virtual_desktop, "_POLL", 0.01), \
                mock.patch.object(virtual_desktop, "LOGS", Path(self.tmp)), \
                mock.patch.object(virtual_desktop.x11, "primary_monitor",
                                  return_value=primary) as looked_up, \
                mock.patch.object(virtual_desktop.x11,
                                  "fullscreen_away_from",
                                  side_effect=away) as checked, \
                mock.patch.object(virtual_desktop.x11,
                                  "fullscreen_on_monitor",
                                  return_value=1) as asked:
            virtual_desktop._follow(bridge, ":0",
                                    virtual_desktop._Monitor(":0"))
        looked_up.assert_called_once_with(":0")
        log = Path(self.tmp) / "virtual-desktop.log"
        return asked, checked, log.read_text() if log.exists() else ""

    def test_a_desktop_on_another_monitor_is_asked_onto_the_primary(self):
        asked, checked, log = self._follow([None, 1, 0])
        asked.assert_called_once_with("explorer.exe", 1, self.PRIMARY, ":0")
        self.assertEqual(checked.call_count, 3)
        self.assertIn("asked the window manager for the primary one "
                      "(2560x1440 at 1920,0, monitor 1)", log)
        self.assertIn("on the primary monitor now", log)

    def test_a_window_manager_that_ignores_it_gets_the_desktop_moved(self):
        with mock.patch.object(virtual_desktop, "_MONITOR_GRACE", 0):
            asked, checked, log = self._follow(lambda *a: 1)
        self.assertEqual(asked.call_args_list, [
            mock.call("explorer.exe", 1, self.PRIMARY, ":0"),
            mock.call("explorer.exe", 1, self.PRIMARY, ":0", move=True),
        ])
        # Then it gives up rather than fight the window manager.
        self.assertEqual(checked.call_count, 3)
        self.assertIn("moved it to the primary monitor", log)
        self.assertIn("kept the virtual desktop on another monitor", log)

    def test_a_desktop_already_on_the_primary_monitor_is_left_alone(self):
        asked, checked, log = self._follow([0])
        asked.assert_not_called()
        checked.assert_called_once()
        self.assertEqual(log, "")

    def test_a_desktop_that_is_not_fullscreen_is_left_alone(self):
        with mock.patch.object(virtual_desktop, "_DESKTOP_GRACE", 0):
            asked, checked, log = self._follow(lambda *a: None)
        asked.assert_not_called()
        checked.assert_called_once()
        self.assertEqual(log, "")

    def test_no_monitor_to_go_to_looks_for_no_desktop(self):
        asked, checked, _ = self._follow(lambda *a: 1, primary=None)
        checked.assert_not_called()
        asked.assert_not_called()

    def test_it_is_done_without_the_bridge_too(self):
        running = iter([True] * 6 + [False])
        with mock.patch.object(virtual_desktop, "_mc_running",
                               side_effect=lambda: next(running)), \
                mock.patch.object(virtual_desktop, "_POLL", 0.01), \
                mock.patch.object(virtual_desktop, "LOGS", Path(self.tmp)), \
                mock.patch.object(virtual_desktop, "DATA", Path(self.tmp)), \
                mock.patch.object(virtual_desktop, "XDG_DATA_HOME",
                                  Path(self.tmp)), \
                mock.patch.object(virtual_desktop.winehelper, "command",
                                  return_value=None), \
                mock.patch.object(virtual_desktop.x11, "primary_monitor",
                                  return_value=(1, self.PRIMARY)), \
                mock.patch.object(virtual_desktop.x11,
                                  "fullscreen_away_from",
                                  side_effect=[1, 0]), \
                mock.patch.object(virtual_desktop.x11,
                                  "fullscreen_on_monitor",
                                  return_value=1) as asked, \
                mock.patch.object(virtual_desktop.x11,
                                  "set_window_identity",
                                  return_value=(42,)) as identified, \
                mock.patch.object(virtual_desktop.subprocess,
                                  "Popen") as spawned:
            virtual_desktop._watch(":0")
        asked.assert_called_once_with("explorer.exe", 1, self.PRIMARY, ":0")
        identified.assert_called_once()
        spawned.assert_not_called()


class IdentityTests(unittest.TestCase):
    """The virtual desktop window receives the launched edition's name and
    logo so GNOME Dock shows the game rather than explorer.exe."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.tmp = holder.name

    def test_edition_titles_cover_all_known_editions(self):
        self.assertEqual(virtual_desktop._edition_title(None), "Minecraft")
        self.assertEqual(
            virtual_desktop._edition_title({"id": "release"}), "Minecraft")
        self.assertEqual(
            virtual_desktop._edition_title({"id": "preview"}),
            "Minecraft Preview")
        self.assertEqual(
            virtual_desktop._edition_title({"id": "education"}),
            "Minecraft Education")
        self.assertEqual(
            virtual_desktop._edition_title({"id": "dungeons"}),
            "Minecraft Dungeons")
        self.assertEqual(
            virtual_desktop._edition_title({"id": "dungeons2"}),
            "Minecraft Dungeons II")
        self.assertEqual(
            virtual_desktop._edition_title({"id": "legends"}),
            "Minecraft Legends")
        self.assertEqual(
            virtual_desktop._edition_title({"id": "custom", "name": "Foo"}),
            "Foo")

    def test_edition_icons_produce_valid_ewmh_cardinals(self):
        from bol import x11  # noqa: PLC0415
        for eid in ("release", "preview", "dungeons", "dungeons2",
                    "legends", "education", "uwp"):
            with self.subTest(edition=eid):
                icon = virtual_desktop._edition_icon(
                    {"id": eid}, sizes=(16, 32))
                self.assertIsNotNone(icon)
                self.assertTrue(x11._valid_icon_cardinals(icon))
                # 2 + 16*16 + 2 + 32*32 = 1284
                self.assertEqual(len(icon), 1284)

    def test_education_prefers_cached_store_logo_when_present(self):
        from PySide6.QtGui import QColor, QImage  # noqa: PLC0415
        cache = Path(self.tmp)
        img = QImage(32, 32, QImage.Format_ARGB32)
        img.fill(QColor(0x12, 0x34, 0x56, 0xFF))
        img.save(str(cache / "9NBLGGH4R2R6.img"), "PNG")
        with mock.patch.object(virtual_desktop.storeart, "ART_CACHE", cache):
            icon = virtual_desktop._edition_icon(
                {"id": "education", "product": "9NBLGGH4R2R6"}, sizes=(32,))
        self.assertIsNotNone(icon)
        self.assertEqual(icon[:2], (32, 32))
        # Outer margin is transparent (~10% each side), center is the logo.
        self.assertEqual(icon[2], 0)
        self.assertEqual(icon[2 + 16 * 32 + 16], 0xFF123456)

    def test_pixel_icon_keeps_transparent_dock_margin(self):
        icon = virtual_desktop._edition_icon({"id": "release"}, sizes=(128,))
        self.assertIsNotNone(icon)
        self.assertEqual(icon[:2], (128, 128))
        # 104x104 centered inside 128x128 -> 12px transparent margin per side.
        self.assertEqual(icon[2], 0)
        self.assertEqual(icon[2 + 11 * 128 + 64], 0)
        self.assertNotEqual(icon[2 + 12 * 128 + 64], 0)

    def test_identity_retries_until_desktop_appears_then_stops(self):
        done = threading.Event()
        self.addCleanup(done.set)
        bridge = _Bridge([], done)
        running = iter([True] * 6 + [False])
        edition = {"id": "preview", "name": "Minecraft Preview for Windows"}
        root = Path(self.tmp)
        with mock.patch.object(virtual_desktop, "_mc_running",
                               side_effect=lambda: next(running)), \
                mock.patch.object(virtual_desktop, "_POLL", 0.01), \
                mock.patch.object(virtual_desktop, "LOGS", root), \
                mock.patch.object(virtual_desktop, "DATA", root / "data"), \
                mock.patch.object(virtual_desktop, "XDG_DATA_HOME",
                                  root / "xdg"), \
                mock.patch.object(virtual_desktop.x11, "set_window_identity",
                                  side_effect=[(), (77,)]) as stamped:
            identity = virtual_desktop._Identity(":0", edition)
            virtual_desktop._follow(bridge, ":0", identity=identity)
        self.assertEqual(stamped.call_count, 2)
        args, kwargs = stamped.call_args
        self.assertEqual(args, ("explorer.exe",))
        self.assertEqual(kwargs["title"], "Minecraft Preview")
        self.assertNotIn("res_class", kwargs)
        self.assertEqual(kwargs["app_id"], "bedrock-on-linux-desktop-preview")
        self.assertEqual(kwargs["display"], ":0")
        self.assertTrue(kwargs["icon"])
        icons = list((root / "data" / "icons").glob(
            "bedrock-on-linux-desktop-preview-*.png"))
        self.assertEqual(len(icons), 1)
        icon_file = icons[0]
        desktop_file = (root / "xdg" / "applications"
                        / "bedrock-on-linux-desktop-preview.desktop")
        self.assertEqual(icon_file.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        desktop_text = desktop_file.read_text(encoding="utf-8")
        self.assertIn("Name=Minecraft Preview", desktop_text)
        self.assertIn(f"Icon={icon_file}", desktop_text)
        # The window keeps Wine's WM_CLASS, which "Minecraft Preview" would
        # not match anyway; a generic class would only catch other programs.
        self.assertNotIn("StartupWMClass", desktop_text)
        self.assertIn("NoDisplay=true", desktop_text)
        log = (root / "virtual-desktop.log").read_text()
        self.assertIn("virtual desktop identity set: 'Minecraft Preview'", log)

    def _entry(self, edition, environ=None, flatpak_info=None):
        root = Path(self.tmp)
        app_id = virtual_desktop._ensure_desktop_entry(
            edition, virtual_desktop._edition_title(edition),
            virtual_desktop._edition_icon(edition, sizes=(16,)),
            data_dir=root / "data", apps_dir=root / "apps",
            exec_line="/usr/bin/bedrock-on-linux",
            environ={} if environ is None else environ,
            flatpak_info=flatpak_info or root / "no-flatpak-info")
        return root, app_id

    def test_the_entry_opens_the_launcher(self):
        # Pinned to the dock from the running game, the entry is what the
        # dock starts; "Exec=true" left a pinned icon that did nothing.
        root, app_id = self._entry({"id": "release"})
        text = (root / "apps" / f"{app_id}.desktop").read_text(
            encoding="utf-8")
        self.assertIn("\nExec=/usr/bin/bedrock-on-linux\n", text)

    def test_one_editions_icon_is_not_taken_for_anothers(self):
        # The Dungeons entry's ID is the start of Dungeons II's.
        root, second = self._entry({"id": "dungeons2"})
        _root, first = self._entry({"id": "dungeons"})
        icons = root / "data" / "icons"
        self.assertEqual(len(list(icons.glob(f"{second}-*.png"))), 1)
        self.assertEqual(len(list(icons.glob(f"{first}-*.png"))), 1)

    def test_nothing_is_written_from_flatpak(self):
        root = Path(self.tmp)
        info = root / ".flatpak-info"
        info.write_text("[Application]\n", encoding="utf-8")
        for environ, flatpak_info in (
                ({"FLATPAK_ID": "io.github.wyze3306.BedrockOnLinux"}, None),
                ({}, info)):
            with self.subTest(environ=environ):
                self.assertIsNone(
                    self._entry({"id": "release"}, environ, flatpak_info)[1])
        self.assertFalse((root / "data").exists())
        self.assertFalse((root / "apps").exists())

    def test_png_encoder_round_trips_rgba_pixels(self):
        from PySide6.QtGui import QImage  # noqa: PLC0415
        png = virtual_desktop._encode_png_rgba(
            2, 1, (0xFF123456, 0x80ABCDEF))
        img = QImage()
        self.assertTrue(img.loadFromData(png, "PNG"))
        img = img.convertToFormat(QImage.Format_ARGB32)
        self.assertEqual((img.width(), img.height()), (2, 1))
        self.assertEqual(img.pixel(0, 0), 0xFF123456)
        self.assertEqual(img.pixel(1, 0), 0x80ABCDEF)

    def test_identity_gives_up_after_grace_period(self):
        root = Path(self.tmp)
        with mock.patch.object(virtual_desktop, "_DESKTOP_GRACE", 0), \
                mock.patch.object(virtual_desktop, "DATA", root / "data"), \
                mock.patch.object(virtual_desktop, "XDG_DATA_HOME",
                                  root / "xdg"), \
                mock.patch.object(virtual_desktop.x11, "set_window_identity",
                                  return_value=()) as stamped:
            identity = virtual_desktop._Identity(":0", {"id": "release"})
            self.assertFalse(identity.step())
        stamped.assert_called_once()

    def test_normal_window_identity_tagger_stamps_game_and_replacements(self):
        from bol import launch  # noqa: PLC0415
        root = Path(self.tmp)
        edition = {"id": "release", "name": "Minecraft for Windows"}
        calls = []

        def fake_stamp(wm_class, **kwargs):
            calls.append((wm_class, dict(kwargs), set(kwargs["skip"])))
            return (101,) if len(calls) == 1 else (202,)

        with mock.patch.object(virtual_desktop, "DATA", root / "data"), \
                mock.patch.object(virtual_desktop, "XDG_DATA_HOME",
                                  root / "xdg"):
            self.assertIsNone(launch._desktop_identity_tagger(
                {}, "/game/Minecraft.Windows.exe", edition, stamp=fake_stamp))
            self.assertIsNone(launch._desktop_identity_tagger(
                {"DISPLAY": ":0", "PROTON_ENABLE_WAYLAND": "1"},
                "/game/Minecraft.Windows.exe", edition, stamp=fake_stamp))
            tagger = launch._desktop_identity_tagger(
                {"DISPLAY": ":0"}, "/game/Minecraft.Windows.exe", edition,
                stamp=fake_stamp)
            self.assertIsNotNone(tagger)
            self.assertFalse(tagger())
            self.assertFalse(tagger())
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0][0], "minecraft.windows.exe")
        self.assertNotIn("res_class", calls[0][1])
        self.assertEqual(calls[0][1]["app_id"],
                         "bedrock-on-linux-desktop-release")
        self.assertNotIn("title", calls[0][1])
        self.assertEqual(calls[0][2], set())
        self.assertEqual(calls[1][2], {101})


class GameProcessDetectionTests(unittest.TestCase):
    """_mc_running must ignore launch wrappers so desktop-bridge.exe never
    starts wineserver on the host ahead of Proton."""

    def _run_with_cmdlines(self, cmdlines):
        with tempfile.TemporaryDirectory() as td:
            proc = Path(td)
            pids = []
            for pid, raw in enumerate(cmdlines, start=100):
                pdir = proc / str(pid)
                pdir.mkdir()
                (pdir / "cmdline").write_bytes(raw)
                pids.append(pid)
            with mock.patch.object(prefix, "prefix_processes",
                                   return_value=pids), \
                    mock.patch.object(prefix, "_game_process_names",
                                      return_value={b"Minecraft.Windows.exe"}), \
                    mock.patch.object(prefix, "WINE_UWP_PREFIX",
                                      Path(td) / "no-uwp"):
                return prefix._mc_running(proc=proc)

    def test_wrappers_naming_the_game_do_not_trigger_mc_running(self):
        wrappers = [
            b"/usr/bin/python3\x00/home/u/.local/share/bedrock-on-linux/umu/"
            b"umu-run\x00/home/u/content/Minecraft.Windows.exe\x00",
            b"/usr/bin/bwrap\x00--args\x0026\x00/home/u/proton\x00run\x00"
            b"/home/u/content/Minecraft.Windows.exe\x00",
            b"/home/u/xodus-cli\x00run\x00/home/u/Minecraft.Windows.exe\x00",
            b"C:\\windows\\system32\\start.exe\x00/wait\x00/unix\x00"
            b"/home/u/content/Minecraft.Windows.exe\x00",
            b"C:\\windows\\system32\\start.exe /wait /unix "
            b"/home/u/content/Minecraft.Windows.exe\x00",
        ]
        self.assertFalse(self._run_with_cmdlines(wrappers))

    def test_real_game_process_triggers_mc_running(self):
        for cmdline in (
            b"X:\\.local\\share\\bedrock-on-linux\\content\\"
            b"Minecraft.Windows.exe   \0",
            b"X:\\content\\Minecraft.Windows.exe "
            b"minecraft://creator/?Editor=true\0",
            b'"C:\\Program Files\\Minecraft\\Minecraft.Windows.exe" -arg\0',
            b"Z:\\home\\u\\minecraft.windows.exe\0",
        ):
            self.assertTrue(self._run_with_cmdlines([cmdline]), cmdline)

    def test_a_game_that_is_not_recognised_is_described(self):
        """What injector.log says when no Minecraft was found (#540)."""
        with tempfile.TemporaryDirectory() as td:
            proc = Path(td)
            for pid, image, pfx in (
                    (100, b"/usr/bin/python3\0umu-run", b"/data/pfx"),
                    (101, b"C:\\windows\\system32\\services.exe",
                     b"/data/pfx/pfx/"),
                    (102, b"Z:\\g\\Minecraft.Windows.exe", b"/elsewhere/pfx/"),
                    (103, b"Z:\\g\\Minecraft.Windows.exe", None),
                    (104, b"/usr/bin/bash", b"/elsewhere/pfx/")):
                (proc / str(pid)).mkdir()
                (proc / str(pid) / "cmdline").write_bytes(image + b"\0")
                if pfx is not None:
                    (proc / str(pid) / "environ").write_bytes(
                        b"WINEPREFIX=" + pfx + b"\0")
            with mock.patch.object(prefix, "prefix_processes",
                                   return_value=[100, 101]), \
                    mock.patch.object(prefix, "_game_process_names",
                                      return_value={b"Minecraft.Windows.exe"}):
                said = prefix.programs_seen(proc)
            with mock.patch.object(prefix, "prefix_processes",
                                   return_value=[]):
                nothing = prefix.programs_seen(proc / "none")
        self.assertEqual(
            said, "programs in its Wine prefix: python3, services.exe; "
            "minecraft.windows.exe runs outside it, in "
            f"{Path('/elsewhere/pfx')}; minecraft.windows.exe runs outside "
            "it, in a prefix that cannot be read")
        self.assertEqual(nothing, "programs in its Wine prefix: none")


if __name__ == "__main__":
    unittest.main()
