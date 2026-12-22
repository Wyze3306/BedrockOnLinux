"""Closing the launcher when the game starts, without abandoning the session.

The window is the only thing the setting takes away. The process behind it
still has to see the launch out: it armed a GPU safety marker before starting
the game, and a marker nobody watches return blocks the next launch until a
reboot. These tests pin the decision and the wiring that keeps that true.

The Qt rewrite moved this from one long Tk closure (do_play.work) into a
QThread subclass (LaunchWorker) whose UI-facing steps go through Qt signals
instead of a scheduling call like Tk's root.after -- Qt queues cross-thread
signal delivery onto the GUI thread itself, so LaunchWorker.run() must never
touch window widgets directly, only emit.
"""
# SPDX-License-Identifier: MIT

import ast
import inspect
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QCoreApplication

from bol import gui
from bol.gui import window_action_for_launch
from tests.guiharness import headless_window, qt_app


class WindowActionTests(unittest.TestCase):
    def test_an_ordinary_desktop_keeps_both_windows(self):
        self.assertEqual(window_action_for_launch({}, False), "stay")

    def test_the_setting_is_off_until_it_is_turned_on(self):
        # Settings written before the switch existed carry no key at all.
        self.assertEqual(window_action_for_launch({"light_theme": True}, False),
                         "stay")
        self.assertEqual(window_action_for_launch(None, False), "stay")

    def test_a_single_window_session_steps_aside_on_its_own(self):
        self.assertEqual(window_action_for_launch({}, True), "step-aside")

    def test_the_setting_closes_the_window(self):
        self.assertEqual(
            window_action_for_launch({"close_on_launch": True}, False), "close")

    def test_closing_wins_over_stepping_aside(self):
        # Both take the window off the screen; only one was asked for, and
        # coming back afterwards would contradict it.
        self.assertEqual(
            window_action_for_launch({"close_on_launch": True}, True), "close")

    def test_the_setting_being_off_still_steps_aside_in_game_mode(self):
        self.assertEqual(
            window_action_for_launch({"close_on_launch": False}, True),
            "step-aside")


def _find_scope(tree, name):
    """The class or function node named `name`, searched anywhere in the
    tree (not just at module level)."""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name == name:
            return node
    return None


def _nested(tree, dotted_name):
    """Resolve a dotted path like 'LaunchWorker.run' to its FunctionDef,
    searching each component within the previous one's body."""
    scope = tree
    for part in dotted_name.split("."):
        found = None
        for node in ast.walk(scope):
            if node is scope:
                continue
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name == part:
                found = node
                break
        if found is None:
            return None
        scope = found
    return scope


class ClosedWindowWiringTests(unittest.TestCase):
    """gui.py's window/thread wiring is read rather than run, since it needs
    a live QThread + event loop to exercise directly."""

    def setUp(self):
        source = Path(inspect.getsourcefile(gui)).read_text(encoding="utf-8")
        self.tree = ast.parse(source)

    def _calls_in(self, dotted_name):
        node = _nested(self.tree, dotted_name)
        self.assertIsNotNone(node, f"{dotted_name} not found in bol.gui")
        return {
            call.func.id for call in ast.walk(node)
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
        }

    def _attribute_calls_in(self, dotted_name):
        node = _nested(self.tree, dotted_name)
        self.assertIsNotNone(node, f"{dotted_name} not found in bol.gui")
        return {
            call.func.attr for call in ast.walk(node)
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
        }

    def test_the_launch_thread_decides_with_the_shared_helper(self):
        self.assertIn(
            "window_action_for_launch",
            self._calls_in("LaunchWorker._make_room"))

    def test_the_launch_thread_signals_close_or_step_aside_not_both(self):
        signals = self._attribute_calls_in("LaunchWorker._make_room")
        self.assertIn("emit", signals)
        # The action is read once and only one outcome path taken; both
        # signal-emitting calls exist in source (one per branch), which is
        # the closest static proxy for "either, never both" without running
        # a full QThread + event loop here.
        node = _nested(self.tree, "LaunchWorker._make_room")
        emitted = {
            call.func.value.attr
            for call in ast.walk(node)
            if isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "emit"
            and isinstance(call.func.value, ast.Attribute)
        }
        self.assertIn("close_window", emitted)
        self.assertIn("step_aside", emitted)

    def test_the_game_start_hook_can_close_or_step_aside(self):
        connections = self._attribute_calls_in("_start_play")
        self.assertIn("connect", connections)
        text = ast.unparse(_nested(self.tree, "_start_play"))
        self.assertIn("close_window.connect(self._close_for_game)", text)
        self.assertIn("step_aside.connect(self._step_aside_for_game)", text)

    def test_closing_destroys_the_window_and_stops_the_auth_poller(self):
        shut = self._attribute_calls_in("MainWindow._close_for_game")
        self.assertIn("stop", shut)   # self.na.stop()
        self.assertIn("close", shut)  # self.close() -- Qt's window teardown

    def test_stepping_aside_hides_rather_than_closes(self):
        step = self._attribute_calls_in("MainWindow._step_aside_for_game")
        self.assertIn("hide", step)
        self.assertNotIn("close", step)

    def test_coming_back_restores_the_window(self):
        come_back = self._attribute_calls_in("MainWindow._come_back_from_game")
        self.assertIn("showNormal", come_back)

    def test_the_launch_thread_only_ever_emits_never_touches_widgets(self):
        # The safety property Tk's root.after existed to enforce: nothing
        # running on the worker thread may call into the window directly.
        # Under Qt the equivalent is that LaunchWorker.run() (and everything
        # it calls in-thread: do_setup, launch) only ever reaches the UI
        # through self.<signal>.emit(...), never a direct window method.
        # Java Edition's worker is held to the same.
        attr_calls = [
            call for name in ("LaunchWorker", "JavaWorker")
            for call in ast.walk(_nested(self.tree, name))
            if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Attribute)
            and isinstance(call.func.value.value, ast.Name)
            and call.func.value.value.id == "self"
        ]
        for call in attr_calls:
            self.assertEqual(call.func.attr, "emit",
                              f"self.{call.func.value.attr}.{call.func.attr}(...) "
                              "reaches off-thread by something other than emit()")

    def test_a_failure_with_no_window_left_is_still_reported(self):
        self.assertIn("desktop_notify", self._calls_in("MainWindow._play_failed"))


