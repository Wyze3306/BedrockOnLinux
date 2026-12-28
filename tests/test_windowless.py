"""PLAY while a start with no launcher window gets the game ready (#597).

"Play without the launcher" shows nothing until the game's window opens. A
player who saw nothing happen opened the launcher and pressed PLAY, twice:
it was refused, naming the PID of the command that was starting the game,
with 'kill' to type in a terminal.
"""
# SPDX-License-Identifier: MIT

import contextlib
import io
import os
import subprocess
import sys
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bol import cli, playguard, prefix, supervision, util, windowless
from bol.log import Cancelled
from tests.test_play_already_running import (
    _IN_SANDBOX,
    GAME,
    _Clock,
    _sandboxes_work,
    _tmpdir,
)
from tests.test_stale_session_lock import _alive, _Profile

SOURCE = str(Path(__file__).resolve().parent.parent)


class FollowTests(unittest.TestCase):
    """windowless.follow(), with the other start's answers written here."""

    def _follow(self, look, busy=lambda _now: True, killed_at=None):
        """What follow() finds when, at each second, the other start answers
        ``look(now)`` and holds the profile while ``busy(now)``. Asked to
        stop, it lets go of the profile."""
        clock = _Clock()
        self.clock, self.stopped_at, self.said = clock, None, []

        def asked(verb, _folder, _seen=0):
            if verb == "stop":
                self.stopped_at = clock.now
                return None
            return look(clock.now)

        def pause(seconds):
            clock.sleep(seconds)
            if killed_at is not None and clock.now >= killed_at:
                raise Cancelled("KILL")

        with mock.patch.object(prefix, "prefix_operation_lock",
                               lambda _op: contextlib.nullcontext()), \
                mock.patch.object(prefix, "_session_prefixes",
                                  lambda: [Path("pfx")]), \
                mock.patch.object(prefix, "stop_prefix_procs") as emptied, \
                mock.patch.object(windowless.log, "_LOG_SINK",
                                  self.said.append), \
                mock.patch.object(windowless.log, "_print"):
            try:
                return windowless.follow(
                    Path("data/.launch.lock"), asked=asked,
                    busy=lambda _p: self.stopped_at is None
                    and busy(clock.now),
                    pause=pause, sleep=clock.sleep, clock=clock)
            finally:
                self.emptied = emptied.call_count

    @staticmethod
    def _at_work(now, **more):
        return {"who": "bedrock-on-linux play", "game": False,
                "ran": int(now * 50), "said": [], "seen": 0, **more}

    def test_nobody_there_leaves_the_question_to_others(self):
        self.assertIsNone(self._follow(lambda _now: None))
        self.assertEqual(self.clock.now, 0)

    def test_a_game_that_was_up_already_is_not_followed(self):
        self.assertIsNone(self._follow(
            lambda now: self._at_work(now, game=True)))

    def test_ends_with_the_game_the_other_start_was_preparing(self):
        self.assertEqual(self._follow(
            lambda now: self._at_work(now, game=now >= 40)), windowless.GAME)
        self.assertEqual(self.clock.now, 40)
        self.assertIsNone(self.stopped_at)
        self.assertIn("bedrock-on-linux play", self.said[0])

    def test_a_long_download_is_waited_for(self):
        self.assertEqual(self._follow(
            lambda now: self._at_work(now, game=now >= 3 * 3600)),
            windowless.GAME)
        self.assertIsNone(self.stopped_at)

    def test_play_can_start_once_the_other_start_gave_up(self):
        self.assertEqual(self._follow(
            lambda now: self._at_work(now) if now < 12 else None,
            busy=lambda now: now < 12), windowless.OVER)
        self.assertIsNone(self.stopped_at)

    def test_between_two_of_its_steps_nobody_answers(self):
        """It lets go of the profile after its setup, and takes it again to
        start the game."""
        self.assertEqual(self._follow(
            lambda now: None if 10 <= now < 13
            else self._at_work(now, game=now >= 30)), windowless.GAME)

    def test_whoever_took_the_profile_next_is_asked_the_usual_way(self):
        self.assertIsNone(self._follow(
            lambda now: self._at_work(now) if now < 10 else None))
        self.assertLess(self.clock.now, 20)
        self.assertIsNone(self.stopped_at)

    def test_what_it_does_is_shown_here(self):
        lines = {0: [":: Installing Minecraft …"], 2: ["!! a warning"]}
        self._follow(lambda now: self._at_work(
            now, said=lines.get(now, []), game=now >= 5))
        self.assertEqual(self.said[1:],
                         [":: Installing Minecraft …", "!! a warning"])

    def test_one_that_hung_is_replaced(self):
        self.assertEqual(self._follow(
            lambda now: self._at_work(min(now, 20))), windowless.OVER)
        self.assertGreaterEqual(self.stopped_at,
                                20 + windowless.STUCK_AFTER_S)
        self.assertLess(self.stopped_at, 30 + windowless.STUCK_AFTER_S)
        self.assertEqual(self.emptied, 1)
        self.assertIn("hung", self.said[-1])

    def test_a_kernel_that_does_not_count_proves_nothing(self):
        self.assertEqual(self._follow(
            lambda now: self._at_work(now, ran=None, game=now >= 3600)),
            windowless.GAME)
        self.assertIsNone(self.stopped_at)

    def test_kill_stops_the_start_it_goes_along_with(self):
        with self.assertRaises(Cancelled) as stopped:
            self._follow(self._at_work, killed_at=7)
        self.assertEqual(self.stopped_at, 7)
        self.assertEqual(self.emptied, 1)
        self.assertIn("was stopped", str(stopped.exception))

    def test_one_that_another_play_stopped_is_not_replaced(self):
        """Two clicks in the menu, then the launcher: KILL there stopped the
        first start, and the second one opened the game all the same."""
        with self.assertRaisesRegex(Cancelled, "was stopped"):
            self._follow(lambda now: self._at_work(now, stopped=now >= 9))
        self.assertEqual(self.clock.now, 9)
        self.assertIsNone(self.stopped_at)

    def test_play_pressed_after_the_stop_starts_the_game(self):
        self.assertEqual(self._follow(
            lambda now: self._at_work(now, stopped=True, game=True),
            busy=lambda now: now < 3), windowless.OVER)
        self.assertEqual(self.clock.now, 3)
        self.assertIsNone(self.stopped_at)

    def test_one_that_says_nothing_is_not_waited_for_for_ever(self):
        self.assertIsNone(self._follow(lambda _now: {}))
        self.assertLess(self.clock.now, 2 * windowless.SILENT_LIMIT_S)
        self.assertIsNone(self.stopped_at)


