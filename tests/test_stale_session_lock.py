"""A profile lock that looks held with nothing running (#412, #421, #428).

Real processes and real locks in a throwaway data folder and prefix: what
holds the lock is found by the descriptors each process has open, the way
the launcher has to find it on a player's machine.
"""
# SPDX-License-Identifier: MIT

import fcntl
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from bol import gamesetup, prefix
from bol.log import BolError

EDITION = {"id": "release", "name": "Minecraft"}

# Holds an inherited descriptor and waits: Proton's wrapper (umu-run)
# waiting on what the game left in the prefix.
_WAIT = "import time\nwhile True: time.sleep(1)\n"


def _alive(proc):
    return proc.poll() is None


class _Profile:
    """A data folder, a prefix and the processes a test started in it."""

    def __init__(self, test):
        self.test = test
        self.stack = ExitStack()
        tmp = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.data = tmp / "data"
        self.data.mkdir()
        self.pfx = tmp / "compatdata"
        self.pfx.mkdir()
        self.lock = self.data / ".launch.lock"
        self.stack.enter_context(mock.patch.object(prefix, "DATA",
                                                   self.data))
        self.stack.enter_context(mock.patch.object(
            prefix, "WINE_UWP_PREFIX", tmp / "no-uwp-prefix"))
        self.stack.enter_context(mock.patch.dict(
            os.environ, {"BOL_WINEPREFIX": str(self.pfx)}))
        self.procs = []
        test.addCleanup(self.close)

    def close(self):
        for proc in self.procs:
            if _alive(proc):
                proc.kill()
            proc.wait()
        self.stack.close()

    def spawn(self, argv0, in_prefix=True, lock_fd=None, code=_WAIT):
        """A process whose program is ``argv0``, in this prefix or not,
        holding ``lock_fd`` the way the game wrapper inherits it."""
        env = dict(os.environ)
        env.pop("WINEPREFIX", None)
        if in_prefix:
            # What Proton gives Wine and the game: <compatdata>/pfx/.
            env["WINEPREFIX"] = f"{self.pfx}/pfx/"
        options = {"env": env, "executable": sys.executable,
                   "stdin": subprocess.DEVNULL}
        if lock_fd is not None:
            options["pass_fds"] = (lock_fd,)
        proc = subprocess.Popen([argv0, "-c", code], **options)
        self.procs.append(proc)
        return proc

    def open_lock(self):
        fd = os.open(self.lock, os.O_CREAT | os.O_RDWR, 0o600)
        self.test.addCleanup(lambda: _close(fd))
        return fd

    def wait_for_prefix(self, *procs):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            seen = set(prefix.prefix_processes(self.pfx))
            if all(p.pid in seen for p in procs):
                return
            time.sleep(0.02)
        self.test.fail("the test's processes never showed in the prefix")


def _close(fd):
    try:
        os.close(fd)
    except OSError:
        pass


def _orphan_session(profile, game=False):
    """What a launcher that crashed while Minecraft ran leaves behind: the
    wrapper holding both its locks, the WebView2 updater it waits on, and
    the game itself if it is still up. The launcher's own descriptor is
    gone with it."""
    fd = profile.open_lock()
    fcntl.flock(fd, fcntl.LOCK_EX)
    wrapper = profile.spawn("umu-run", lock_fd=fd)
    updater = profile.spawn(
        r"C:\Program Files (x86)\Microsoft\EdgeUpdate\MicrosoftEdgeUpdate.exe")
    started = [wrapper, updater]
    if game:
        started.append(profile.spawn(
            r"Z:\games\release\1.26.65.1\Minecraft.Windows.exe"))
    os.close(fd)
    profile.wait_for_prefix(*started)
    return started


class LockHoldersTests(unittest.TestCase):
    def test_finds_the_process_that_inherited_the_lock(self):
        profile = _Profile(self)
        wrapper, _updater = _orphan_session(profile)
        self.assertEqual(prefix.lock_holders(profile.lock), [wrapper.pid])
        self.assertTrue(prefix.profile_busy())

    def test_the_wrapper_naming_the_game_is_not_the_game(self):
        # umu-run carries the game's path as an argument; _mc_running reads
        # the whole command line and takes it for the game.
        self.assertEqual(prefix._game_images(
            [1], image=lambda _pid: "python3"), [])
        self.assertEqual(prefix._game_images(
            [1], image=lambda _pid: "microsoftedgeupdate.exe"), [])
        self.assertEqual(prefix._game_images(
            [1], image=lambda _pid: "dungeons.exe"), ["dungeons.exe"])


