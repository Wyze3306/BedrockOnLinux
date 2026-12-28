"""PLAY with the launcher or the game already there for this profile.

#440: a second launcher window of the same profile -- in a Flatpak, a
second sandbox that cannot see the first one's processes -- refused PLAY
while the first one installed. #453: a launcher whose window had closed
when the game started still held the profile, and PLAY was refused with
its PID while the game, on a machine out of memory, had no window.
"""
# SPDX-License-Identifier: MIT

import fcntl
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bol import instances, launcherwindow, playguard, prefix, x11
from tests.test_stale_session_lock import _Profile

GAME = r"Z:\games\release\1.26.70.3\Minecraft.Windows.exe"


def _record(home, pfx, root, started_ago=600.0, backend="x11",
            display=":0", hidden=False, game_pid=None):
    return instances.register(
        profile="Default", slug="default", home=home, prefix=pfx,
        game_pid=game_pid or os.getpid(), backend=backend, display=display,
        wm_class="minecraft.windows.exe", hidden=hidden, root=root,
        clock=lambda: time.time() - started_ago)


def _tmpdir(test, prefix):
    path = Path(tempfile.mkdtemp(prefix=prefix))
    test.addCleanup(shutil.rmtree, path, True)
    return path


class _Clock:
    """A clock that only moves when the code under test sleeps."""

    def __init__(self):
        self.now = 0.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


class LauncherWindowTests(unittest.TestCase):
    """One launcher window per profile (bol.launcherwindow)."""

    def setUp(self):
        self.data = _tmpdir(self, "bolw-")
        self.addCleanup(lambda: [w.close() for w in
                                 list(launcherwindow._OWNED)])

    def _first(self, on_show=None):
        """The window already open -- as another process: it is not this
        test's own, which a launcher never asks."""
        window = launcherwindow._take(self.data)
        launcherwindow._OWNED.remove(window)
        self.addCleanup(window.close)
        if on_show is not None:
            window.serve(on_show)
        return window

    def test_the_first_start_takes_the_window(self):
        window = launcherwindow.claim(data=self.data)
        self.assertTrue(window.owned)
        self.assertTrue((self.data / launcherwindow.SOCKET_NAME).exists())

    def test_a_second_start_shows_the_window_already_open(self):
        asked = []
        self._first(asked.append)
        with mock.patch.object(launcherwindow, "info") as said:
            self.assertIsNone(launcherwindow.claim(
                "shortcut-1", data=self.data))
        self.assertEqual(asked, ["shortcut-1"])
        self.assertIn("already open", said.call_args[0][0])

    def test_a_window_that_is_quitting_is_waited_for(self):
        first = self._first(lambda _start: None)
        first._closing = True
        clock = _Clock()

        def sleep(seconds):
            clock.sleep(seconds)
            if clock.now >= 1.0 and first.owned:
                first.close()

        window = launcherwindow.claim(data=self.data, sleep=sleep,
                                      clock=clock)
        self.assertTrue(window.owned)

    def test_a_window_that_does_not_answer_does_not_keep_this_one_shut(self):
        # Holds the lock and has no socket: hung, or an older launcher.
        fd = os.open(self.data / launcherwindow.LOCK_NAME,
                     os.O_CREAT | os.O_RDWR, 0o600)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        clock = _Clock()
        with mock.patch.object(launcherwindow, "warn") as warned:
            window = launcherwindow.claim(data=self.data, sleep=clock.sleep,
                                          clock=clock)
        self.assertIsNotNone(window)
        self.assertFalse(window.owned)
        self.assertIn("does not answer", warned.call_args[0][0])

    def test_a_socket_left_by_a_crash_is_replaced(self):
        stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stale.bind(str(self.data / launcherwindow.SOCKET_NAME))
        stale.close()
        window = launcherwindow.claim(data=self.data)
        self.assertTrue(window.owned)
        self.assertEqual(launcherwindow.ask_to_show(self.data), None,
                         "this process never asks its own window")
        launcherwindow._OWNED.remove(window)
        window.serve(lambda _start: None)
        self.assertEqual(launcherwindow.ask_to_show(self.data), "shown")
        launcherwindow._OWNED.append(window)

    def test_a_profile_folder_longer_than_a_socket_path(self):
        # ~/.var/app/<id>/data/bedrock-on-linux/profiles/<name> is, once
        # the socket's name is added.
        data = self.data / ("d" * 100)
        window = launcherwindow.claim(data=data)
        self.addCleanup(window.close)
        self.assertTrue((data / launcherwindow.SOCKET_NAME).exists())
        launcherwindow._OWNED.remove(window)
        window.serve(lambda _start: None)
        self.assertEqual(launcherwindow.ask_to_show(data), "shown")

    def test_a_closed_window_lets_the_next_start_open_its_own(self):
        window = launcherwindow.claim(data=self.data)
        window.close()
        self.assertFalse((self.data / launcherwindow.SOCKET_NAME).exists())
        self.assertTrue(launcherwindow.claim(data=self.data).owned)