class SaidTests(unittest.TestCase):
    def test_each_line_is_given_once_and_no_error(self):
        said = windowless._Said(keep=3)
        for line in (":: one", "xx failed", ":: two"):
            said.add(line)
        lines, seen = said.since(0)
        self.assertEqual(lines, [":: one", ":: two"])
        self.assertEqual(said.since(seen), ([], seen))
        for line in (":: 3", ":: 4", ":: 5", ":: 6"):
            said.add(line)
        self.assertEqual(said.since(seen)[0], [":: 4", ":: 5", ":: 6"])


class StartTests(unittest.TestCase):
    """The commands that start the game with no window answer for it."""

    def test_only_inside_such_a_command(self):
        data = _tmpdir(self, "bolp-")
        with windowless.answering(data):
            self.assertIsNone(windowless.ask("look", data))
        with windowless.start():
            self.assertIsNone(windowless.ask("look", data))
            with windowless.answering(data), \
                    mock.patch.object(prefix, "_game_running_in_prefixes",
                                      return_value=False):
                self.assertFalse(windowless.ask("look", data)["game"])
            self.assertIsNone(windowless.ask("look", data))
        self.assertFalse(windowless._STARTING)

    def _play(self, **patches):
        """`play`, and whether it answered for the profile meanwhile."""
        seen = []
        fakes = {"msa_signed_in": lambda: True,
                 "update_game_before_play":
                     lambda always=False: seen.append("update"),
                 "selected_build_unfinished": lambda: False,
                 "launch": lambda **_k: seen.append(windowless._STARTING),
                 "supervision": mock.Mock(), "err": lambda _m: None}
        fakes.update(patches)
        with contextlib.ExitStack() as stack:
            for name, fake in fakes.items():
                stack.enter_context(mock.patch.object(cli, name, fake))
            stack.enter_context(mock.patch.object(
                sys, "argv", ["bedrock-on-linux", "play"]))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            cli.main()
        return seen

    def test_play_answers_for_the_profile(self):
        self.assertEqual(self._play(), ["update", True])
        self.assertFalse(windowless._STARTING)

    def test_play_has_nothing_to_do_once_another_start_did_it(self):
        self.assertEqual(self._play(go_along=mock.Mock(
            side_effect=playguard.AlreadyRunning("up"))), [])

    def test_play_ends_with_the_start_it_went_along_with(self):
        with self.assertRaises(SystemExit) as ended:
            self._play(go_along=mock.Mock(side_effect=Cancelled("stopped")))
        self.assertEqual(ended.exception.code, 143)

    def test_one_that_was_stopped_still_puts_things_back(self):
        """Its next step is refused the profile, not what it does last."""
        data = _tmpdir(self, "bolp-")
        self.addCleanup(windowless._ASKED_TO_STOP.clear)
        with self.assertRaises(SystemExit), windowless.start():
            windowless._ASKED_TO_STOP.set()
            with windowless.putting_back(), windowless.answering(data):
                self.assertIsNone(windowless.ask("look", data))
            with windowless.answering(data):
                self.fail("went on")

    def test_one_with_no_turn_to_answer_is_still_there(self):
        """Its queue of questions is soon full."""
        data = _tmpdir(self, "bolp-")
        listener = windowless._Socket(data / windowless.SOCKET_NAME)
        self.addCleanup(listener.close)
        self.assertEqual(
            [windowless.ask("look", data, timeout=0.05) for _ in range(12)],
            [{}] * 12)


