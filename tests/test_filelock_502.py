"""PLAY on a folder whose file system cannot lock files (#502).

In the Flatpak, a folder picked in a file chooser is reached through the
document portal, a FUSE file system that answers flock() with ENOSYS. PLAY
took this profile's lock there first, and "[Errno 38] Function not
implemented" was the whole error. _Portal stands in for that file system:
flock() inside its folder fails as the portal's does, and works elsewhere.
"""
# SPDX-License-Identifier: MIT

import errno
import fcntl
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import filelock, gamesetup, playguard, prefix, staging

_REAL_FLOCK = fcntl.flock
EDITION = {"id": "release", "name": "Minecraft"}


class _Portal:
    """fcntl.flock() as on the Flatpak document portal for files in
    ``root``: ENOSYS, whatever is asked."""

    def __init__(self, root):
        self.root = os.path.realpath(root)
        self.refused = 0

    def __call__(self, fd, operation):
        target = os.readlink(f"/proc/self/fd/{fd}")
        if target == self.root or target.startswith(self.root + os.sep):
            self.refused += 1
            raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS))
        return _REAL_FLOCK(fd, operation)


class _PortalCase(unittest.TestCase):
    """This profile's data and the shared game files on the portal."""

    def setUp(self):
        filelock._forget()
        self.addCleanup(filelock._forget)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.portal = root / "portal"
        self.data = self.portal / "bedrock-on-linux"
        self.games = self.data / "games"
        self.games.mkdir(parents=True)
        self.runtime = root / "run"
        self.runtime.mkdir()
        # What an earlier session left: the locks are opened, not made.
        (self.data / ".launch.lock").touch()
        (self.data / ".shared-assets.lock").touch()
        self.flock = _Portal(self.portal)
        for patch in (
                mock.patch.object(fcntl, "flock", self.flock),
                mock.patch.object(prefix, "DATA", self.data),
                mock.patch.object(prefix, "GAMES", self.games),
                mock.patch.dict(os.environ,
                                {"XDG_RUNTIME_DIR": str(self.runtime)})):
            patch.start()
            self.addCleanup(patch.stop)


class PlayOnAPortalFolderTests(_PortalCase):
    def test_play_gets_past_the_locks(self):
        # The report's PLAY: setup_or_join with no game running, which
        # failed on its first flock() before anything was logged.
        with mock.patch.object(gamesetup, "do_setup") as setup, \
                mock.patch.object(prefix, "end_orphaned_sessions",
                                  return_value=False):
            gamesetup.setup_or_join(EDITION, "1.26.70.3", play=True)
        setup.assert_called_once()
        self.assertGreater(self.flock.refused, 0)

    def test_the_locks_still_keep_two_sessions_apart(self):
        launch_lock = self.data / ".launch.lock"
        self.assertIsNone(playguard.play_problem())
        self.assertFalse(prefix._lock_busy(launch_lock))
        self.assertIsNone(prefix.shared_assets_holder())
        with prefix.shared_assets_lock("install Minecraft", exclusive=True), \
                prefix.prefix_operation_lock("install Minecraft"):
            # Another descriptor is another launcher as far as flock()
            # goes: it finds both locks held.
            self.assertTrue(prefix._lock_busy(launch_lock))
            self.assertTrue(prefix.profile_busy())
            self.assertEqual(prefix.shared_assets_holder(), "update")
            self.assertIn(os.getpid(), prefix.lock_holders(launch_lock))
            self.assertTrue(prefix.held_here())
        self.assertFalse(prefix._lock_busy(launch_lock))
        self.assertIsNone(prefix.shared_assets_holder())

    def test_the_locks_are_kept_in_the_runtime_folder(self):
        with prefix.prefix_operation_lock("install Minecraft"):
            stand_ins = list((self.runtime / filelock.STAND_IN_DIR).iterdir())
        self.assertTrue(any(path.name.endswith(".launch.lock")
                            for path in stand_ins), stand_ins)


