"""A profile lock that looks held with nothing running (#412, #421, #428).

Real processes and real locks in a throwaway data folder and prefix: what
holds the lock is found by the descriptors each process has open, the way
the launcher has to find it on a player's machine.
"""
# SPDX-License-Identifier: MIT

import fcntl
import os
import shutil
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
        # Where a profile's prefix is: <data>/compatdata/pfx.
        self.pfx = self.data / "compatdata" / "pfx"
        self.pfx.mkdir(parents=True)
        self.lock = self.data / ".launch.lock"
        self.tmp = tmp
        # Every profile's games, and the lock on them, in one place.
        self.shared = tmp / "shared" / ".shared-assets.lock"
        self.stack.enter_context(mock.patch.object(
            prefix, "GAMES", tmp / "shared" / "games"))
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

    def spawn(self, argv0, in_prefix=True, lock_fd=None, code=_WAIT,
              wrapper=False):
        """A process whose program is ``argv0``, in this prefix or not,
        holding ``lock_fd`` the way the game wrapper inherits it."""
        env = dict(os.environ)
        env.pop("WINEPREFIX", None)
        if wrapper:
            # umu-run is started with the prefix the launcher names.
            env["WINEPREFIX"] = str(self.pfx)
        elif in_prefix:
            # Proton gives Wine and the game <prefix>/pfx/.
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
    wrapper = profile.spawn("umu-run", lock_fd=fd, wrapper=True)
    updater = profile.spawn(
        r"C:\Program Files (x86)\Microsoft\EdgeUpdate\MicrosoftEdgeUpdate.exe")
    started = [wrapper, updater]
    if game:
        started.append(profile.spawn(
            r"Z:\games\release\1.26.65.1\Minecraft.Windows.exe"))
    os.close(fd)
    profile.wait_for_prefix(*started)
    return started


def _other_profile(profile, name="two"):
    """Another profile beside ``profile``: its data folder, with the launch
    lock its launcher made, and the prefix its games run in."""
    data = profile.tmp / "profiles" / name
    pfx = data / "compatdata" / "pfx"
    pfx.mkdir(parents=True)
    (data / ".launch.lock").touch()
    return pfx


def _spawn_in(profile, pfx, argv0, lock_fd=None, wrapper=False):
    env = dict(os.environ)
    env["WINEPREFIX"] = str(pfx) if wrapper else f"{pfx}/pfx/"
    options = {"env": env, "executable": sys.executable,
               "stdin": subprocess.DEVNULL}
    if lock_fd is not None:
        options["pass_fds"] = (lock_fd,)
    proc = subprocess.Popen([argv0, "-c", _WAIT], **options)
    profile.procs.append(proc)
    return proc


def _wait_until(test, check):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(0.02)
    test.fail("never happened")


def _other_profiles_orphan(profile, mode=fcntl.LOCK_SH, game=False):
    """Another profile's session whose launcher went while its game ran:
    its wrapper holds the shared files (shared once the game started), and
    waits on the WebView2 updater."""
    pfx = _other_profile(profile)
    profile.shared.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(profile.shared, os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, mode)
    started = [_spawn_in(profile, pfx, "umu-run", lock_fd=fd, wrapper=True),
               _spawn_in(profile, pfx, "MicrosoftEdgeUpdate.exe")]
    if game:
        started.append(_spawn_in(profile, pfx, "Minecraft.Windows.exe"))
    os.close(fd)
    _wait_until(profile.test, lambda: set(p.pid for p in started) <= set(
        prefix.prefix_processes(pfx)))
    return started