class OrphanedSessionTests(unittest.TestCase):
    """The launcher crashed or was closed while Minecraft ran (#412)."""

    def test_reproduces_the_lock_held_with_nothing_on_screen(self):
        # Before: the game is gone, its wrapper waits on the updater nobody
        # closes any more, and every PLAY is refused until a reboot.
        profile = _Profile(self)
        _orphan_session(profile)
        with mock.patch.object(prefix, "profile_session_problem",
                               lambda *_a, **_k: None):
            with self.assertRaisesRegex(BolError, "already in progress"):
                with prefix.prefix_operation_lock("start Minecraft"):
                    pass

    def test_a_session_the_game_has_left_is_ended_and_play_goes_on(self):
        profile = _Profile(self)
        wrapper, updater = _orphan_session(profile)
        self.assertEqual(prefix.profile_lock_holder()[0], "leftover")
        with mock.patch.object(prefix, "warn") as said:
            with prefix.prefix_operation_lock("start Minecraft"):
                self.assertTrue(prefix.held_here())
        wrapper.wait(timeout=5)
        updater.wait(timeout=5)
        self.assertIn("microsoftedgeupdate.exe", said.call_args[0][0])
        self.assertFalse(prefix.profile_busy())

    def test_setup_or_join_ends_it_before_asking_about_the_shared_files(self):
        profile = _Profile(self)
        wrapper, _updater = _orphan_session(profile)
        with mock.patch.object(prefix, "warn"), \
                mock.patch.object(gamesetup, "do_setup") as setup:
            gamesetup.setup_or_join(EDITION, "1.26.65.1", busy=lambda: None)
        wrapper.wait(timeout=5)
        setup.assert_called_once()

    def test_a_game_still_running_is_never_stopped(self):
        profile = _Profile(self)
        started = _orphan_session(profile, game=True)
        self.assertEqual(prefix.profile_lock_holder()[0], "game")
        with self.assertRaisesRegex(BolError, "Minecraft is still running, "
                                    "from a launcher that has since closed"):
            with prefix.prefix_operation_lock("start Minecraft"):
                pass
        self.assertTrue(all(_alive(proc) for proc in started))

    def test_a_session_that_cannot_be_stopped_says_force_stop(self):
        profile = _Profile(self)
        _orphan_session(profile)

        def stuck(_pfx):
            raise BolError("Could not stop 2 Wine/Proton process(es)")

        with mock.patch.object(prefix, "stop_prefix_procs", stuck):
            with self.assertRaisesRegex(BolError, "Force stop Minecraft"):
                with prefix.prefix_operation_lock("start Minecraft"):
                    pass


