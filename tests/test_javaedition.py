"""Minecraft: Java Edition through Mojang's own launcher (#460).

What arrives from Mojang is checked before it runs, a bad copy is replaced by
the same PLAY, a session is followed past the bootstrap that starts it, and
none of it goes near Wine. Nothing here is downloaded or started: archives,
programs, /proc and the clock are the tests' own.
"""
# SPDX-License-Identifier: MIT

import ast
import errno
import gzip
import io
import os
import signal
import struct
import tarfile
import tempfile
import types
import unittest
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest import mock

from bol import games, javaedition, xodus
from bol.log import BolError
from bol.playguard import AlreadyRunning
from bol.util import DownloadFailed

MEMBER = "minecraft-launcher/minecraft-launcher"


def program(machine=62, body=b"code" * 500):
    """A small ELF64 program: header, one segment, two sections."""
    segments = 64
    start = segments + 56
    sections = start + len(body)
    head = (b"\x7fELF\x02\x01\x01" + bytes(9)
            + struct.pack("<HHIQQQIHHHHHH", 3, machine, 1, start, segments,
                          sections, 0, 64, 56, 1, 64, 2, 0))
    segment = struct.pack("<IIQQQQQQ", 1, 5, start, start, start,
                          len(body), len(body), 4096)
    return head + segment + body + bytes(128)


