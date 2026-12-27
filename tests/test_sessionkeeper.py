"""The game session of another Flatpak sandbox (bol.sessionkeeper).

#580: PLAY refused because "another BedrockOnLinux setup, repair, or game
session is already in progress", in a Flatpak, with nothing on screen and a
'Force stop Minecraft' that found nothing: the lock was held in the sandbox
of a launcher that had gone.
"""
# SPDX-License-Identifier: MIT

import fcntl
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bol import instances, launcherwindow, playguard, prefix, sessionkeeper
from bol.log import BolError
from tests.test_play_already_running import (
    _IN_SANDBOX,
    _Clock,
    _sandboxes_work,
)
from tests.test_stale_session_lock import _Profile

UNKNOWN = ("unknown", [], [])
WRAPPER = mock.Mock(pid=42)
SOURCE = str(Path(__file__).resolve().parent.parent)


def _tmpdir(test, prefix="bolk-"):
    path = Path(tempfile.mkdtemp(prefix=prefix))
    test.addCleanup(shutil.rmtree, path, True)
    return path


class StartTests(unittest.TestCase):
    def test_only_a_flatpak_needs_one(self):
        self.assertIsNone(sessionkeeper.start(
            WRAPPER, "/p", flatpak=False,
            popen=lambda *_a, **_k: self.fail("started")))

    def test_it_runs_apart_from_the_launcher_and_its_locks(self):
        started = []

        def popen(argv, **options):
            started.append((argv, options))
            return mock.Mock()

        with mock.patch.dict(os.environ, {"WINEPREFIX": "/p"}):
            sessionkeeper.start(WRAPPER, "/p", flatpak=True, popen=popen)
        (argv, options), = started
        self.assertEqual(argv[0], sys.executable)
        self.assertEqual(argv[-2:], ["42", "/p"])
        # The launcher's own module path, wherever it runs from.
        self.assertEqual([entry for entry in json.loads(argv[-3]) if entry],
                         [entry or os.getcwd() for entry in sys.path])
        self.assertTrue(options["start_new_session"])
        # It holds no lock, and is none of the prefix's processes: it would
        # keep the session it watches from ending, or be ended with it.
        self.assertNotIn("pass_fds", options)
        self.assertNotIn("WINEPREFIX", options["env"])

    def test_a_keeper_that_cannot_start_never_stops_the_game(self):
        with mock.patch.object(sessionkeeper, "warn") as warned:
            self.assertIsNone(sessionkeeper.start(
                WRAPPER, "/p", flatpak=True, popen=mock.Mock(side_effect=OSError(
                    "no memory"))))
        self.assertIn("no memory", warned.call_args[0][0])


class KeepTests(unittest.TestCase):
    """The loop beside the game."""

    def test_leftovers_are_closed_until_the_wrapper_goes(self):
        reaper = mock.Mock()
        reaper.tick.side_effect = [None, OSError("gone"), None]
        left = [True, True, True, False]
        clock = _Clock()
        sessionkeeper.keep(lambda: left.pop(0), reaper, sleep=clock.sleep)
        self.assertEqual(reaper.tick.call_count, 3)
        self.assertEqual(len(clock.slept), 3)

    def test_a_bad_request_does_not_end_it(self):
        conn = mock.MagicMock()
        listener = mock.Mock()
        listener.server.accept.side_effect = [
            (conn, None), TimeoutError(), (conn, None)]
        left = [True, True, True, False]
        answered = []

        def answer(asked):
            answered.append(asked)
            if len(answered) == 1:
                raise ValueError("not JSON")

        sessionkeeper.keep(lambda: left.pop(0), mock.Mock(), listener,
                           answer=answer)
        self.assertEqual(answered, [conn, conn])

    def test_a_wrapper_nobody_has_waited_for_yet_is_gone(self):
        proc = _tmpdir(self)
        (proc / "7").mkdir()
        with mock.patch.object(instances, "_same_process",
                               return_value=True):
            for state, runs in (("S", True), ("Z", False)):
                (proc / "7" / "stat").write_text(f"7 (a (b) c) {state} 1 7")
                self.assertEqual(
                    sessionkeeper._wrapper_runs(7, 1, proc), runs)