class BringForwardTests(unittest.TestCase):
    """x11.bring_instance_windows_forward, on a fake display."""

    class _Windows:
        def __init__(self, tops, inside=None):
            # window -> (class, pid, on_desktop)
            self.tops = tops
            # A virtual desktop's window -> those of the programs in it.
            self.inside = inside or {}
            self.activated = []

        def root(self):
            return 1

        def children(self, window):
            if window == 1:
                within = {w for some in self.inside.values() for w in some}
                return tuple(w for w in self.tops if w not in within)
            return tuple(self.inside.get(window, ()))

        def wm_classes(self, window):
            return (self.tops[window][0],)

        def is_override_redirect(self, _window):
            return False

        def pid(self, window):
            return self.tops[window][1]

        def is_on_desktop(self, window):
            return self.tops[window][2]

        def activate(self, window):
            self.activated.append(window)
            return True

        def flush(self):
            pass

    def test_only_the_games_windows_on_the_desktop_are_raised(self):
        windows = self._Windows({
            10: ("minecraft.windows.exe", 100, True),
            11: ("minecraft.windows.exe", 100, False),  # Wine's own
            12: ("minecraft.windows.exe", 200, True),   # another profile's
            13: ("firefox", 100, True),
        })
        shown = x11.bring_instance_windows_forward(
            "minecraft.windows.exe", {100}, windows=windows)
        self.assertEqual(shown, 1)
        self.assertEqual(windows.activated, [10])

    def _bring(self, windows):
        game = instances.Instance(id="a", display=":0",
                                  wm_class="minecraft.windows.exe")
        return instances.bring_forward(game, windows=windows,
                                       scan=lambda _game: [100, 101])

    def test_the_desktop_a_game_keeps_its_mouse_in_is_its_window(self):
        """PLAY saw no window there, and stopped a game that was played."""
        tops = {
            10: ("explorer.exe", 100, True),
            11: ("explorer.exe", 200, True),    # another Wine program's
            20: ("minecraft.windows.exe", 101, False),
        }
        windows = self._Windows(tops, {10: [20]})
        self.assertEqual(self._bring(windows), 1)
        self.assertEqual(windows.activated, [10])

    def test_that_desktop_is_there_before_the_game_is(self):
        """A game stuck before it has a window is still started again."""
        windows = self._Windows({10: ("explorer.exe", 100, True),
                                 20: ("steam.exe", 101, True)}, {10: [20]})
        self.assertEqual(self._bring(windows), 0)
        self.assertEqual(windows.activated, [])

    def test_no_display_is_no_window(self):
        self.assertEqual(x11.bring_instance_windows_forward(
            "minecraft.windows.exe", {1}, display=""), 0)


class SettleRunningGameTests(unittest.TestCase):
    """What PLAY does with this profile's game already running."""

    def setUp(self):
        self.root = _tmpdir(self, "boli-")
        self.path = self.root / ".launch.lock"

    def _game(self, **options):
        return _record(self.root / "home", self.root / "pfx", self.root,
                       **options)

    def test_a_game_with_a_window_is_brought_forward(self):
        stopped = []
        with mock.patch.object(playguard, "info"):
            with self.assertRaises(playguard.AlreadyRunning):
                playguard.settle_running_game(
                    self.path, games=[self._game()], bring=lambda _g: 1,
                    stop=stopped.append, lock_busy=lambda _p: True)
        self.assertEqual(stopped, [])

    def test_a_game_with_no_window_after_its_start_is_stopped(self):
        game = self._game(started_ago=900)
        stopped, busy = [], [True]
        clock = _Clock()

        def stop(target):
            stopped.append(target.id)
            busy[0] = False   # its launcher lets go once the game is gone

        with mock.patch.object(playguard, "warn") as warned:
            self.assertTrue(playguard.settle_running_game(
                self.path, games=[game], bring=lambda _g: 0, stop=stop,
                lock_busy=lambda _p: busy[0], sleep=clock.sleep,
                clock=clock))
        self.assertEqual(stopped, [game.id])
        self.assertIn("no window", warned.call_args[0][0])

    def test_a_game_still_starting_is_given_the_time_to_open_its_window(self):
        game = self._game(started_ago=10)
        clock = _Clock()
        calls = []

        def bring(_game):
            calls.append(clock.now)
            return 1 if clock.now >= 5 else 0

        with mock.patch.object(playguard, "info"):
            with self.assertRaises(playguard.AlreadyRunning):
                playguard.settle_running_game(
                    self.path, games=[game], bring=bring,
                    stop=lambda _g: self.fail("a starting game was stopped"),
                    lock_busy=lambda _p: True, sleep=clock.sleep,
                    clock=clock)
        self.assertGreaterEqual(len(calls), 6)

    def test_a_game_that_ends_while_waited_for_is_not_stopped(self):
        game = self._game(started_ago=10)
        clock = _Clock()
        with mock.patch.object(playguard, "info"):
            self.assertTrue(playguard.settle_running_game(
                self.path, games=[game], bring=lambda _g: 0,
                stop=lambda _g: self.fail("stopped"),
                lock_busy=lambda _p: clock.now < 3, sleep=clock.sleep,
                clock=clock))

    def test_a_window_nobody_can_see_is_left_alone(self):
        game = self._game(backend=instances.BACKEND_WAYLAND)
        self.assertFalse(playguard.settle_running_game(
            self.path, games=[game], bring=lambda _g: 0,
            stop=lambda _g: self.fail("stopped a game it cannot see"),
            lock_busy=lambda _p: True))

    def test_a_hidden_game_is_shown(self):
        game = self._game(hidden=True)
        with mock.patch.object(instances, "set_hidden") as unhide, \
                mock.patch.object(x11, "bring_instance_windows_forward",
                                  return_value=1), \
                mock.patch.object(playguard, "info"):
            self.assertEqual(playguard.bring_forward(game), 1)
        unhide.assert_called_once_with(game, False)


    def test_a_hidden_game_that_is_not_back_on_screen_yet_is_found(self):
        """The window manager maps it when it gets to it. The look right
        after stopped a game older than two minutes."""
        game = self._game(hidden=True)
        with mock.patch.object(instances, "set_hidden", return_value=1), \
                mock.patch.object(instances, "bring_forward",
                                  return_value=0), \
                mock.patch.object(playguard, "info"):
            self.assertEqual(playguard.bring_forward(game), 1)


