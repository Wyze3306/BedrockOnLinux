"""One update path per install kind: checked, started once, reversible."""
# SPDX-License-Identifier: MIT

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bol import rollback, update


def _pyz(marker=b"new"):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("__main__.py", marker)
    return b"#!/usr/bin/env python3\n" + buffer.getvalue()


def _release(name, data, signed=True, version="3.0.1"):
    asset = {"name": name,
             "browser_download_url": "https://example.invalid/" + name}
    if signed:
        asset["sha256"] = hashlib.sha256(data).hexdigest()
    return {"version": version, "tag": "v" + version,
            "url": "https://example.invalid/v" + version, "assets": [asset]}


class PlanTests(unittest.TestCase):
    def test_every_install_kind_has_exactly_one_plan(self):
        self.assertEqual(
            {kind: plan.how for kind, plan in update.PLANS.items()},
            {"appimage": "swap", "file": "swap", "deb": "package",
             "rpm": "package", "flatpak": "handoff", "nix": "handoff",
             "git": "handoff", "system": "handoff"})

    def _kind(self, self_path, package, environ=None, flatpak=False):
        with mock.patch.dict(update.os.environ, environ or {}, clear=True), \
                mock.patch.object(update, "is_flatpak",
                                  return_value=flatpak), \
                mock.patch.object(update, "_self_path",
                                  return_value=Path(self_path)), \
                mock.patch.object(update, "_package_dir",
                                  return_value=Path(package)), \
                mock.patch.object(update, "package_format",
                                  return_value=None):
            return update.update_kind()

    def test_a_nix_store_path_is_left_to_nix(self):
        store = "/nix/store/abc-bedrock-on-linux-3.0.0"
        self.assertEqual(self._kind(
            store + "/bin/bedrock-on-linux",
            store + "/lib/python3.14/site-packages/bol"), "nix")

    def test_a_flatpak_is_left_to_flatpak(self):
        self.assertEqual(self._kind("/app/bin/bedrock-on-linux",
                                    "/app/lib/bol", flatpak=True), "flatpak")

    def test_handoffs_name_the_tool_that_updates_them(self):
        rel = _release("x.flatpak", b"", version="3.0.1")
        for kind, word in (("nix", "nix flake update"), ("git", "git pull"),
                           ("flatpak", "flatpak install"),
                           ("system", "package manager")):
            with mock.patch.object(update, "update_kind",
                                   return_value=kind), \
                    mock.patch.object(update, "is_flatpak",
                                      return_value=kind == "flatpak"), \
                    mock.patch.object(update, "download") as download:
                state, message = update.self_update(rel)
            self.assertIn(state, ("system", "git"))
            self.assertIn(word, message)
            download.assert_not_called()