class OtherProfilesSessionTests(unittest.TestCase):
    """The shared files' lock, held by another profile's orphan session."""

    def test_430_an_install_is_no_longer_refused_for_games_not_running(self):
        profile = _Profile(self)
        wrapper, updater = _other_profiles_orphan(profile)
        self.assertEqual(prefix.shared_assets_holder(), "games")
        with mock.patch.object(gamesetup, "_game_root", return_value=None), \
                mock.patch.object(prefix, "warn"), \
                mock.patch.object(gamesetup, "do_setup") as setup:
            gamesetup.setup_or_join(
                {"id": "preview", "name": "Minecraft Preview for Windows"},
                "1.27.0.20")
        wrapper.wait(timeout=5)
        updater.wait(timeout=5)
        setup.assert_called_once()

    def test_a_launch_does_not_wait_on_a_session_nobody_prepares(self):
        profile = _Profile(self)
        wrapper, _updater = _other_profiles_orphan(profile, fcntl.LOCK_EX)
        with mock.patch.object(prefix, "warn"), \
                mock.patch.object(prefix, "info") as said:
            with prefix.launch_lock(join=True) as locks:
                self.assertTrue(locks.sole)
        said.assert_not_called()  # "Another profile is preparing …"
        wrapper.wait(timeout=5)

    def test_an_installation_ends_it_too(self):
        profile = _Profile(self)
        wrapper, _updater = _other_profiles_orphan(profile)
        with mock.patch.object(prefix, "warn"):
            with prefix.shared_assets_lock("install", exclusive=True):
                pass
        wrapper.wait(timeout=5)

    def test_its_game_still_running_is_never_stopped(self):
        profile = _Profile(self)
        started = _other_profiles_orphan(profile, game=True)
        with self.assertRaisesRegex(BolError, "still running from a "
                                    "launcher that has since closed"):
            with prefix.shared_assets_lock("install", exclusive=True):
                pass
        self.assertTrue(all(_alive(proc) for proc in started))

    def test_a_session_its_launcher_still_runs_is_left_alone(self):
        # Another profile playing, its game just closed: its own launcher
        # is about to close the updater. Not an orphan.
        profile = _Profile(self)
        pfx = _other_profile(profile)
        profile.shared.parent.mkdir(parents=True, exist_ok=True)
        launcher = subprocess.Popen([sys.executable, "-c", (
            "import fcntl\n"
            "import os\n"
            "import subprocess\n"
            "import sys\n"
            "import time\n"
            f"fd = os.open({str(profile.shared)!r}, os.O_CREAT | os.O_RDWR)\n"
            "fcntl.flock(fd, fcntl.LOCK_SH)\n"
            "env = dict(os.environ, WINEPREFIX=sys.argv[1])\n"
            "w = subprocess.Popen(['umu-run', '-c', 'import time; "
            "time.sleep(60)'], executable=sys.executable, env=env, "
            "pass_fds=(fd,))\n"
            "print(w.pid, flush=True)\n"
            "time.sleep(60)\n"), str(pfx)], stdout=subprocess.PIPE,
            text=True)
        profile.procs.append(launcher)
        wrapper = int(launcher.stdout.readline())
        self.addCleanup(launcher.stdout.close)
        self.addCleanup(lambda: _kill(wrapper))
        self.assertFalse(prefix.end_orphaned_sessions(profile.shared))
        with self.assertRaisesRegex(BolError, f"PID .*{launcher.pid}"):
            with prefix.shared_assets_lock("install", exclusive=True):
                pass
        self.assertTrue(os.path.exists(f"/proc/{wrapper}"))
        self.assertTrue(_alive(launcher))

    def test_a_launcher_with_wineprefix_exported_is_no_wrapper(self):
        # Only a prefix a profile runs its games in makes a wrapper.
        profile = _Profile(self)
        self.assertFalse(prefix._managed_prefix(Path.home() / ".wine"))
        self.assertTrue(prefix._managed_prefix(profile.pfx))
        self.assertTrue(prefix._managed_prefix(_other_profile(profile)))