class StagingOnAPortalFolderTests(_PortalCase):
    """A download or import held while it is written (bol.staging)."""

    def _stand_ins(self):
        folder = self.runtime / filelock.STAND_IN_DIR
        return sorted(folder.iterdir()) if folder.is_dir() else []

    def test_a_held_file_is_not_swept_and_leaves_no_stand_in(self):
        staged = self.data / ".part-abc"
        staged.write_bytes(b"half")
        held = staging.hold(staged)
        self.assertEqual(len(self._stand_ins()), 1)
        old = staged.stat().st_mtime - 3600
        os.utime(staged, (old, old))
        self.assertEqual(staging.sweep(self.data, ".part-*"), [])
        staged.unlink()
        staging.release(held)
        self.assertEqual(self._stand_ins(), [])

    def test_a_leftover_is_swept_with_its_stand_in(self):
        staged = self.data / ".part-left"
        staged.write_bytes(b"half")
        # What a launcher killed while writing it left behind.
        os.close(os.open(filelock.lock_path(staged), os.O_CREAT | os.O_RDWR,
                         0o600))
        old = staged.stat().st_mtime - 3600
        os.utime(staged, (old, old))
        self.assertEqual(staging.sweep(self.data, ".part-*"), [staged])
        self.assertEqual(self._stand_ins(), [])


class LockPathTests(unittest.TestCase):
    def setUp(self):
        filelock._forget()
        self.addCleanup(filelock._forget)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.environ = {"XDG_RUNTIME_DIR": str(self.root)}

    def test_a_folder_that_can_lock_keeps_its_lock_files(self):
        path = self.root / "data" / ".launch.lock"
        path.parent.mkdir()
        self.assertEqual(filelock.lock_path(path, environ=self.environ), path)

    def test_a_folder_that_cannot_lock_has_a_stand_in(self):
        folder = self.root / "portal"
        folder.mkdir()
        cannot = (lambda directory:
                  os.path.realpath(directory) != os.path.realpath(folder))
        path = folder / ".launch.lock"
        stand_in = filelock.lock_path(path, environ=self.environ,
                                      probe=cannot)
        self.assertEqual(stand_in.parent,
                         self.root / filelock.STAND_IN_DIR)
        self.assertTrue(stand_in.name.endswith(".launch.lock"))
        # The same lock file, however it is spelt, has the same stand-in;
        # and a stand-in is its own lock file.
        alias = self.root / "alias"
        alias.symlink_to(folder)
        self.assertEqual(filelock.lock_path(alias / ".launch.lock",
                                            environ=self.environ,
                                            probe=cannot), stand_in)
        self.assertEqual(filelock.lock_path(stand_in, environ=self.environ,
                                            probe=cannot), stand_in)
        self.assertNotEqual(
            filelock.lock_path(folder / ".settings.lock",
                               environ=self.environ, probe=cannot),
            stand_in)

    def test_the_probe_reads_what_flock_says(self):
        folder = self.root / "portal"
        folder.mkdir()
        with mock.patch.object(fcntl, "flock", _Portal(folder)):
            self.assertFalse(filelock._probe(folder))
            self.assertTrue(filelock._probe(self.root))
        self.assertEqual(list(folder.iterdir()), [])

    def test_with_no_lock_anywhere_it_goes_on_and_says_so_once(self):
        def nowhere(_fd, _operation):
            raise OSError(errno.ENOSYS, os.strerror(errno.ENOSYS))
        path = self.root / ".launch.lock"
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        self.addCleanup(os.close, fd)
        with mock.patch.object(fcntl, "flock", nowhere), \
                mock.patch.object(filelock, "warn") as said:
            filelock.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, path)
            filelock.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, path)
            filelock.flock(fd, fcntl.LOCK_UN, path)
        said.assert_called_once()
        self.assertIn(str(path), said.call_args.args[0])

    def test_a_lock_someone_holds_is_still_refused(self):
        path = self.root / ".launch.lock"
        first = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        second = os.open(path, os.O_RDWR)
        self.addCleanup(os.close, first)
        self.addCleanup(os.close, second)
        filelock.flock(first, fcntl.LOCK_EX | fcntl.LOCK_NB, path)
        with self.assertRaises(BlockingIOError):
            filelock.flock(second, fcntl.LOCK_EX | fcntl.LOCK_NB, path)


if __name__ == "__main__":
    unittest.main()