class WhoHoldsItTests(unittest.TestCase):
    def test_this_launchers_own_installation_is_named_as_such(self):
        # #412, #421, #428: a download from the Installations page held the
        # lock, and PLAY said other games were running.
        _Profile(self)
        with prefix.prefix_operation_lock("install or update BedrockOnLinux"):
            with mock.patch.object(gamesetup, "do_setup") as setup, \
                    mock.patch.object(gamesetup, "use_game_dir") as use:
                with self.assertRaises(BolError) as raised:
                    gamesetup.setup_or_join(EDITION, "1.26.65.1",
                                            busy=lambda: "update")
        setup.assert_not_called()
        use.assert_not_called()
        said = str(raised.exception)
        self.assertIn("this launcher is still installing", said)
        self.assertNotIn("games", said)

    def test_the_launch_after_joining_names_it_too(self):
        # The second half of each report: "starting the installed build
        # beside them", then the launch lock refused with the generic text.
        _Profile(self)
        with prefix.prefix_operation_lock("install or update BedrockOnLinux"):
            with self.assertRaisesRegex(BolError, "this launcher is still"):
                with prefix.launch_lock(join=True):
                    pass

    def test_another_launcher_process_is_named_by_its_pid(self):
        profile = _Profile(self)
        holder = profile.spawn("bol", in_prefix=False, code=(
            "import fcntl, os, sys, time\n"
            f"fd = os.open({str(profile.lock)!r}, os.O_CREAT | os.O_RDWR)\n"
            "fcntl.flock(fd, fcntl.LOCK_EX)\n"
            "time.sleep(60)\n"))
        deadline = time.monotonic() + 5
        while not prefix.profile_busy() and time.monotonic() < deadline:
            time.sleep(0.02)
        with self.assertRaises(BolError) as raised:
            with prefix.prefix_operation_lock("start Minecraft"):
                pass
        said = str(raised.exception)
        self.assertIn("another BedrockOnLinux window or command", said)
        self.assertIn(f"PID {holder.pid}", said)
        self.assertTrue(_alive(holder))

    def test_a_lock_let_go_meanwhile_is_simply_taken(self):
        _Profile(self)
        # The holder left between the refusal and the look at who it was.
        with mock.patch.object(prefix, "profile_session_problem",
                               lambda *_a, **_k: None), \
                mock.patch.object(prefix.fcntl, "flock",
                                  side_effect=[BlockingIOError(), None]):
            with prefix.prefix_operation_lock("start Minecraft"):
                pass


class CrashedInstallTests(unittest.TestCase):
    def test_a_launcher_killed_mid_install_leaves_no_lock(self):
        # The download it started (xodus-cli, a Popen like any other) does
        # not inherit the lock, so the next launcher finds it free.
        profile = _Profile(self)
        code = (
            "import subprocess, sys, time\n"
            f"sys.path.insert(0, {str(Path(__file__).parent.parent)!r})\n"
            "from pathlib import Path\n"
            "from bol import prefix\n"
            f"prefix.DATA = Path({str(profile.data)!r})\n"
            "with prefix.prefix_operation_lock('install'):\n"
            "    child = subprocess.Popen([sys.executable, '-c',\n"
            "        'import time; time.sleep(60)'])\n"
            "    print(child.pid, flush=True)\n"
            "    time.sleep(60)\n")
        launcher = subprocess.Popen([sys.executable, "-c", code],
                                    stdout=subprocess.PIPE, text=True)
        self.addCleanup(launcher.wait)
        download = int(launcher.stdout.readline())
        self.addCleanup(lambda: _kill(download))
        self.assertTrue(prefix.profile_busy())
        launcher.send_signal(signal.SIGKILL)
        launcher.wait()
        launcher.stdout.close()
        self.assertTrue(os.path.exists(f"/proc/{download}"))
        self.assertEqual(prefix.lock_holders(profile.lock), [])
        self.assertFalse(prefix.profile_busy())


def _kill(pid):
    try:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
    except (ProcessLookupError, ChildProcessError):
        pass


class InstallationsCancelTests(unittest.TestCase):
    """Cancel on the Installations page stops more than the Store download
    (#421): until then, PLAY is refused for the installation."""

    def test_cancel_stops_a_download_that_is_not_the_stores(self):
        from bol.gui_installations import INSTALL_CANCELLED, install_build
        cancel = threading.Event()
        reached = []

        def setup(_edition, _tag, progress):
            progress(1, 100)
            cancel.set()  # the player clicks Cancel
            progress(2, 100)
            reached.append("downloaded everything")

        with self.assertRaisesRegex(BolError, INSTALL_CANCELLED):
            install_build({"edition": EDITION, "tag": "1.26.65.1"}, cancel,
                          setup=setup)
        self.assertEqual(reached, [])

    def test_cancel_lets_the_profile_lock_go(self):
        from bol.gui_installations import install_build
        _Profile(self)
        cancel = threading.Event()

        def setup(_edition, _tag, progress):
            with prefix.prefix_operation_lock("install"):
                cancel.set()
                progress(5, 100)

        with self.assertRaises(BolError):
            install_build({"edition": EDITION, "tag": "1.27.0.20"}, cancel,
                          setup=setup)
        self.assertFalse(prefix.profile_busy())
        self.assertFalse(prefix.held_here())


if __name__ == "__main__":
    unittest.main()