def archive(content=None, name=MEMBER, extra=()):
    """Mojang's archive, holding ``content``."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        folder = tarfile.TarInfo("minecraft-launcher")
        folder.type = tarfile.DIRTYPE
        tar.addfile(folder)
        for path, data in [(name, program() if content is None else content),
                           *extra]:
            item = tarfile.TarInfo(path)
            item.size = len(data)
            tar.addfile(item, io.BytesIO(data))
    return out.getvalue()


class _Isolated(unittest.TestCase):
    """A data folder of its own, on an x86-64 computer with no launcher."""

    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.tmp = Path(held.name)
        self.folder = self.tmp / "data" / "java-launcher"
        self.launcher = self.folder / "minecraft-launcher"
        self.loader = self.tmp / "ld-linux-x86-64.so.2"
        self.loader.touch()
        self.answers = []       # what Mojang's server sends, in turn
        self.asked = []
        for patcher in (
                mock.patch.object(javaedition, "FOLDER", self.folder),
                mock.patch.object(javaedition, "LAUNCHER", self.launcher),
                mock.patch.object(javaedition, "LOG",
                                  self.tmp / "logs" / "java-launcher.log"),
                mock.patch.object(javaedition, "LOADER", self.loader),
                mock.patch.object(javaedition, "FLATPAK_COMMANDS",
                                  (self.tmp / "system", self.tmp / "user")),
                mock.patch.object(javaedition, "in_flatpak",
                                  return_value=False),
                mock.patch.object(javaedition.shutil, "which",
                                  return_value=None),
                mock.patch.object(javaedition.hostarch, "machine",
                                  return_value="x86_64"),
                mock.patch.object(javaedition, "download", self.download)):
            patcher.start()
            self.addCleanup(patcher.stop)
        # system_launcher's default was bound when it was defined.
        which = mock.patch.object(javaedition.system_launcher, "__defaults__",
                                  (lambda _name: self.command,))
        self.command = None
        which.start()
        self.addCleanup(which.stop)

    def download(self, url, dest, *_args, **_kwargs):
        self.asked.append(url)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(answer)

    def keep(self, content):
        self.folder.mkdir(parents=True, exist_ok=True)
        self.launcher.write_bytes(content)
        self.launcher.chmod(0o755)


class ProgramCheckTests(_Isolated):

    def damage(self, content):
        path = self.tmp / "checked"
        path.write_bytes(content)
        return javaedition._damage(path)

    def test_a_whole_program_is_accepted(self):
        self.assertIsNone(self.damage(program()))

    def test_a_program_cut_short_anywhere_is_not(self):
        whole = program()
        for size in (0, 3, 40, 64, 100, 121, len(whole) // 2,
                     len(whole) - 1):
            with self.subTest(size=size):
                self.assertIsNotNone(self.damage(whole[:size]))

    def test_another_kind_of_file_is_not(self):
        self.assertIn("not a Linux program",
                      self.damage(b"<!DOCTYPE html>" + b" " * 4096))
        self.assertIn("not an x86-64 program", self.damage(program(183)))
        self.assertIsNotNone(javaedition._damage(self.tmp / "absent"))


class FetchTests(_Isolated):

    def test_the_program_is_taken_out_of_mojangs_archive(self):
        self.answers = [archive()]
        self.assertEqual(javaedition.fetch(), self.launcher)
        self.assertEqual(self.launcher.read_bytes(), program())
        self.assertTrue(os.access(self.launcher, os.X_OK))
        self.assertEqual(self.asked, [
            "https://launcher.mojang.com/download/Minecraft.tar.gz"])
        # The archive is not kept, nor is anything half written.
        self.assertEqual(self.names(), ["minecraft-launcher"])

    def test_a_first_fetch_finds_nothing_damaged(self):
        """The lock was once taken on the program's own file, which made an
        empty one that was then called damaged."""
        self.answers = [archive()]
        with mock.patch.object(javaedition, "warn") as warned:
            javaedition.fetch()
        warned.assert_not_called()

    def names(self):
        return sorted(path.name for path in self.folder.iterdir()
                      if not path.name.endswith(".lock"))

    def test_a_sound_copy_is_not_fetched_again(self):
        self.keep(program(body=b"updated itself" * 90))
        javaedition.fetch()
        self.assertEqual(self.asked, [])
        self.answers = [archive()]
        javaedition.fetch(again=True)
        self.assertEqual(self.launcher.read_bytes(), program())

    def test_a_damaged_copy_is_replaced(self):
        for damaged in (b"", program()[:900], b"<html>"):
            with self.subTest(size=len(damaged)):
                self.keep(damaged)
                self.assertFalse(javaedition.installed())
                self.answers = [archive()]
                javaedition.fetch()
                self.assertEqual(self.launcher.read_bytes(), program())
                self.assertTrue(javaedition.installed())

    def test_a_bad_answer_is_asked_for_once_more(self):
        whole = archive()
        checksum = bytearray(whole)
        checksum[-6] ^= 0xFF        # gzip's CRC of what it holds
        for bad in (whole[:len(whole) // 2], bytes(checksum), b"<html>",
                    archive(program()[:900]), archive(program(183)),
                    archive(name="other/minecraft-launcher"),
                    gzip.compress(b"not a tar")):
            with self.subTest(size=len(bad)):
                self.keep(b"broken")
                self.asked.clear()
                self.answers = [bad, whole]
                javaedition.fetch()
                self.assertEqual(len(self.asked), 2)
                self.assertEqual(self.launcher.read_bytes(), program())
                self.assertEqual(self.names(), ["minecraft-launcher"])

    def test_two_bad_answers_leave_the_copy_that_was_there(self):
        self.keep(program(body=b"old" * 700))
        self.answers = [b"<html>", b"<html>"]
        with self.assertRaises(BolError) as raised:
            javaedition.fetch(again=True)
        self.assertEqual(str(raised.exception),
                         "What launcher.mojang.com sent is not Mojang's "
                         "launcher. Try again later.")
        self.assertEqual(self.launcher.read_bytes(),
                         program(body=b"old" * 700))
        self.assertEqual(self.names(), ["minecraft-launcher"])

    def test_nothing_else_in_the_archive_is_written(self):
        self.answers = [archive(extra=[("../../escaped", b"x"),
                                       ("minecraft-launcher/more", b"x")])]
        javaedition.fetch()
        self.assertEqual(self.names(), ["minecraft-launcher"])
        self.assertEqual(list(self.tmp.rglob("escaped")), [])


class WhichLauncherTests(_Isolated):

    def test_one_installed_on_the_computer_is_used_as_it_is(self):
        self.command = "/usr/bin/minecraft-launcher"
        self.assertEqual(javaedition.setup(), Path(self.command))
        self.assertEqual(self.asked, [])
        self.assertFalse(self.folder.exists())

    def test_mojangs_flatpak_counts(self):
        command = self.tmp / "user" / "com.mojang.Minecraft"
        command.parent.mkdir()
        command.write_text("#!/bin/sh\n")
        command.chmod(0o755)
        self.assertEqual(javaedition.setup(), command)
        # From inside a sandbox it cannot be started.
        with mock.patch.object(javaedition, "in_flatpak", return_value=True):
            self.assertIsNone(javaedition.system_launcher())

    def test_without_one_mojangs_is_fetched_once(self):
        self.answers = [archive()]
        self.assertFalse(javaedition.installed())
        self.assertEqual(javaedition.setup(), self.launcher)
        self.assertEqual(javaedition.setup(), self.launcher)
        self.assertEqual(len(self.asked), 1)

    def test_an_arm_computer_is_told_there_is_none_for_it(self):
        with mock.patch.object(javaedition.hostarch, "machine",
                               return_value="aarch64"):
            self.assertIn("x86-64 computers only, and this one is aarch64",
                          javaedition.problem())
            with self.assertRaises(BolError):
                javaedition.setup()
            self.assertIn("not available", javaedition.summary())
            # Unless a package for it made one work.
            self.command = "/usr/bin/minecraft-launcher"
            self.assertIsNone(javaedition.problem())
        self.assertEqual(self.asked, [])

    def test_a_system_without_the_usual_loader_is_told_what_to_install(self):
        """NixOS, Guix and musl distributions: the program cannot start."""
        self.loader.unlink()
        why = javaedition.problem()
        self.assertIn("ld-linux-x86-64.so.2", why)
        self.assertIn("com.mojang.Minecraft", why)
        with self.assertRaises(BolError):
            javaedition.setup()
        self.assertEqual(self.asked, [])

    def test_offline_says_so_in_plain_words(self):
        import socket  # noqa: PLC0415
        import urllib.error  # noqa: PLC0415
        self.answers = [DownloadFailed(
            "download failed", True, str(urllib.error.URLError(
                socket.gaierror(socket.EAI_AGAIN, "Temporary failure in "
                                                  "name resolution"))))]
        with self.assertRaises(BolError) as raised:
            javaedition.setup()
        said = str(raised.exception)
        self.assertIn("Mojang's launcher", said)
        self.assertIn("offline", said)
        self.assertNotIn("urlopen", said)
        self.assertEqual(len(self.asked), 1)


class ProcessTests(_Isolated):

    def process(self, pid, command, environ=b"BOL_JAVA_EDITION=1"):
        folder = self.tmp / "proc" / str(pid)
        folder.mkdir(parents=True)
        (folder / "cmdline").write_bytes(b"\0".join(command) + b"\0")
        (folder / "environ").write_bytes(b"HOME=/home/a\0" + environ + b"\0")

    def test_a_session_is_the_launcher_and_the_game_it_started(self):
        self.process(100, [b"/home/a/minecraft-launcher"])
        self.process(140, [b"/home/a/.minecraft/launcher/minecraft-launcher",
                           b"--type=gpu-process"])
        self.process(200, [b"/home/a/.minecraft/runtime/bin/java", b"-Xmx2G"])
        # A browser Mojang's launcher opened, a game started some other way,
        # and one whose launcher was marked with another value.
        self.process(210, [b"/usr/lib/firefox/firefox"])
        self.process(220, [b"/usr/bin/java"], b"OTHER=1")
        self.process(230, [b"/usr/bin/java"], b"BOL_JAVA_EDITION=10")
        (self.tmp / "proc" / "self").mkdir()
        self.assertEqual(javaedition.running(self.tmp / "proc"),
                         [100, 140, 200])

    def test_nothing_is_found_where_there_is_no_proc(self):
        self.assertEqual(javaedition.running(self.tmp / "none"), [])

    def test_stop_asks_first_and_ends_what_stays(self):
        alive, sent, now = {10, 11}, [], [0.0]

        def kill(pid, signum):
            sent.append((pid, signum))
            if pid == 10 or signum != signal.SIGTERM:
                alive.discard(pid)

        def sleep(seconds):
            now[0] += seconds

        forced = getattr(signal, "SIGKILL", None)
        if forced is None:
            self.skipTest("no SIGKILL here")
        self.assertEqual(javaedition.stop(lambda: sorted(alive), kill, sleep,
                                          lambda: now[0]), 2)
        self.assertEqual(sent, [(10, signal.SIGTERM), (11, signal.SIGTERM),
                                (11, forced)])
        self.assertAlmostEqual(now[0], javaedition.STOP_GRACE_S, delta=0.5)

    def test_it_starts_outside_this_launchers_environment(self):
        with mock.patch.dict(os.environ, {
                "SSL_CERT_FILE": "/tmp/.mount_Bed/cacert.pem",
                "REQUESTS_CA_BUNDLE": "/tmp/.mount_Bed/cacert.pem",
                "LANG": "fr_FR.UTF-8"}):
            env = javaedition._environment()
        self.assertNotIn("SSL_CERT_FILE", env)
        self.assertNotIn("REQUESTS_CA_BUNDLE", env)
        self.assertEqual(env["LANG"], "fr_FR.UTF-8")
        self.assertEqual(env["BOL_JAVA_EDITION"], "1")

    def test_its_windows_are_not_drawn_by_the_graphics_card(self):
        # Its sign-in window opened empty and went away (#601).
        self.assertEqual(javaedition._command("/x/minecraft-launcher"),
                         ["/x/minecraft-launcher", "--disable-gpu"])

    def test_flatpak_keeps_the_game_in_the_applications_folder(self):
        with mock.patch.object(javaedition, "in_flatpak", return_value=True), \
                mock.patch.dict(os.environ, {
                    "XDG_DATA_HOME": "/home/a/.var/app/org.example/data"}):
            command = javaedition._command("/x/minecraft-launcher")
        self.assertEqual(command[1:3], ["--disable-gpu", "--workDir"])
        self.assertEqual(Path(command[3]),
                         Path("/home/a/.var/app/org.example/.minecraft"))


class _Bootstrap:
    """Mojang's bootstrap: ends with ``code`` at ``ends`` on the clock."""

    def __init__(self, world, code=0, ends=1.0, said=""):
        self.world, self.code, self.ends = world, code, ends
        self.said = said
        self.terminated = False

    def poll(self):
        return self.code if self.world.now >= self.ends else None

    def terminate(self):
        self.terminated = True
        self.ends = self.world.now