# A start with no window, in a process of its own: it says "ready" once it
# holds the profile, then does the rest given to it.
_COMMAND = """
import os
import subprocess
import sys
import threading
import time
sys.path.insert(0, sys.argv[1])
from bol import cli, log, prefix, supervision
WINE = dict(os.environ, WINEPREFIX=os.environ["BOL_WINEPREFIX"])

def launch(**_options):
    with prefix.launch_lock(join=True):
        log.info("Installing Minecraft …")
        print("ready", flush=True)
        try:
%s
        finally:
            print("put back", flush=True)

cli.launch = launch
cli.msa_signed_in = lambda: True
sys.argv = ["bedrock-on-linux", "play"]
cli.main()
"""

# What the game's wrapper is for the launcher, and the look at it.
_SESSION = """
supervision.begin_session()
keeper = subprocess.Popen(
    ["sh", "-c", "while sleep 0.2; do :; done"])
wrapper = subprocess.Popen(["sleep", "600"], env=WINE)
print(wrapper.pid, flush=True)
while wrapper.poll() is None:
    time.sleep(0.2)
supervision.end_session()
print("record cleared", flush=True)
"""


class PlayBesideItTests(unittest.TestCase):
    """The window's PLAY beside a real `play`, with real processes."""

    def setUp(self):
        self.profile = _Profile(self)
        for name, value in (("LOOK_EVERY_S", 0.1), ("STUCK_AFTER_S", 2.0)):
            patch = mock.patch.object(windowless, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def _command(self, rest="sys.stdin.readline()", wrap=()):
        rest = textwrap.indent(textwrap.dedent(rest).strip(), " " * 12)
        env = dict(os.environ, BOL_HOME=str(self.profile.data),
                   BOL_WINEPREFIX=str(self.profile.pfx))
        env.pop("WINEPREFIX", None)
        command = subprocess.Popen(
            [*wrap, sys.executable, "-c", _COMMAND % rest, SOURCE], env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(command.stdout.close)
        self.addCleanup(command.stdin.close)
        self.profile.procs.append(command)
        for line in command.stdout:
            if line.strip() == "ready":
                return command
        self.fail("the command never held the profile")

    def _play(self, after=0.0, then=None):
        """PLAY, with ``then()`` called while it waits."""
        timer = threading.Timer(after, then or (lambda: None))
        timer.start()
        self.addCleanup(timer.join)
        return playguard.play_problem("start Minecraft 1.26.70.3")

    def _kill(self):
        """PLAY, then KILL a second later."""
        killed = threading.Event()
        with util.download_hooks(cancelled=killed.is_set), \
                self.assertRaisesRegex(Cancelled, "was stopped"):
            self._play(1.0, killed.set)

    def _gone(self, pid):
        deadline = time.monotonic() + 5
        while os.path.exists(f"/proc/{pid}") \
                and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(os.path.exists(f"/proc/{pid}"))

    def _give_up(self, command):
        command.stdin.write("\n")
        command.stdin.flush()

    def test_play_is_not_refused_and_starts_the_game_itself(self):
        command = self._command()
        problem = self._play(1.0, lambda: self._give_up(command))
        self.assertIsNone(problem)
        self.assertEqual(command.wait(10), 0)
        self.assertFalse(prefix._lock_busy(self.profile.lock))

    def test_play_ends_with_the_game_the_command_started(self):
        command = self._command()
        with self.assertRaisesRegex(playguard.AlreadyRunning, "has started"):
            self._play(1.0, lambda: self.profile.spawn(GAME))
        self.assertTrue(_alive(command))

    def test_what_the_command_does_is_shown(self):
        command, said = self._command(), []
        with mock.patch.object(windowless.log, "_LOG_SINK", said.append):
            self._play(1.0, lambda: self._give_up(command))
        self.assertEqual(said.count(":: Installing Minecraft …"), 1)

    def test_kill_stops_the_command_and_it_puts_things_back(self):
        command = self._command("time.sleep(600)")
        self._kill()
        self.assertEqual(command.wait(10), 143)
        self.assertEqual(command.stdout.readline().strip(), "put back")
        self.assertFalse(prefix._lock_busy(self.profile.lock))

    def test_the_command_ends_the_wine_nobody_else_sees(self):
        """In a Flatpak, Wine runs where only that start sees it: with it
        left there, the next PLAY was a second writer in the prefix."""
        command = self._command("""
            out = subprocess.run(["sh", "-c", "sleep 600 >&- & echo $!"],
                                 env=WINE, stdout=subprocess.PIPE, text=True)
            print(out.stdout.strip(), flush=True)
            time.sleep(600)""")
        service = int(command.stdout.readline())
        with mock.patch.object(prefix, "stop_prefix_procs"):
            self._kill()
        self._gone(service)

    def test_kill_lets_a_supervised_session_finish(self):
        """As a shutdown does, so that the GPU safety record is cleared."""
        command = self._command(_SESSION)
        wrapper = int(command.stdout.readline())
        self._kill()
        command.wait(10)
        self.assertEqual(command.stdout.read().split("\n")[:2],
                         ["record cleared", "put back"])
        self._gone(wrapper)

    def test_kill_is_heard_by_the_other_starts_that_wait(self):
        self._command("time.sleep(600)")
        heard = []

        def other_start():
            try:
                heard.append(windowless.follow(self.profile.lock))
            except Cancelled as exc:
                heard.append(str(exc))

        other = threading.Thread(target=other_start)
        other.start()
        self._kill()
        other.join(10)
        self.assertEqual(heard, [windowless.STOPPED])

    def test_a_hung_command_is_replaced_with_what_it_started(self):
        command = self._command("""
            child = subprocess.Popen(["sleep", "600"])
            print(child.pid, flush=True)
            time.sleep(600)""")
        child = int(command.stdout.readline())
        self.assertIsNone(self._play())
        command.wait(10)
        self._gone(child)

    def test_a_hung_wrapper_is_not_hidden_by_those_that_look_at_it(self):
        """The launcher, and the session keeper in a Flatpak, look at the
        game's wrapper every second for as long as it is there."""
        command = self._command(_SESSION)
        wrapper = int(command.stdout.readline())
        self.assertIsNone(self._play())
        command.wait(10)
        self._gone(wrapper)

    def test_a_command_at_work_is_left_alone(self):
        command = self._command("""
            told = threading.Thread(target=sys.stdin.readline)
            told.start()
            while told.is_alive():
                time.sleep(0.2)""")
        started = time.monotonic()
        self.assertIsNone(self._play(5.0, lambda: self._give_up(command)))
        self.assertGreater(time.monotonic() - started, 4.5)
        self.assertEqual(command.wait(10), 0)

    def test_from_another_flatpak_sandbox(self):
        """Neither sees the other's processes there."""
        if not _sandboxes_work():
            self.skipTest("unprivileged PID namespaces are not available")
        command = self._command(wrap=_IN_SANDBOX)
        problem = self._play(1.0, lambda: self._give_up(command))
        self.assertIsNone(problem)
        self.assertEqual(command.wait(10), 0)


class LauncherWindowStillAnswersTests(unittest.TestCase):
    """A launcher window that holds the profile is not such a start: it is
    shown, as before."""

    def test_the_window_is_named(self):
        profile = _Profile(self)
        with prefix.prefix_operation_lock("install Minecraft"):
            self.assertTrue(prefix._lock_busy(profile.lock))
            self.assertIsNone(windowless.follow(profile.lock))


class SupervisionTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(supervision.end_session)

    def test_a_session_asked_to_stop_ends_with_no_signal(self):
        self.assertFalse(supervision.ask_to_stop())
        supervision.begin_session()
        self.assertTrue(supervision.session_active())
        self.assertIsNone(supervision.stop_requested_for())
        self.assertTrue(supervision.ask_to_stop())
        self.assertIsNotNone(supervision.stop_requested_for())
        with mock.patch.object(supervision, "_redeliver") as ended:
            supervision.end_session()
        ended.assert_not_called()
        self.assertFalse(supervision.session_active())

    def test_the_second_try_of_a_launch_keeps_the_request(self):
        """A stop asked for while the licence was asked for again was
        forgotten, and the game started."""
        supervision.begin_session()
        supervision.ask_to_stop()
        supervision.begin_session()
        self.assertIsNotNone(supervision.stop_requested_for())
        supervision.end_session()
        supervision.begin_session()
        self.assertIsNone(supervision.stop_requested_for())


if __name__ == "__main__":
    unittest.main()