class ClosingWithWorkRunningTests(unittest.TestCase):
    """A window may not take a running thread with it.

    `_workers` holds the only reference to each background job, so it dies
    with the window -- and Qt destroys a QThread that is still running by
    aborting the process. Closing the launcher during the Settings > Versions
    disk scan did that, and so did the test suite, which opened a Settings tab
    in one test and was still scanning several tests later.
    """

    def setUp(self):
        self.app = qt_app()
        self.addCleanup(gui._ORPHAN_WORKERS.clear)

    def test_a_worker_still_running_outlives_the_window_that_closed(self):
        release = threading.Event()
        self.addCleanup(release.set)
        with headless_window() as window:
            worker = gui.Worker(lambda: release.wait(10))
            self.assertTrue(window._start_worker("slow", worker))
            while not worker.isRunning():  # started, not merely constructed
                pass
            window._force_close = True
            window.close()
            self.assertIn(worker, gui._ORPHAN_WORKERS)
            self.assertTrue(worker.isRunning())
        release.set()
        self.assertTrue(worker.wait(10000))

    def test_a_worker_that_finishes_stops_being_held(self):
        # Parking is not a leak: the list is emptied by finished(), or the
        # launcher would accumulate every worker it ever closed over.
        with headless_window() as window:
            worker = gui.Worker(lambda: None)
            window._start_worker("quick", worker)
            self.assertTrue(worker.wait(10000))
            window._force_close = True
            window.close()
        self.app.processEvents()
        self.assertNotIn(worker, gui._ORPHAN_WORKERS)

    def test_the_settings_scan_never_reaches_the_real_games_folder(self):
        # What made the suite abort: opening Settings > Versions walked the
        # developer's own install tree on a thread nothing waited for. The
        # harness has to keep that off the disk, and the tab has to be the
        # thing that asks for it.
        with headless_window() as window:
            window.open_installations()
            # The scan is deferred past the tab switch on a zero timer.
            QCoreApplication.processEvents()
            worker = window._workers.get("builds")
            self.assertIsNotNone(worker, "the Installations page started no scan")
            self.assertTrue(worker.wait(10000))
            gui.installed_builds.assert_called()


class _Exited(Exception):
    """os._exit, in a test that must go on."""