class SessionTests(_Isolated):
    """play(), on a clock and a list of processes of its own."""

    def setUp(self):
        super().setUp()
        self.now = 0.0
        self.closes_at = 0.0    # when the last process of the session is gone
        self.starts = []
        self.bootstraps = []
        self.fronted = []
        for patcher in (
                mock.patch.object(javaedition, "_start", self.start),
                mock.patch.object(javaedition, "_bring_forward",
                                  self.fronted.append)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def start(self, path):
        self.starts.append(Path(path))
        boot = self.bootstraps.pop(0)
        boot.ends += self.now
        javaedition.LOG.parent.mkdir(parents=True, exist_ok=True)
        javaedition.LOG.write_text(boot.said)
        return boot

    def find(self):
        return [500] if self.now < self.closes_at else []

    def sleep(self, seconds):
        self.now += seconds

    def play(self, **options):
        return javaedition.play(find=self.find, sleep=self.sleep,
                                clock=lambda: self.now, **options)

    def test_play_lasts_as_long_as_the_game_not_the_bootstrap(self):
        self.keep(program())
        self.bootstraps = [_Bootstrap(self, ends=2.0)]
        opened = []

        def start(path):
            self.closes_at = 600.0
            return self.start(path)

        with mock.patch.object(javaedition, "_start", start):
            self.play(on_started=lambda: opened.append(self.now))
        self.assertGreaterEqual(self.now, 600.0)
        self.assertEqual(len(opened), 1)
        self.assertLess(opened[0], 10.0)

    def test_a_kept_copy_that_dies_at_once_is_fetched_again(self):
        self.keep(program(body=b"gone bad" * 300))
        self.answers = [archive()]
        self.bootstraps = [_Bootstrap(self, code=139, ends=0.5),
                           _Bootstrap(self, code=0, ends=20.0)]
        opened = []
        self.play(on_started=lambda: opened.append(True))
        self.assertEqual(self.starts, [self.launcher] * 2)
        self.assertEqual(self.launcher.read_bytes(), program())
        self.assertEqual(opened, [True])

    def test_a_copy_just_fetched_that_dies_is_an_error(self):
        self.answers = [archive()]
        self.bootstraps = [_Bootstrap(self, code=1, ends=0.5,
                                      said="Gtk: cannot open display\n")]
        with self.assertRaises(BolError) as raised:
            self.play()
        self.assertIn("closed as soon as it started (code 1)",
                      str(raised.exception))
        self.assertIn("cannot open display", str(raised.exception))
        self.assertEqual(len(self.asked), 1)

    def test_the_computers_own_launcher_is_never_replaced(self):
        self.command = "/usr/bin/minecraft-launcher"
        self.bootstraps = [_Bootstrap(self, code=1, ends=0.5)]
        with self.assertRaises(BolError):
            self.play()
        self.assertEqual(self.asked, [])

    def test_a_missing_library_is_named(self):
        self.keep(program())
        self.bootstraps = [_Bootstrap(
            self, code=127, ends=0.2,
            said="minecraft-launcher: error while loading shared libraries: "
                 "libgtk-3.so.0: cannot open shared object file: No such "
                 "file or directory\n")]
        with self.assertRaises(BolError) as raised:
            self.play()
        self.assertIn("Mojang's launcher needs libgtk-3.so.0",
                      str(raised.exception))
        self.assertEqual(self.asked, [])    # a new copy would need it too

    def test_a_launcher_the_player_closed_is_no_error(self):
        self.keep(program())
        self.bootstraps = [_Bootstrap(self, code=1, ends=300.0)]
        self.play()
        self.assertEqual(len(self.starts), 1)

    def test_kill_closes_it_and_ends_the_session(self):
        self.keep(program())
        boot = _Bootstrap(self, code=-15, ends=1e6)
        self.bootstraps = [boot]
        stops = []

        def stop(find, **_kwargs):
            stops.append(self.now)
            self.closes_at = self.now

        with mock.patch.object(javaedition, "stop", stop):
            self.play(stopped=lambda: self.now > 30.0)
        self.assertEqual(len(stops), 1)
        self.assertTrue(boot.terminated)
        self.assertLess(self.now, 40.0)

    def test_kill_during_the_download_starts_nothing(self):
        self.answers = [archive()]
        self.play(stopped=lambda: True)
        self.assertEqual(self.starts, [])

    def test_one_already_running_is_brought_forward(self):
        self.closes_at = 50.0
        with self.assertRaises(AlreadyRunning):
            self.play()
        self.assertEqual(self.fronted, [[500]])
        # The window that asks to follow it does, until it is closed.
        opened = []
        self.play(attach=True, on_started=lambda: opened.append(self.now))
        self.assertEqual(self.starts, [])
        self.assertEqual(opened, [0.0])
        self.assertGreaterEqual(self.now, 50.0)


class StartTests(_Isolated):
    """The one place a program is started."""

    @contextmanager
    def refused(self, code):
        with mock.patch.object(javaedition.subprocess, "Popen",
                               side_effect=OSError(code, "refused")):
            yield

    def test_a_drive_that_runs_no_programs_is_named(self):
        self.keep(program())
        mode = types.SimpleNamespace(st_mode=0o100755)
        with self.refused(errno.EACCES), \
                mock.patch.object(javaedition.os, "stat", return_value=mode), \
                self.assertRaises(BolError) as raised:
            javaedition._start(self.launcher)
        self.assertIn(f"{self.folder} is on a drive that lets no program "
                      "run", str(raised.exception))

    def test_no_loader_is_said_as_such(self):
        self.keep(program())
        with self.refused(errno.ENOENT), \
                self.assertRaises(BolError) as raised:
            javaedition._start(self.launcher)
        self.assertIn("needs", str(raised.exception))
        self.assertIn("ld-linux-x86-64.so.2", str(raised.exception))

    def test_it_is_started_apart_from_this_launcher(self):
        with mock.patch.object(javaedition.subprocess, "Popen") as popen:
            javaedition._start(self.launcher)
        self.assertEqual(popen.call_args.args[0],
                         javaedition._command(self.launcher))
        self.assertTrue(popen.call_args.kwargs["start_new_session"])
        self.assertEqual(popen.call_args.kwargs["env"]["BOL_JAVA_EDITION"],
                         "1")


class EditionModelTests(_Isolated):

    def setUp(self):
        super().setUp()
        self.settings = {}
        stack = ExitStack()
        self.addCleanup(stack.close)
        for module in ("bol.util", "bol.games"):
            stack.enter_context(mock.patch(
                f"{module}.load_settings", lambda: dict(self.settings)))
            stack.enter_context(mock.patch(
                f"{module}.save_settings", self.save))

    def save(self, settings):
        self.settings = dict(settings)

    def test_it_is_listed_with_the_other_games(self):
        for beta in (True, False):
            ids = [entry["id"] for entry in games.list_editions(beta)]
            self.assertEqual(ids[ids.index("java") - 1],
                             "preview" if beta else "release")
        self.assertEqual(games.edition("java")["name"],
                         "Minecraft: Java Edition")
        self.assertIsNone(games.edition("bogus"))
        # The Store's list, which downloads are read from, does not know it.
        self.assertIsNone(xodus.edition("java"))
        self.assertFalse(games.is_bedrock(games.edition("java")))

    def test_it_has_one_entry_and_nothing_is_read_for_it(self):
        with mock.patch.object(xodus, "_fetch_with_fallback") as index:
            entry, = games.list_versions("java")
            self.assertFalse(entry["installed"])
            self.command = "/usr/bin/minecraft-launcher"
            entry, = games.list_versions("java")
        index.assert_not_called()
        self.assertTrue(entry["installed"])
        self.assertEqual(entry["version"], "current")
        self.assertEqual(games.version_label(games.edition("java"),
                                             "current"), "Java Edition")

    def test_choosing_it_leaves_the_bedrock_build_alone(self):
        self.settings = {"mc_edition": "release", "mc_version": "1.26.65.1",
                         "game_dir": "/games/release/1.26.65.1"}
        javaedition.choose()
        self.assertTrue(javaedition.chosen(self.settings))
        self.assertEqual(self.settings["game_dir"],
                         "/games/release/1.26.65.1")
        self.assertEqual(self.settings["mc_version"], "1.26.65.1")

    def test_choosing_a_bedrock_copy_ends_the_choice(self):
        self.settings = {"mc_edition": "java"}
        copy = self.tmp / "my copy"
        copy.mkdir()
        (copy / "Minecraft.Windows.exe").write_bytes(b"MZ")
        games.use_game_dir(copy)
        self.assertFalse(javaedition.chosen(self.settings))
        self.assertTrue(self.settings["game_dir"])

    def test_a_fresh_install_still_starts_on_bedrock(self):
        edition, _version = games._auto_selection({"mc_edition": "java"})
        self.assertEqual(edition["id"], "release")

    def test_it_never_goes_near_wine(self):
        """Not one import of what prepares or runs a Windows game."""
        source = Path(javaedition.__file__).read_text(encoding="utf-8")
        found = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.ImportFrom) and node.level:
                found.update([node.module] if node.module
                             else [name.name for name in node.names])
        self.assertEqual(found, {"config", "hostarch", "i18n", "log",
                                 "playguard", "steamlaunch", "util", "x11"})


if __name__ == "__main__":
    unittest.main()