class PlayProblemTests(unittest.TestCase):
    """playguard.play_problem: who is asked first."""

    def setUp(self):
        self.profile = _Profile(self)

    def _held(self):
        fd = self.profile.open_lock()
        fcntl.flock(fd, fcntl.LOCK_EX)
        launcher = self.profile.spawn("bedrock-on-linux", in_prefix=False,
                                      lock_fd=fd)
        os.close(fd)
        deadline = time.monotonic() + 5
        while launcher.pid not in prefix.lock_holders(self.profile.lock):
            if time.monotonic() > deadline:
                self.fail("the launcher never held the lock")
            time.sleep(0.02)
        return launcher

    def test_a_free_profile_asks_nothing(self):
        self.assertIsNone(playguard.play_problem(
            settle=lambda _p: self.fail("settled"),
            problem=lambda *_a, **_k: self.fail("asked")))

    def test_the_running_game_is_settled_before_the_answer(self):
        self._held()
        order = []
        playguard.play_problem(
            running=lambda: True,
            settle=lambda _p: order.append("settle"),
            problem=lambda *_a, **_k: order.append("problem"))
        self.assertEqual(order, ["settle", "problem"])

    def test_brought_forward_ends_play(self):
        self._held()

        def settle(_path):
            raise playguard.AlreadyRunning("in front")

        with self.assertRaises(playguard.AlreadyRunning):
            playguard.play_problem(running=lambda: True, settle=settle)

    def test_a_launcher_with_no_game_is_not_settled(self):
        self._held()
        answer = playguard.play_problem(
            running=lambda: False,
            settle=lambda _p: self.fail("settled with no game"),
            problem=lambda op, path: f"refused: {op}")
        self.assertEqual(answer, "refused: start Minecraft")

    def test_another_window_busy_with_this_profile_is_brought_forward(self):
        # #440: whatever holds the lock, the window doing it is shown.
        self._held()
        problem = prefix.profile_session_problem(
            "start Minecraft", running=lambda: False,
            show_window=lambda: "shown")
        self.assertIn("another window", problem)
        self.assertIn("brought to the front", problem)
        problem = prefix.profile_session_problem(
            "start Minecraft", running=lambda: False,
            holder=lambda _p: ("unknown", [], []),
            show_window=lambda: "shown")
        self.assertIn("another window", problem)

    def test_no_window_answering_keeps_the_named_holder(self):
        launcher = self._held()
        problem = prefix.profile_session_problem(
            "start Minecraft", running=lambda: False,
            show_window=lambda: None)
        self.assertIn(f"PID {launcher.pid}", problem)