class SwapTests(unittest.TestCase):
    """The .pyz and the AppImage share one swap."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.dir = Path(holder.name)
        self.target = self.dir / "bedrock-on-linux.pyz"
        self.target.write_bytes(_pyz(b"old"))
        self.target.chmod(0o755)
        self.old = self.target.read_bytes()
        self.new = _pyz(b"new")
        self.name = "BedrockOnLinux-3.0.1.pyz"
        self.probe = mock.Mock(return_value=SimpleNamespace(
            returncode=0, stdout="BedrockOnLinux 3.0.1\n", stderr=""))

    def _update(self, rel, served=None, kind="file", delta=None):
        served = self.new if served is None else served

        def fetch(url, dest, label=None, progress=None):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(served)

        environ = {"APPIMAGE": str(self.target)} if kind == "appimage" else {}
        with mock.patch.object(update, "CACHE", self.dir / "cache"), \
                mock.patch.object(update, "update_kind", return_value=kind), \
                mock.patch.object(update, "_self_path",
                                  return_value=self.target), \
                mock.patch.dict(update.os.environ, environ), \
                mock.patch.object(rollback, "DATA", self.dir / "data"), \
                mock.patch.object(update, "_appimage_delta",
                                  return_value=delta), \
                mock.patch.object(update.subprocess, "run", self.probe), \
                mock.patch.object(update, "download",
                                  side_effect=fetch) as download:
            result = update.self_update(rel)
        self.downloads = download.call_count
        return result

    def _install(self, launchers=()):
        with mock.patch.object(rollback, "DATA", self.dir / "data"):
            return update.install_waiting(self.target,
                                          launchers=lambda _dest: launchers)

    def _files(self):
        return sorted(p.name for p in self.dir.iterdir() if p.is_file())

    def test_a_checked_file_that_starts_replaces_the_old_one(self):
        state, _ = self._update(_release(self.name, self.new))
        self.assertEqual(state, "ok")
        # Run once before the swap, as itself, marked as a probe.
        argv = self.probe.call_args.args[0]
        self.assertEqual(argv[-1], "--version")
        self.assertEqual(
            self.probe.call_args.kwargs["env"][rollback.PROBE_ENV], "1")
        # In its place once no launcher runs from the file any more.
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual(self._install(), "3.0.1")
        self.assertEqual(self.target.read_bytes(), self.new)
        self.assertEqual(self._files(), [
            ".bedrock-on-linux.pyz.previous", "bedrock-on-linux.pyz"])

    def test_the_previous_file_is_kept_and_the_rollback_armed(self):
        self._update(_release(self.name, self.new))
        self._install()
        self.assertEqual(rollback.backup_path(self.target).read_bytes(),
                         self.old)
        with mock.patch.object(rollback, "DATA", self.dir / "data"):
            marker = rollback._read(rollback.marker_path())
        self.assertEqual((marker["from"], marker["to"]),
                         (update.VERSION, "3.0.1"))
        self.assertEqual(marker["target"], str(self.target.resolve()))

    def _window_pyz(self, late, filler=b""):
        """A .pyz with one module read at start and one read later, as a
        window reads its pages and the end of a game."""
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            if filler:
                archive.writestr("aaa_filler.py", b"# " + filler + b"\n")
            archive.writestr("bol_window_first.py", "VALUE = 1\n")
            archive.writestr("bol_window_late.py", f"VALUE = {late!r}\n")
        return b"#!/usr/bin/env python3\n" + buffer.getvalue()

    def _run_from_target(self):
        """This process runs from the .pyz, as the window that updates
        itself does, and has read its first module out of it."""
        import importlib
        import zipimport
        entry = str(self.target)
        sys.path.insert(0, entry)

        def forget():
            if entry in sys.path:
                sys.path.remove(entry)
            sys.path_importer_cache.pop(entry, None)
            zipimport._zip_directory_cache.pop(entry, None)
            for name in ("bol_window_first", "bol_window_late"):
                sys.modules.pop(name, None)
        self.addCleanup(forget)
        importlib.import_module("bol_window_first")

    def test_the_window_that_updated_itself_keeps_reading_its_pyz(self):
        """Told "Restart now?" No, the window that had just installed the
        update read its next module out of the new file at the old offsets:
        "bad local file header", or "SyntaxError: invalid non-printable
        character U+0003"."""
        import importlib
        self.target.write_bytes(self._window_pyz("old late import"))
        self.old = self.target.read_bytes()
        self.new = self._window_pyz("new late import", b"x" * 20000)
        self._run_from_target()

        with mock.patch.object(update, "_other_launchers", return_value=[]):
            state, message = self._update(_release(self.name, self.new))

        self.assertEqual((state, message),
                         ("ok", "Updated to v3.0.1 — restart to use it."))
        late = importlib.import_module("bol_window_late")
        self.assertEqual(late.VALUE, "old late import")
        self.assertEqual(self.target.read_bytes(), self.old)
        # It leaves: the update takes the file's place.
        self.assertEqual(self._install(), "3.0.1")
        self.assertEqual(self.target.read_bytes(), self.new)

    def test_the_update_waits_for_every_launcher_running_from_the_pyz(self):
        self._update(_release(self.name, self.new))
        self.assertIsNone(self._install(launchers=[4242]))
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual(self._files(), [
            ".bedrock-on-linux.pyz.next", ".bedrock-on-linux.pyz.next.json",
            "bedrock-on-linux.pyz"])
        # The last one leaves.
        self.assertEqual(self._install(), "3.0.1")
        self.assertEqual(self.target.read_bytes(), self.new)
        # Nothing waits any more: the next exit leaves the file alone.
        self.assertIsNone(self._install())
        self.assertEqual(self.target.read_bytes(), self.new)

    def test_an_update_already_waiting_is_not_downloaded_again(self):
        rel = _release(self.name, self.new)
        self._update(rel)
        state, message = self._update(rel)
        self.assertEqual((state, self.downloads), ("ok", 0))
        self.assertEqual(message, "Updated to v3.0.1 — restart to use it.")

    def test_an_update_for_a_file_replaced_since_is_thrown_away(self):
        """The player put another launcher there in the meantime: the
        update was checked against the file it replaced, not this one."""
        self._update(_release(self.name, self.new))
        by_hand = _pyz(b"put there by hand")
        self.target.unlink()
        self.target.write_bytes(by_hand)
        self.assertIsNone(self._install())
        self.assertEqual(self.target.read_bytes(), by_hand)
        self.assertEqual(self._files(), ["bedrock-on-linux.pyz"])

    def test_a_read_only_pyz_gets_its_update_with_its_mode(self):
        """update_kind() calls a .pyz this account may not write a .pyz
        still: the update is renamed over it, in a folder it may write in."""
        self.target.chmod(0o555)
        state, _ = self._update(_release(self.name, self.new))
        self.assertEqual(state, "ok")
        self.assertEqual(self._install(), "3.0.1")
        self.assertEqual(self.target.read_bytes(), self.new)
        self.assertEqual(self.target.stat().st_mode & 0o7777, 0o555)

    @unittest.skipIf(os.geteuid() == 0, "root may write in any folder")
    def test_a_folder_locked_since_keeps_the_update_waiting(self):
        self._update(_release(self.name, self.new))
        self.dir.chmod(0o555)
        self.addCleanup(self.dir.chmod, 0o755)
        self.assertIsNone(self._install())
        self.assertEqual(self.target.read_bytes(), self.old)
        self.dir.chmod(0o755)
        self.assertEqual(self._install(), "3.0.1")
        self.assertEqual(self.target.read_bytes(), self.new)

    def test_a_file_that_does_not_start_here_is_never_swapped_in(self):
        self.probe.return_value = SimpleNamespace(
            returncode=1, stdout="",
            stderr="ImportError: libQt6Core.so.6: cannot open\n")
        state, message = self._update(_release(self.name, self.new))
        self.assertEqual(state, "error")
        self.assertIn("libQt6Core", message)
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual([p.name for p in self.dir.iterdir()
                          if p.is_file()], [self.target.name])

    def test_a_file_reporting_another_version_is_not_swapped_in(self):
        self.probe.return_value = SimpleNamespace(
            returncode=0, stdout="BedrockOnLinux 2.0.0\n", stderr="")
        state, _ = self._update(_release(self.name, self.new))
        self.assertEqual(state, "error")
        self.assertEqual(self.target.read_bytes(), self.old)

    def _launcher_pyz(self, late, filler=b""):
        """A .pyz that imports one module at start and one more once told
        to, as the launcher does with most of its modules."""
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            if filler:
                archive.writestr("aaa_filler.py", b"# " + filler + b"\n")
            archive.writestr("__main__.py", (
                "import sys\n"
                "import first\n"
                "print('ready', flush=True)\n"
                "sys.stdin.readline()\n"
                "import late\n"
                "print(late.VALUE, flush=True)\n"))
            archive.writestr("first.py", "VALUE = 1\n")
            archive.writestr("late.py", f"VALUE = {late!r}\n")
        return b"#!/usr/bin/env python3\n" + buffer.getvalue()

    def test_a_pyz_another_launcher_runs_from_is_not_replaced(self):
        """zipimport reads a module out of the .pyz by its path, at the
        offsets it read at start: the new file renamed over the old one
        broke the next import of a launcher running from it."""
        self.target.write_bytes(self._launcher_pyz("old late import"))
        self.old = self.target.read_bytes()
        self.new = self._launcher_pyz("new late import", b"x" * 20000)
        other = subprocess.Popen(
            [sys.executable, str(self.target)], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        self.assertEqual(other.stdout.readline().strip(), "ready")

        state, message = self._update(_release(self.name, self.new))
        out, err = other.communicate("\n", timeout=30)

        self.assertEqual((other.returncode, out.strip(), err), (
            0, "old late import", ""))
        self.assertEqual(state, "error")
        self.assertTrue(message.startswith(
            "v3.0.1 was not installed: another BedrockOnLinux is running "
            f"(PID {other.pid}"), message)
        self.assertIn(f"kill {other.pid}", message)
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual(self.downloads, 0)

    def test_a_launcher_started_during_the_download_keeps_the_old_pyz(self):
        launchers = mock.Mock(side_effect=[[], [4242]])
        with mock.patch.object(update, "_other_launchers", launchers):
            state, message = self._update(_release(self.name, self.new))
        self.assertEqual(state, "error")
        self.assertIn("another BedrockOnLinux is running (PID 4242", message)
        self.assertEqual(self.downloads, 1)
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual([p.name for p in self.dir.iterdir()
                          if p.is_file()], [self.target.name])
        self.assertEqual(launchers.call_args.args, (self.target,))

    def test_an_appimage_is_replaced_whoever_runs_it(self):
        # A running AppImage reads from its own mount, which keeps the old
        # file open: the swap never asked who runs it, and does not now.
        with mock.patch.object(update, "_other_launchers",
                               return_value=[4242]) as launchers:
            state, _ = self._update(_release(
                "BedrockOnLinux-3.0.1-x86_64.AppImage", self.new),
                kind="appimage")
        self.assertEqual(state, "ok")
        launchers.assert_not_called()
        # At once, then: nothing waits beside it for a later exit.
        self.assertEqual(self.target.read_bytes(), self.new)
        self.assertFalse(os.path.lexists(rollback.next_path(self.target)))

    def test_a_folder_that_cannot_be_written_is_said_before_downloading(self):
        """The download started, then failed on "could not be saved: this
        account may not write in <folder>/.<name>.3.0.1.new.part"."""
        with mock.patch.object(update.os, "access",
                               lambda path, mode: Path(path) != self.dir):
            state, message = self._update(
                _release("BedrockOnLinux-3.0.1-x86_64.AppImage", self.new),
                kind="appimage")
        self.assertEqual(state, "error")
        self.assertEqual(
            message,
            f"The update cannot replace {self.target}: this account may not "
            f"write in {self.dir}. Move the AppImage to a folder of yours, "
            "your home folder say, then update again; or download v3.0.1 "
            "from https://example.invalid/v3.0.1.")
        self.assertEqual(self.downloads, 0)
        self.assertEqual(self.target.read_bytes(), self.old)

    def test_a_download_that_does_not_finish_is_said_in_a_sentence(self):
        """It was "Download failed after 5 attempts: <url>", then
        "IncompleteRead(0 bytes read, 133360 more expected)"."""
        from bol import util
        rel = _release(self.name, self.new)
        for failure, said in (
                (util.DownloadFailed(
                    "Download failed after 5 attempts: https://x\n"
                    "IncompleteRead(0 bytes read, 1 more expected)", True,
                    "IncompleteRead(0 bytes read, 1 more expected)"),
                 "v3.0.1 could not be downloaded: the connection kept "
                 f"dropping. v{update.VERSION} is kept; update again later, "
                 "and the download goes on from where it stopped."),
                (util.DownloadFailed(
                    "Download failed: https://x\nHTTP Error 403: Forbidden",
                    False, "HTTP Error 403: Forbidden"),
                 "v3.0.1 could not be downloaded: the server answered "
                 f"“HTTP Error 403: Forbidden”. v{update.VERSION} is kept; "
                 "update again later, or download it from "
                 "https://example.invalid/v3.0.1.")):
            with self.subTest(said), mock.patch.object(
                    update, "download", side_effect=failure):
                with mock.patch.object(update, "CACHE", self.dir / "cache"), \
                        mock.patch.object(update, "update_kind",
                                          return_value="file"), \
                        mock.patch.object(update, "_self_path",
                                          return_value=self.target):
                    state, message = update.self_update(rel)
                self.assertEqual((state, message), ("error", said))
                self.assertEqual(self.target.read_bytes(), self.old)

    def test_download_failures_carry_why(self):
        from bol import util

        def urlopen(req, timeout=None):
            raise util.urllib.error.HTTPError(req.full_url, 403, "Forbidden",
                                              {}, None)

        with mock.patch.object(util.urllib.request, "urlopen", urlopen), \
                self.assertRaises(util.DownloadFailed) as raised:
            util.download("https://example.invalid/x", self.dir / "x")
        self.assertFalse(raised.exception.dropped)
        self.assertEqual(raised.exception.answer, "HTTP Error 403: Forbidden")
        self.assertEqual(str(raised.exception), "Download failed: "
                         "https://example.invalid/x\nHTTP Error 403: "
                         "Forbidden")

    def test_bytes_that_do_not_match_the_signed_digest_change_nothing(self):
        state, message = self._update(_release(self.name, self.new),
                                      served=_pyz(b"someone else's"))
        self.assertEqual(state, "error")
        self.assertIn("checksum", message)
        self.assertEqual(self.target.read_bytes(), self.old)
        self.probe.assert_not_called()

    def test_a_release_that_states_no_digest_is_refused(self):
        state, message = self._update(
            _release(self.name, self.new, signed=False))
        self.assertEqual(state, "error")
        self.assertIn("no checksum", message)
        self.assertEqual(self.target.read_bytes(), self.old)
        self.assertEqual(self.downloads, 0)

    def test_the_signed_digest_needs_no_checksum_list_download(self):
        self._update(_release(self.name, self.new))
        self.assertEqual(self.downloads, 1)

    def test_a_delta_that_matches_the_digest_saves_the_download(self):
        def delta(target):
            target.write_bytes(self.new)
            return True
        rel = _release("BedrockOnLinux-3.0.1-x86_64.AppImage", self.new)
        state, _ = self._update(rel, kind="appimage", delta=delta)
        self.assertEqual(state, "ok")
        self.assertEqual(self.downloads, 0)
        self.assertEqual(self.target.read_bytes(), self.new)

    def test_a_delta_that_does_not_match_falls_back_to_the_download(self):
        def delta(target):
            target.write_bytes(b"what the mirror had instead")
            return True
        rel = _release("BedrockOnLinux-3.0.1-x86_64.AppImage", self.new)
        state, _ = self._update(rel, kind="appimage", delta=delta)
        self.assertEqual(state, "ok")
        self.assertEqual(self.downloads, 1)
        self.assertEqual(self.target.read_bytes(), self.new)


class WaitingUpdateTests(unittest.TestCase):
    """The update of a .pyz waits beside it: the last launcher to leave
    puts it in place, else the next one to start (bol.__main__)."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.dir = Path(holder.name)
        self.target = self.dir / "bedrock-on-linux.pyz"
        self.target.write_bytes(_pyz(b"old"))
        self.new = _pyz(b"new")
        rollback.next_path(self.target).write_bytes(self.new)
        update._waiting_note(self.target).write_text(json.dumps({
            "version": "3.0.1", "from": update.VERSION,
            "file": update._identity(self.target)}))
        self.execv = mock.Mock()
        self.launchers = []

    def _start(self, argv, restart=True, extra=None):
        from bol import __main__ as entry
        environ = {k: v for k, v in os.environ.items()
                   if k not in ("APPIMAGE", rollback.PROBE_ENV)}
        environ.update(extra or {})
        with mock.patch.dict(os.environ, environ, clear=True), \
                mock.patch.object(sys, "argv", [str(self.target)] + argv), \
                mock.patch.object(sys, "orig_argv", [
                    sys.executable, "-X", "utf8", str(self.target)] + argv,
                    create=True), \
                mock.patch.object(rollback, "DATA", self.dir / "data"), \
                mock.patch.object(update, "_other_launchers",
                                  lambda _dest: self.launchers):
            entry.install_waiting_update(restart=restart, execv=self.execv)

    def test_the_next_start_puts_it_in_place_and_starts_again_as_it(self):
        self._start(["gui"])
        self.assertEqual(self.target.read_bytes(), self.new)
        self.execv.assert_called_once_with(sys.executable, [
            sys.executable, "-X", "utf8", str(self.target), "gui"])
        with mock.patch.object(rollback, "DATA", self.dir / "data"):
            marker = rollback._read(rollback.marker_path())
        self.assertEqual(marker["to"], "3.0.1")

    def test_at_exit_it_is_put_in_place_without_starting_anything(self):
        self._start(["update", "--yes"], restart=False)
        self.assertEqual(self.target.read_bytes(), self.new)
        self.execv.assert_not_called()

    def test_with_another_launcher_running_the_old_version_carries_on(self):
        self.launchers = [4242]
        self._start(["gui"])
        self.assertEqual(self.target.read_bytes(), _pyz(b"old"))
        self.assertTrue(rollback.next_path(self.target).exists())
        self.execv.assert_not_called()

    def test_the_version_check_and_the_probe_change_nothing(self):
        self._start(["--version"])
        self._start(["gui"], extra={rollback.PROBE_ENV: "1"})
        self.assertEqual(self.target.read_bytes(), _pyz(b"old"))
        self.execv.assert_not_called()

    def test_main_registers_the_exit_hook_once(self):
        from bol import __main__ as entry
        with mock.patch.object(entry, "_AT_EXIT", []), \
                mock.patch.object(entry, "install_waiting_update") as hook, \
                mock.patch.object(entry.atexit, "register") as register, \
                mock.patch("bol.rollback.guard"), \
                mock.patch("bol.hostarch.relaunch_in_muvm",
                           side_effect=SystemExit(0)):
            for _ in range(2):
                with self.assertRaises(SystemExit):
                    entry.main()
        self.assertEqual(hook.call_args_list, [mock.call(), mock.call()])
        register.assert_called_once_with(hook, restart=False)


class PackageProbeTests(unittest.TestCase):
    def test_a_package_that_installs_but_does_not_start_is_reported(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        data = b"deb bytes"
        rel = _release("bedrock-on-linux_3.0.1_amd64.deb", data)

        def fetch(url, dest, label=None, progress=None):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)

        def run(argv, **_kwargs):
            if argv[-1] == "--version":
                return SimpleNamespace(returncode=1, stdout="",
                                       stderr="Traceback\nboom\n")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with mock.patch.object(update, "CACHE", Path(holder.name)), \
                mock.patch.object(update, "update_kind", return_value="deb"), \
                mock.patch.object(update, "download", side_effect=fetch), \
                mock.patch.object(update.shutil, "which",
                                  side_effect=lambda t: "/usr/bin/" + t), \
                mock.patch.object(update.subprocess, "run", side_effect=run):
            state, message = update.self_update(rel)
        self.assertEqual(state, "error")
        self.assertIn("does not start", message)
        self.assertIn(f"v{update.VERSION}", message)


class PackageInUseTests(unittest.TestCase):
    """The package manager replaces the files a running launcher imports
    from: a window watching a game, or another launcher, read the new
    version's modules into the old one the next time it needed one."""

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.dir = Path(holder.name)
        self.data = b"deb bytes"
        self.rel = _release("bedrock-on-linux_3.0.1_amd64.deb", self.data)
        self.ran = []

    def _update(self, **patches):
        def fetch(url, dest, label=None, progress=None):
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(self.data)

        def run(argv, **_kwargs):
            self.ran.append(argv)
            return SimpleNamespace(returncode=0, stdout="BedrockOnLinux "
                                   "3.0.1\n", stderr="")

        # What is running is told as asked; None keeps the real probe.
        quiet = {"_running_games": [], "_busy_here": False,
                 "_other_launchers": []}
        quiet.update(patches)
        with mock.patch.object(update, "CACHE", self.dir), \
                mock.patch.object(update, "update_kind", return_value="deb"), \
                mock.patch.object(update, "download",
                                  side_effect=fetch) as download, \
                mock.patch.object(update.shutil, "which",
                                  side_effect=lambda t: "/usr/bin/" + t), \
                mock.patch.object(update.subprocess, "run", side_effect=run):
            with contextlib.ExitStack() as stack:
                for name, value in quiet.items():
                    if value is None:
                        continue
                    if not callable(value):
                        value = mock.Mock(return_value=value)
                    stack.enter_context(
                        mock.patch.object(update, name, value, create=True))
                result = update.self_update(self.rel)
        self.downloads = download.call_count
        return result

    def _installed(self):
        return any(argv[0] == "pkexec" for argv in self.ran)

    def test_nothing_running_installs_as_before(self):
        self.assertEqual(self._update()[0], "ok")
        self.assertTrue(self._installed())

    def test_a_running_game_keeps_the_package_from_being_installed(self):
        from bol import instances
        root = self.dir / "instances"
        instances.register(profile="Default", slug="default",
                           home=str(self.dir), prefix=str(self.dir / "pfx"),
                           game_pid=os.getpid(), root=root)
        real = instances.instances_root
        with mock.patch.object(
                instances, "instances_root",
                lambda base=None: real(root if base is None else base)):
            state, message = self._update(_running_games=None)
        self.assertEqual((state, message), (
            "error", "v3.0.1 was not installed: Minecraft is running, and "
            "the update would replace the launcher under it. Close "
            "Minecraft, then update again."))
        self.assertFalse(self._installed())
        self.assertEqual(self.downloads, 0)

    def test_an_installation_in_this_window_keeps_it_back(self):
        state, message = self._update(_busy_here=True)
        self.assertEqual(state, "error")
        self.assertIn("Minecraft is being installed or repaired", message)
        self.assertFalse(self._installed())

    def test_another_launcher_keeps_it_back(self):
        script = self.dir / "lib/bedrock-on-linux/bedrock-on-linux"
        script.parent.mkdir(parents=True)
        script.write_text("import time\ntime.sleep(60)\n")
        link = self.dir / "bin/bedrock-on-linux"
        link.parent.mkdir()
        link.symlink_to(script)
        other = subprocess.Popen([sys.executable, str(link), "gui"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        for _ in range(100):            # until its argv is the script's
            if str(link).encode() in Path(
                    f"/proc/{other.pid}/cmdline").read_bytes():
                break
            time.sleep(0.02)
        with mock.patch.object(update, "_self_path", return_value=script):
            state, message = self._update(_other_launchers=None)
            self.assertEqual(state, "error")
            self.assertEqual(update._other_launchers(), [other.pid])
        self.assertTrue(message.startswith(
            "v3.0.1 was not installed: another BedrockOnLinux is running "
            f"(PID {other.pid}: bedrock-on-linux gui"), message)
        self.assertIn("Close it, then update again.", message)
        self.assertIn(f"end it with 'kill {other.pid}'", message)
        self.assertFalse(self._installed())

    def test_a_game_started_during_the_download_is_seen_before_installing(
            self):
        games = mock.Mock(side_effect=[[], ["a game"]])
        state, message = self._update(_running_games=games)
        self.assertEqual(state, "error")
        self.assertIn("Minecraft is running", message)
        self.assertEqual(self.downloads, 1)
        self.assertFalse(self._installed())
        self.assertEqual(list(self.dir.glob("*.deb")), [])

    def test_this_process_and_other_programs_are_not_launchers(self):
        proc = self.dir / "proc"
        script = self.dir / "bedrock-on-linux"
        script.write_text("")
        for pid, argv in ((os.getpid(), ["python3", str(script), "gui"]),
                          (11, ["vim", str(script)]),
                          (12, ["python3", "-m", "pytest"]),
                          (13, ["/usr/bin/python3.13", "-X", "dev",
                                str(script), "play"]),
                          (14, ["python3", "./bedrock-on-linux"])):
            (proc / str(pid)).mkdir(parents=True)
            (proc / str(pid) / "cmdline").write_bytes(
                b"\0".join(arg.encode() for arg in argv) + b"\0")
        (proc / "14" / "cwd").symlink_to(self.dir)
        self.assertEqual(update._other_launchers(script, proc), [13, 14])


class CheckTests(unittest.TestCase):
    def _check(self, signed, github, channel="stable"):
        with mock.patch("bol.feed.launcher_release", return_value=signed), \
                mock.patch("bol.netpolicy.channel", return_value=channel), \
                mock.patch.object(update, "_github_release",
                                  return_value=github) as asked:
            return update.check_for_update(), asked

    def test_a_newer_release_in_the_signed_feed_needs_no_other_request(self):
        signed = _release("x.pyz", b"x", version="99.0.0")
        rel, asked = self._check(signed, None)
        self.assertIs(rel, signed)
        asked.assert_not_called()

    def test_github_answers_when_the_feed_names_nothing_newer(self):
        github = dict(_release("x.pyz", b"x", version="99.1.0"),
                      source="github")
        stale = _release("x.pyz", b"x", version="0.0.1")
        for signed in (None, stale):
            rel, _ = self._check(signed, github)
            self.assertEqual(rel["version"], "99.1.0")

    def test_no_answer_at_all_is_simply_no_update(self):
        self.assertIsNone(self._check(None, None)[0])
        with mock.patch("bol.feed.launcher_release",
                        side_effect=RuntimeError), \
                mock.patch.object(update, "_github_release",
                                  side_effect=OSError):
            self.assertIsNone(update.check_for_update())

    def test_the_prerelease_channel_skips_the_rolling_nightly(self):
        releases = [
            {"tag_name": "nightly", "prerelease": True},
            {"tag_name": "v99.0.0", "prerelease": True, "assets": []},
            {"tag_name": "v98.0.0", "assets": []},
            {"tag_name": "v100.0.0", "draft": True, "assets": []}]
        with mock.patch.object(update, "gh_releases",
                               return_value=releases):
            self.assertEqual(update._github_release("prerelease")["version"],
                             "99.0.0")


if __name__ == "__main__":
    unittest.main()