class LeavingTests(unittest.TestCase):
    """The GUI leaves with os._exit while a worker it cannot wait for still
    runs, and os._exit runs no atexit hook. Closing the window as a play
    session ended left that session's Xbox presence up, and never sent its
    last achievements: both are taken down in the background
    (bol.presence, bol.gameevents) and waited for only at exit."""

    def setUp(self):
        from bol import gameevents, presence
        self.presence, self.gameevents = presence, gameevents
        self.addCleanup(gui._ORPHAN_WORKERS.clear)
        self.release = threading.Event()
        self.addCleanup(presence._finish_at_exit)
        self.addCleanup(gameevents._finish_at_exit)
        self.addCleanup(self.release.set)

    def _credentials(self):
        return self.presence.Credentials("a-token", "1234",
                                         "2535416128702156",
                                         expiry=int(time.time()) + 3600)

    def test_the_end_of_a_play_session_is_waited_for_before_leaving(self):
        presence, gameevents = self.presence, self.gameevents
        written, posted, seen = [], [], {}
        stuck = self._credentials()

        def write_state(credentials, state, timeout=None):
            if credentials is stuck:
                if state == "inactive":
                    self.release.wait(30)   # an Xbox Live that never answers
                return 200
            if state == "inactive":
                time.sleep(0.3)
            written.append(state)
            return 200

        def post(_url, _body, _headers):
            time.sleep(0.3)
            posted.append("AwardAchievement")
            return 200, json.dumps({"acc": 1})

        record = {"time": "2026-11-12T13:55:01.123Z",
                  "xuid": "2535458430309376",
                  "scid": "4fc10100-5f7a-4470-899b-280835760c07",
                  "session": "0D851161-F818-40C8-9007-F7CEFCBFB193",
                  "event": "AwardAchievement",
                  "dimensions": {"AchievementID": 40, "Cheevos": 1,
                                 "Mode": 0},
                  "measurements": {"AchievementCount": 4}}
        tickets = {"uhs": "111", "token": "t", "expiry_epoch": None}
        events = Path(tempfile.mkdtemp()) / "game-events.jsonl"
        events.write_text("")

        def play_session_ends():
            # While the window runs: the game closes, and the launch takes
            # the session down in the background, as bol.launch does.
            xbl = presence.Session(self._credentials()).start()
            hung = presence.Session(stuck).start()
            forwarder = gameevents.Forwarder(events, 0x35760C07,
                                             mint=lambda _rp: tickets,
                                             post=post).start()
            self.assertTrue(xbl.announced.wait(10))
            self.assertTrue(hung.announced.wait(10))
            with open(events, "a") as handle:
                handle.write(json.dumps(record) + "\n")
            xbl.stop(background=True)
            hung.stop(timeout=1.0, background=True)
            gameevents.stop_session(forwarder, background=True)
            seen["ended"] = time.monotonic()
            return 0

        def exit_now(_code):
            seen["left"] = time.monotonic()
            seen["written"], seen["posted"] = list(written), list(posted)
            raise _Exited

        worker = mock.Mock()                # a QThread stuck on a socket
        worker.isRunning.return_value = True
        gui._ORPHAN_WORKERS.append(worker)
        app = mock.Mock()
        app.exec.side_effect = play_session_ends
        with mock.patch.object(presence, "write_state", write_state), \
                mock.patch.object(presence, "HEARTBEAT_SECONDS", 60), \
                mock.patch("bol.deps.ensure_gui_deps"), \
                mock.patch("bol.gui_shortcuts.start_pending"), \
                mock.patch.object(gui, "_resolve_gui_display"), \
                mock.patch.object(gui, "_set_process_name"), \
                mock.patch.object(gui, "_stall_watch_start"), \
                mock.patch.object(gui.launcherwindow, "claim"), \
                mock.patch.object(gui.supervision, "install",
                                  return_value=False), \
                mock.patch.object(gui, "QApplication") as qapplication, \
                mock.patch.object(gui, "MainWindow"), \
                mock.patch.object(gui, "WindowCallBridge"), \
                mock.patch.object(gui.os, "_exit", side_effect=exit_now):
            qapplication.instance.return_value = app
            with self.assertRaises(_Exited):
                gui.gui()

        self.assertEqual(seen["written"], ["active", "inactive"])
        self.assertEqual(seen["posted"], ["AwardAchievement"])
        # The session Xbox Live never answers is given its own second, no
        # more: a closed window is not held open by it.
        self.assertLess(seen["left"] - seen["ended"], 3.0)

    def test_the_update_waiting_beside_the_pyz_is_put_in_place_last(self):
        """os._exit runs none of the atexit hooks, and bol.__main__ puts the
        update a window installed in place at exit: the window that was
        not restarted for it left it waiting for the next start."""
        order = []

        def exit_now(_code):
            order.append("exit")
            raise _Exited

        worker = mock.Mock()                # a QThread stuck on a socket
        worker.isRunning.return_value = True
        gui._ORPHAN_WORKERS.append(worker)
        app = mock.Mock()
        app.exec.return_value = 0
        with mock.patch("bol.deps.ensure_gui_deps"), \
                mock.patch("bol.gui_shortcuts.start_pending"), \
                mock.patch.object(gui, "_resolve_gui_display"), \
                mock.patch.object(gui, "_set_process_name"), \
                mock.patch.object(gui, "_stall_watch_start"), \
                mock.patch.object(gui.launcherwindow, "claim"), \
                mock.patch.object(gui.supervision, "install",
                                  return_value=False), \
                mock.patch.object(gui, "QApplication") as qapplication, \
                mock.patch.object(gui, "MainWindow"), \
                mock.patch.object(gui, "WindowCallBridge"), \
                mock.patch.object(gui, "_finish_play_sessions",
                                  side_effect=lambda: order.append("posts")), \
                mock.patch.object(gui, "install_waiting", create=True,
                                  side_effect=lambda: order.append("update")), \
                mock.patch.object(gui.os, "_exit", side_effect=exit_now):
            qapplication.instance.return_value = app
            with self.assertRaises(_Exited):
                gui.gui()
        self.assertEqual(order, ["posts", "update", "exit"])


if __name__ == "__main__":
    unittest.main()