class WindowlessGameOfAnotherLauncherTests(unittest.TestCase):
    """#453 end to end, with real processes: a launcher still watching a
    game that has no window holds the profile; PLAY stops the game, the
    launcher lets go, and PLAY can go on."""

    def test_play_goes_on(self):
        profile = _Profile(self)
        game = profile.spawn(GAME)
        profile.wait_for_prefix(game)
        # The launcher waits for its game and ends with it, as LaunchWorker
        # does once the wrapper returns.
        watch = (
            "import time\n"
            "def gone():\n"
            "    try:\n"
            f"        stat = open('/proc/{game.pid}/stat').read()\n"
            "    except OSError:\n"
            "        return True\n"
            "    return stat.rpartition(')')[2].split()[0] == 'Z'\n"
            "while not gone():\n"
            "    time.sleep(0.05)\n")
        fd = profile.open_lock()
        fcntl.flock(fd, fcntl.LOCK_EX)
        launcher = profile.spawn("bedrock-on-linux", in_prefix=False,
                                 lock_fd=fd, code=watch)
        os.close(fd)
        root = profile.tmp / "instances"
        record = _record(profile.data, profile.pfx, root, started_ago=900,
                         display="", game_pid=game.pid)
        record.launcher_pid = launcher.pid
        record.launcher_start = instances._process_start(launcher.pid)
        self.assertEqual(prefix.profile_lock_holder()[0], "launcher")

        with mock.patch.object(
                playguard, "profile_games",
                lambda: instances.for_home(profile.data, root=root)), \
                mock.patch.object(instances, "_window_pids",
                                  lambda *_a, **_k: {game.pid}), \
                mock.patch.object(playguard, "bring_forward",
                                  lambda _g: 0), \
                mock.patch.object(playguard, "warn") as warned:
            self.assertEqual(
                len(instances.for_home(profile.data, root=root)), 1)
            # An X11 game with no window: the record is believed.
            with mock.patch.object(instances.Instance, "can_hide",
                                   new=property(lambda _s: True)):
                answer = playguard.play_problem("start Minecraft")
        self.assertIsNone(answer)
        self.assertIn("no window", warned.call_args_list[0][0][0])
        game.wait(timeout=10)
        launcher.wait(timeout=10)
        self.assertFalse(prefix._lock_busy(profile.lock))


_IN_SANDBOX = ["unshare", "--user", "--map-root-user", "--pid", "--fork",
               "--mount-proc"]

_FIRST_WINDOW = """
import os
import sys
import threading
sys.path.insert(0, sys.argv[1])
from bol import launcherwindow
asked = threading.Event()
window = launcherwindow.claim(data=sys.argv[2])
def on_show(start):
    print("asked", repr(start), "pid", os.getpid(), flush=True)
    asked.set()
window.serve(on_show)
print("ready", flush=True)
asked.wait(20)
# Up until the test has read what the second start got: leaving as soon
# as it asked could end this process, and its lock, before the answer
# reached the second start, which then took the lock itself.
sys.stdin.read()
"""

_SECOND_START = """
import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from bol import launcherwindow, prefix
data = Path(sys.argv[2])
print("holders", prefix.lock_holders(data / launcherwindow.LOCK_NAME))
print("claim", launcherwindow.claim("s1", data=data))
"""


def _sandboxes_work():
    try:
        return subprocess.run(_IN_SANDBOX + ["true"], capture_output=True,
                              timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class FlatpakSandboxesTests(unittest.TestCase):
    """#440: two launcher starts in two sandboxes with PID namespaces of
    their own, as two `flatpak run` are. Neither sees the other's
    processes; the second still finds the first window and hands over."""

    def test_the_second_sandbox_shows_the_first_window(self):
        if not _sandboxes_work():
            self.skipTest("unprivileged PID namespaces are not available")
        source = str(Path(__file__).resolve().parent.parent)
        data = _tmpdir(self, "bolns-")
        first = subprocess.Popen(
            _IN_SANDBOX + [sys.executable, "-I", "-c", _FIRST_WINDOW,
                           source, str(data)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(first.wait, 30)
        self.addCleanup(first.kill)
        self.addCleanup(first.stdin.close)
        self.assertEqual(first.stdout.readline().strip(), "ready")
        second = subprocess.run(
            _IN_SANDBOX + [sys.executable, "-I", "-c", _SECOND_START,
                           source, str(data)],
            capture_output=True, text=True, timeout=60)
        # Nothing of the first sandbox can be seen from the second ...
        self.assertIn("holders []", second.stdout)
        # ... and the second start still did not open a window of its own.
        self.assertIn("claim None", second.stdout)
        self.assertEqual(first.stdout.readline().split()[:2],
                         ["asked", "'s1'"])


class GuiThreadingTests(unittest.TestCase):
    """The window answers from a thread of its own."""

    def test_answers_while_the_caller_waits(self):
        data = _tmpdir(self, "bolw-")
        window = launcherwindow._take(data)
        launcherwindow._OWNED.remove(window)
        self.addCleanup(window.close)
        seen = threading.Event()
        window.serve(lambda _start: seen.set())
        self.assertEqual(launcherwindow.ask_to_show(data), "shown")
        self.assertTrue(seen.wait(2))


if __name__ == "__main__":
    unittest.main()
