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
        with mock.patch.object(virtual_desktop, "_watch") as watched:
            watcher = virtual_desktop.start({"confine_cursor": True},
                                            environ={}, display=":0")
            watcher.join(5)
        watched.assert_called_once_with(":0")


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
                mock.patch.object(virtual_desktop, "_follow") as followed:
            virtual_desktop._watch(":0")
        monitor.assert_called_once_with(":0")
        followed.assert_called_once_with(proc, ":0", monitor.return_value)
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
                mock.patch.object(virtual_desktop.subprocess,
                                  "Popen") as spawned:
            virtual_desktop._watch(":0")
        asked.assert_called_once_with("explorer.exe", 1, self.PRIMARY, ":0")
        spawned.assert_not_called()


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


if __name__ == "__main__":
    unittest.main()