class DoTests(unittest.TestCase):
    """What the keeper does in the sandbox of the game."""

    def test_play_brings_the_games_window_forward(self):
        with mock.patch.object(playguard, "play_problem",
                               side_effect=playguard.AlreadyRunning("up")):
            self.assertEqual(sessionkeeper._do("play", "start Minecraft"),
                             {"forward": "up"})

    def test_a_session_nothing_is_left_of_is_ended(self):
        ended = []
        with mock.patch.object(prefix, "_lock_busy", return_value=True), \
                mock.patch.object(prefix, "profile_lock_holder",
                                  return_value=("leftover", [7], ["/p"])), \
                mock.patch.object(prefix, "end_leftover_session",
                                  side_effect=lambda pfx, _stop:
                                  ended.append(pfx)):
            for verb in ("play", "settle"):
                self.assertEqual(sessionkeeper._do(verb, "repair Wine"),
                                 {"problem": None})
        self.assertEqual(ended, [["/p"], ["/p"]])

    def test_the_window_that_asks_is_not_taken_for_the_one_in_the_way(self):
        # The launcher that asks has this profile's window by now: showing
        # it would say that another window is installing Minecraft.
        with mock.patch.object(prefix, "_lock_busy", return_value=True), \
                mock.patch.object(prefix, "profile_lock_holder",
                                  return_value=("launcher", [7], [])), \
                mock.patch.object(prefix, "_game_running_in_prefixes",
                                  return_value=False), \
                mock.patch.object(launcherwindow, "ask_to_show",
                                  return_value="shown"):
            for verb in ("play", "settle"):
                problem = sessionkeeper._do(verb, "repair Wine")["problem"]
                self.assertIn("Cannot repair Wine", problem)
                self.assertNotIn("brought to the front", problem)

    def test_stop_is_force_stop(self):
        with mock.patch.object(prefix, "kill_wine") as stopped:
            self.assertEqual(sessionkeeper._do("stop", ""),
                             {"stopped": True})
        stopped.assert_called_once_with()

    def test_a_keeper_asks_no_keeper(self):
        with mock.patch.object(sessionkeeper, "_KEEPING", True):
            self.assertIsNone(sessionkeeper.ask("stop", data=SOURCE))


class SettleTests(unittest.TestCase):
    """What the launcher in the other sandbox makes of the answer."""

    def _settle(self, reply, busy=lambda: False, clock=None):
        clock = clock or _Clock()
        return sessionkeeper.settle(
            "start Minecraft", busy, asked=lambda _verb, _op: reply,
            sleep=clock.sleep, clock=clock)

    def test_nobody_there(self):
        self.assertIsNone(self._settle(None))

    def test_the_answer_is_passed_on(self):
        self.assertEqual(self._settle({"forward": "up"}), ("forward", "up"))
        self.assertEqual(self._settle({"problem": "still running"}),
                         ("refused", "still running"))

    def test_an_ended_session_is_waited_out(self):
        held = [True, True, False]
        self.assertEqual(
            self._settle({"problem": None}, busy=lambda: held.pop(0)),
            ("free", None))
        self.assertEqual(held, [])

    def test_a_lock_still_held_is_nobodys_answer(self):
        clock = _Clock()
        self.assertIsNone(self._settle({}, busy=lambda: True, clock=clock))
        self.assertGreaterEqual(clock.now, sessionkeeper.RELEASE_WAIT_S)