class WineUwpSessionTests(unittest.TestCase):
    """#435: a UWP build runs on wine-uwp, which is started with the launch
    locks itself, so wineserver and every Wine service inherit them."""

    def _uwp_profile(self):
        profile = _Profile(self)
        uwp = profile.data / "wine-uwp-prefix"
        uwp.mkdir()
        profile.stack.enter_context(
            mock.patch.object(prefix, "WINE_UWP_PREFIX", uwp))
        return profile, uwp

    def _leftovers(self, profile, uwp, *argv0s):
        fd = profile.open_lock()
        fcntl.flock(fd, fcntl.LOCK_EX)
        started = []
        for argv0 in argv0s:
            env = dict(os.environ, WINEPREFIX=str(uwp))
            proc = subprocess.Popen(
                [argv0, "-c", _WAIT], executable=sys.executable, env=env,
                stdin=subprocess.DEVNULL, pass_fds=(fd,))
            profile.procs.append(proc)
            started.append(proc)
        os.close(fd)
        _wait_until(self, lambda: {p.pid for p in started} <= set(
            prefix.prefix_processes(uwp)))
        return started

    def test_what_wine_kept_after_the_game_is_ended(self):
        profile, uwp = self._uwp_profile()
        started = self._leftovers(
            profile, uwp, "/usr/lib/wine/wineserver64",
            r"C:\windows\system32\services.exe",
            r"C:\windows\system32\dllhost.exe")
        self.assertEqual(prefix.profile_lock_holder()[0], "leftover")
        with mock.patch.object(prefix, "warn"):
            with prefix.prefix_operation_lock("start Minecraft"):
                pass
        for proc in started:
            proc.wait(timeout=5)

    def test_a_uwp_game_still_up_is_left_alone(self):
        profile, uwp = self._uwp_profile()
        started = self._leftovers(
            profile, uwp, "/usr/lib/wine/wineserver64",
            r"C:\Program Files\WindowsApps\Microsoft.MinecraftUWP"
            r"\Minecraft.Windows.exe")
        with self.assertRaisesRegex(BolError, "still running"):
            with prefix.prefix_operation_lock("start Minecraft"):
                pass
        self.assertTrue(all(_alive(proc) for proc in started))

    @unittest.skipUnless(os.environ.get("BOL_TEST_REAL_WINE") == "1"
                         and shutil.which("wine"),
                         "set BOL_TEST_REAL_WINE=1 with Wine installed")
    def test_real_wine_keeps_the_locks_it_was_handed(self):
        profile, uwp = self._uwp_profile()
        fd = profile.open_lock()
        fcntl.flock(fd, fcntl.LOCK_EX)
        env = dict(os.environ, WINEPREFIX=str(uwp), WINEDEBUG="-all",
                   WINEDLLOVERRIDES="mscoree,mshtml=")
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)
        wine = subprocess.Popen(
            ["wine", "cmd", "/c", "exit"], env=env, pass_fds=(fd,),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.close(fd)
        self.assertEqual(wine.wait(timeout=240), 0)
        # The game's process is gone; wineserver and its services are not.
        holders = prefix.lock_holders(profile.lock)
        self.assertTrue(holders)
        self.assertTrue(any(prefix._process_image(pid).startswith(
            "wineserver") for pid in holders))
        with mock.patch.object(prefix, "warn"):
            with prefix.prefix_operation_lock("start Minecraft"):
                pass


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
            "import fcntl\n"
            "import os\n"
            "import sys\n"
            "import time\n"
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

    def test_another_launcher_says_what_it_was_started_from_and_when(self):
        # #478, #479: a PID alone did not let the player find the launcher
        # holding the locks, an older one still downloading hours later.
        profile = _Profile(self)
        appimage = "/home/u/Downloads/BedrockOnLinux-2.3.1-x86_64.AppImage"
        with mock.patch.dict(os.environ, {"APPIMAGE": appimage}):
            holder = profile.spawn("bol", in_prefix=False, code=(
                "import fcntl\n"
                "import os\n"
                "import time\n"
                f"fd = os.open({str(profile.lock)!r}, os.O_CREAT | os.O_RDWR)\n"
                "fcntl.flock(fd, fcntl.LOCK_EX)\n"
                "time.sleep(60)\n"))
        deadline = time.monotonic() + 5
        while not prefix.profile_busy() and time.monotonic() < deadline:
            time.sleep(0.02)
        said = prefix.profile_session_problem(
            "start Minecraft", show_window=lambda: "no window")
        self.assertRegex(
            said, rf"\(PID {holder.pid}: BedrockOnLinux-2\.3\.1-x86_64"
                  rf"\.AppImage, started at \d\d:\d\d\)")
        self.assertIn(f"end it with 'kill {holder.pid}' in a terminal", said)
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
            "import subprocess\n"
            "import sys\n"
            "import time\n"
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


class LauncherDescriptionTests(unittest.TestCase):
    """What /proc tells of another launcher, read from a made-up /proc."""

    def _proc(self, root, pid, cmdline, environ=b"", comm="python3",
              ticks=360000):
        base = Path(root) / str(pid)
        base.mkdir(parents=True)
        (base / "cmdline").write_bytes(cmdline)
        (base / "environ").write_bytes(environ)
        # A command name with a space and a parenthesis of its own.
        fields = ["S", "1"] + ["0"] * 17 + [str(ticks)] + ["0"] * 10
        (base / "stat").write_text(f"{pid} ({comm}) {' '.join(fields)}\n")

    def test_the_command_and_start_time_of_a_packaged_launcher(self):
        with tempfile.TemporaryDirectory() as td:
            boot = int(time.time()) - 7200
            Path(td, "stat").write_text(f"cpu 1 2 3\nbtime {boot}\n")
            ticks = 3600 * os.sysconf("SC_CLK_TCK")
            self._proc(td, 5878, b"/usr/bin/python3\0-I\0"
                       b"/usr/bin/bedrockonlinux\0gui\0",
                       comm="python3 (x) y", ticks=ticks)
            when = time.localtime(boot + 3600)
            started = time.strftime(
                "started at %H:%M" if when[:3] == time.localtime()[:3]
                else "started on %Y-%m-%d at %H:%M", when)
            self.assertEqual(
                prefix._launcher_description(5878, proc=Path(td)),
                f"bedrockonlinux gui, {started}")

    def test_an_appimage_is_named_by_its_file(self):
        with tempfile.TemporaryDirectory() as td:
            self._proc(td, 42, b"/tmp/.mount_Bedroc/usr/bin/python3\0x\0",
                       environ=b"HOME=/h\0APPIMAGE=/h/BedrockOnLinux-2.3.1-"
                               b"x86_64.AppImage\0")
            # No /proc/stat here: no start time, the rest still said.
            self.assertEqual(prefix._launcher_description(42, proc=Path(td)),
                             "BedrockOnLinux-2.3.1-x86_64.AppImage")

    def test_a_process_gone_meanwhile_is_described_as_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(prefix._launcher_description(7, proc=Path(td)),
                             "")


class _Clock:
    """time.monotonic and time.sleep for a wait replayed in no time."""

    def __init__(self):
        self.now = 1000.0
        self.slept = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.slept += seconds


class Report431Tests(unittest.TestCase):
    """#431 (3.0.0), replayed against this launcher.

    PLAY of an installed build said "Other games are running: starting the
    installed 1.26.65.1 beside them.", waited for another profile "preparing
    the shared game files", and 90 seconds later gave up with "shared
    Minecraft files are in use by another BedrockOnLinux profile or are
    being updated." -- twice, with no game running. The shared files were
    held exclusively the whole time, by something that held no lock of
    this profile. In 3.0.0 only a launcher installing or preparing a game
    held them that way: another profile's, or a second launcher's (the
    report does not show which). Since 3.0.1 the launch says which
    process it is, where it was started from, and how to end it; and a
    session nothing is left of but Wine's leftovers is ended instead
    (OtherProfilesSessionTests).
    """

    APPIMAGE = "/home/u/Applications/BedrockOnLinux-3.0.0-x86_64.AppImage"
    GENERIC = ("shared Minecraft files are in use by another BedrockOnLinux "
               "profile or are being updated.")

    def _another_profiles_launcher(self, profile):
        """Another profile's launcher, its own lock and the shared files
        held exclusively, as an installation or a game being prepared
        holds them."""
        other = _other_profile(profile).parent.parent
        profile.shared.parent.mkdir(parents=True, exist_ok=True)
        with mock.patch.dict(os.environ, {"APPIMAGE": self.APPIMAGE}):
            holder = profile.spawn("bol", in_prefix=False, code=(
                "import fcntl\n"
                "import os\n"
                "import time\n"
                f"own = os.open({str(other / '.launch.lock')!r}, os.O_RDWR)\n"
                "fcntl.flock(own, fcntl.LOCK_EX)\n"
                f"fd = os.open({str(profile.shared)!r}, "
                "os.O_CREAT | os.O_RDWR)\n"
                "fcntl.flock(fd, fcntl.LOCK_EX)\n"
                "time.sleep(60)\n"))
        _wait_until(self, lambda: prefix.shared_assets_holder() == "update")
        return holder

    def test_play_names_what_holds_the_shared_files(self):
        profile = _Profile(self)
        holder = self._another_profiles_launcher(profile)
        # PLAY, with 1.26.65.1 installed: no longer "other games running".
        with mock.patch.object(gamesetup, "_game_root",
                               return_value=profile.tmp), \
                mock.patch.object(gamesetup, "use_game_dir") as use, \
                mock.patch.object(gamesetup, "do_setup") as setup, \
                mock.patch.object(gamesetup, "info") as said:
            gamesetup.setup_or_join(EDITION, "1.26.65.1")
        setup.assert_not_called()
        use.assert_called_once()
        told = said.call_args.args[0]
        self.assertNotIn("Other games are running", told)
        self.assertIn("Another profile is installing or preparing the "
                      "shared game files: starting the installed 1.26.65.1 "
                      "once it lets them go.", told)
        # The launch then waits its 90 seconds, replayed here at once.
        clock = _Clock()
        with mock.patch.object(prefix.time, "monotonic", clock.monotonic), \
                mock.patch.object(prefix.time, "sleep", clock.sleep), \
                mock.patch.object(prefix, "info") as waiting, \
                self.assertRaises(BolError) as raised:
            with prefix.launch_lock(join=True):
                self.fail("the shared files were held exclusively")
        self.assertGreaterEqual(clock.slept, prefix.SHARED_FILES_WAIT_S)
        waiting.assert_called_once_with(
            "Another profile is preparing the shared game files; waiting "
            "for it …")
        refusal = str(raised.exception)
        self.assertNotIn(self.GENERIC, refusal)
        self.assertRegex(
            refusal,
            r"^Cannot start Minecraft: shared Minecraft files are in use by "
            r"another BedrockOnLinux window or command "
            rf"\(PID {holder.pid}: BedrockOnLinux-3\.0\.0-x86_64\.AppImage, "
            r"started (at|on) [^)]*\), which is installing, updating or "
            r"playing Minecraft\. Wait for it to finish, or close it, then "
            r"try again\. If none of its windows is open, end it with "
            rf"'kill {holder.pid}' in a terminal\.$")
        # Nothing of another launcher is ever stopped from here.
        self.assertTrue(_alive(holder))
        # Once it lets them go, the same PLAY has them to itself.
        holder.kill()
        holder.wait()
        with mock.patch.object(prefix, "info") as waiting:
            with prefix.launch_lock(join=True) as locks:
                self.assertTrue(locks.sole)
        waiting.assert_not_called()

    def test_the_300_wait_ended_on_the_generic_refusal(self):
        # What the report showed, from the same hold: 3.0.0's probe and
        # message, kept here to show the replay is that sequence.
        profile = _Profile(self)
        self._another_profiles_launcher(profile)
        fd = os.open(profile.shared, os.O_RDWR)
        self.addCleanup(_close, fd)
        with self.assertRaises(BlockingIOError):
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # "games running"
        with self.assertRaises(BlockingIOError):
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)  # "waiting …"
        # This profile's own lock was free all along.
        with prefix.prefix_operation_lock("start Minecraft"):
            pass