class HeldInAnotherSandboxTests(unittest.TestCase):
    """PLAY, setup and 'Force stop' with a lock nobody visible holds."""

    def setUp(self):
        self.profile = _Profile(self)
        fd = self.profile.open_lock()
        fcntl.flock(fd, fcntl.LOCK_EX)
        self.fd = fd
        for name, value in (("_other_window_shown", False),
                            ("_game_running_in_prefixes", False),
                            ("profile_lock_holder", UNKNOWN)):
            patch = mock.patch.object(prefix, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    def _keeper(self, reply):
        """What a keeper answers; returns the verbs it was asked."""
        asked = []

        def ask(verb, _operation=""):
            asked.append(verb)
            if reply is not None and not reply.get("problem") \
                    and "forward" not in reply:
                os.close(self.fd)
            return reply

        patch = mock.patch.object(sessionkeeper, "ask", ask)
        patch.start()
        self.addCleanup(patch.stop)
        return asked

    def test_play_shows_a_game_that_still_runs(self):
        asked = self._keeper({"forward": "brought to the front"})
        with self.assertRaises(playguard.AlreadyRunning):
            playguard.play_problem()
        self.assertEqual(asked, ["play"])

    def test_play_goes_on_once_the_old_session_was_ended(self):
        asked = self._keeper({"problem": None})
        self.assertIsNone(playguard.play_problem())
        self.assertEqual(asked, ["play"])

    def test_play_says_what_is_in_the_way(self):
        self._keeper({"problem": "Minecraft is still running"})
        self.assertEqual(playguard.play_problem(),
                         "Minecraft is still running")

    def test_setup_and_repair_have_it_settled_too(self):
        asked = self._keeper({"problem": None})
        with prefix.prefix_operation_lock("repair the Wine prefix"):
            pass
        self.assertEqual(asked, ["settle"])

    def test_force_stop_reaches_it(self):
        asked = self._keeper({"stopped": True})
        with mock.patch.object(prefix, "stop_prefix_procs",
                               return_value=(0, 0)), \
                mock.patch.object(prefix, "ok") as said:
            prefix.kill_wine()
        self.assertEqual(asked, ["stop"])
        self.assertIn("another Flatpak sandbox", said.call_args[0][0])

    def test_a_flatpak_with_no_keeper_names_the_way_out(self):
        self._keeper(None)
        with mock.patch.object(prefix, "is_flatpak", return_value=True), \
                self.assertRaises(BolError) as raised:
            with prefix.prefix_operation_lock("start Minecraft"):
                pass
        said = str(raised.exception)
        self.assertIn("flatpak kill io.github.wyze3306.BedrockOnLinux", said)
        self.assertNotIn("Force stop", said)

    def test_force_stop_with_no_keeper_does_not_say_nothing_runs(self):
        self._keeper(None)
        with mock.patch.object(prefix, "stop_prefix_procs",
                               return_value=(0, 0)), \
                mock.patch.object(prefix, "is_flatpak",
                                  return_value=True), \
                mock.patch.object(prefix, "warn") as warned, \
                mock.patch.object(prefix, "info") as said:
            prefix.kill_wine()
        self.assertIn("flatpak kill", warned.call_args[0][0])
        said.assert_not_called()

    def test_outside_a_flatpak_nothing_changes(self):
        self._keeper(None)
        with mock.patch.object(prefix, "is_flatpak", return_value=False):
            self.assertEqual(playguard.play_problem(),
                             prefix.busy_message("start Minecraft"))


class SandboxPidTests(unittest.TestCase):
    """A PID of another sandbox is another program's here."""

    def test_a_flatpak_message_names_no_pid(self):
        with mock.patch.object(prefix, "is_flatpak", return_value=True), \
                mock.patch.object(prefix, "_launcher_description",
                                  return_value="bedrock-on-linux, started "
                                               "at 13:46"):
            self.assertEqual(prefix._launcher_label([5]),
                             "bedrock-on-linux, started at 13:46")
            self.assertNotIn("kill 5", prefix._end_it_advice([5]))
            self.assertIn("flatpak kill", prefix._end_it_advice([5]))


class RecordOfAnotherSandboxTests(unittest.TestCase):
    """A launcher read the record of a game in another sandbox, saw none of
    its processes and deleted it: nothing then knew the game's window."""

    def setUp(self):
        self.root = _tmpdir(self)
        for name, value in (("_boot_id", "boot"),
                            ("_pid_namespace", "pid:[1]"),
                            ("_process_start", None)):
            patch = mock.patch.object(instances, name, return_value=value)
            setattr(self, name, patch.start())
            self.addCleanup(patch.stop)
        self.record = instances.register(
            profile="Default", slug="default", home=self.root,
            prefix=self.root, game_pid=12, launcher_pid=11, root=self.root)
        self.path = self.root / f"{self.record.id}.json"

    def test_it_is_left_to_its_own_sandbox(self):
        self._pid_namespace.return_value = "pid:[2]"
        self.assertEqual(instances.list_instances(self.root), [])
        self.assertTrue(self.path.exists())

    def test_its_own_sandbox_still_drops_it(self):
        self.assertEqual(instances.list_instances(self.root), [])
        self.assertFalse(self.path.exists())

    def test_a_reboot_drops_it_everywhere(self):
        self._pid_namespace.return_value = "pid:[2]"
        self._boot_id.return_value = "next boot"
        self.assertEqual(instances.list_instances(self.root), [])
        self.assertFalse(self.path.exists())


@unittest.skipUnless(hasattr(socket, "AF_UNIX"), "needs AF_UNIX")
class SocketTests(unittest.TestCase):
    """Keeper and launcher over the real socket."""

    def _round(self, data, reply):
        import threading
        listener = sessionkeeper._Socket(data / sessionkeeper.SOCKET_NAME)
        self.addCleanup(listener.close)
        done = threading.Event()
        asked = []

        def do(verb, operation):
            asked.append((verb, operation))
            done.set()
            return reply

        keeper = threading.Thread(target=sessionkeeper.keep, args=(
            lambda: not done.is_set(), mock.Mock(), listener,
            lambda conn: sessionkeeper._answer(conn, do)))
        keeper.start()
        answer = sessionkeeper.ask("settle", "repair Wine", data=data)
        keeper.join(10)
        self.assertEqual(asked, [("settle", "repair Wine")])
        return answer

    def test_the_answer_comes_back(self):
        self.assertEqual(self._round(_tmpdir(self), {"problem": "é"}),
                         {"problem": "é"})

    def test_a_profile_folder_longer_than_a_socket_path(self):
        # ~/.var/app/<id>/data/bedrock-on-linux/profiles/<name> is.
        data = _tmpdir(self) / ("d" * 100)
        data.mkdir()
        self.assertEqual(self._round(data, {"problem": None}),
                         {"problem": None})

    def test_a_socket_nobody_listens_on_is_no_keeper(self):
        data = _tmpdir(self)
        dead = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        with launcherwindow.socket_address(
                data / sessionkeeper.SOCKET_NAME) as address:
            dead.bind(address)
        dead.close()
        self.assertIsNone(sessionkeeper.ask("play", data=data))
        # The next game's keeper takes its place.
        self.assertEqual(self._round(data, {"problem": None}),
                         {"problem": None})

    def test_a_keeper_leaves_the_next_ones_socket(self):
        data = _tmpdir(self)
        old = sessionkeeper._Socket(data / sessionkeeper.SOCKET_NAME)
        new = sessionkeeper._Socket(data / sessionkeeper.SOCKET_NAME)
        self.addCleanup(new.close)
        old.close()
        self.assertTrue((data / sessionkeeper.SOCKET_NAME).exists())


# A sandbox's first process, as bubblewrap's is: it stays until the last one
# in it has gone, whatever becomes of the launcher.
_INIT = """
import os, subprocess, sys
launcher = subprocess.Popen([sys.executable, "-I", "-c", *sys.argv[1:]])
while True:
    try:
        os.wait()
    except ChildProcessError:
        break
"""

# A launcher that starts a game, then is gone. The game has closed; its
# wrapper waits on the updater WebView2 left, holding the profile.
_LAUNCHER = """
import fcntl, os, subprocess, sys, time
sys.path.insert(0, sys.argv[1])
from bol import prefix, sessionkeeper
pfx = prefix.active_prefix()
lock = os.open(prefix.DATA / ".launch.lock", os.O_CREAT | os.O_RDWR, 0o600)
fcntl.flock(lock, fcntl.LOCK_EX)
def run(name, pfx, **options):
    return subprocess.Popen(
        [name, "-c", "import time\\nwhile True: time.sleep(1)"],
        executable=sys.executable, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        env={**os.environ, "WINEPREFIX": str(pfx)}, **options)
wrapper = run("umu-run", pfx, pass_fds=(lock,))
run("MicrosoftEdgeUpdate.exe", f"{pfx}/pfx/")
sessionkeeper.start(wrapper, pfx, flatpak=True)
while not (prefix.DATA / sessionkeeper.SOCKET_NAME).exists():
    time.sleep(0.05)
print("ready", flush=True)
os._exit(0)
"""

_NEXT_LAUNCHER = """
import sys
sys.path.insert(0, sys.argv[1])
from bol import playguard, prefix
print("holder", prefix.profile_lock_holder()[0])
print("problem", playguard.play_problem())
print("busy", prefix.profile_busy())
"""


class TwoSandboxesTests(unittest.TestCase):
    """#580 whole, in two PID namespaces, as two `flatpak run` are."""

    def test_the_next_launcher_ends_the_session_it_cannot_see(self):
        if not _sandboxes_work():
            self.skipTest("unprivileged PID namespaces are not available")
        data = _tmpdir(self)
        (data / "compatdata" / "pfx").mkdir(parents=True)
        env = {**os.environ, "BOL_HOME": str(data)}
        env.pop("BOL_WINEPREFIX", None)
        first = subprocess.Popen(
            _IN_SANDBOX + ["--kill-child", sys.executable, "-I", "-c", _INIT,
                           _LAUNCHER, SOURCE],
            stdout=subprocess.PIPE, text=True, env=env)
        self.addCleanup(first.stdout.close)
        self.addCleanup(first.wait, 30)
        self.addCleanup(first.kill)
        self.assertEqual(first.stdout.readline().strip(), "ready")
        second = subprocess.run(
            _IN_SANDBOX + [sys.executable, "-I", "-c", _NEXT_LAUNCHER,
                           SOURCE],
            capture_output=True, text=True, timeout=60, env=env)
        self.assertIn("holder unknown", second.stdout, second.stderr)
        self.assertIn("problem None", second.stdout)
        self.assertIn("busy False", second.stdout)
        # Its keeper went with it, so nothing of that sandbox stays.
        self.assertEqual(first.wait(30), 0)
        self.assertFalse((data / sessionkeeper.SOCKET_NAME).exists())


@unittest.skipUnless(sys.platform.startswith("linux"), "needs /proc")
class KeeperProcessTests(unittest.TestCase):
    """The same without namespaces, which not every CI host allows: the
    keeper is a process of its own, and the lock's holder is not looked up."""

    def test_the_keeper_ends_a_session_its_launcher_left(self):
        data = _tmpdir(self)
        (data / "compatdata" / "pfx").mkdir(parents=True)
        env = {**os.environ, "BOL_HOME": str(data)}
        env.pop("BOL_WINEPREFIX", None)
        subprocess.run([sys.executable, "-I", "-c", _LAUNCHER, SOURCE],
                       stdout=subprocess.DEVNULL, env=env, timeout=60,
                       check=True)
        with mock.patch.object(prefix, "DATA", data):
            self.addCleanup(self._stop, data)
            self.assertTrue(prefix.profile_busy())
            self.assertIsNone(playguard.play_problem(
                holder=lambda _path: UNKNOWN))
            self.assertFalse(prefix.profile_busy())
        deadline = time.monotonic() + 15
        while (data / sessionkeeper.SOCKET_NAME).exists():
            if time.monotonic() > deadline:
                self.fail("the keeper outlived its session")
            time.sleep(0.05)

    @staticmethod
    def _stop(data):
        prefix.stop_prefix_procs(data / "compatdata" / "pfx")


if __name__ == "__main__":
    unittest.main()
