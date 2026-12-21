"""PLAY with other profiles' games running (bol.gamesetup.setup_or_join)."""
# SPDX-License-Identifier: MIT

import fcntl
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import gamesetup, prefix
from bol.log import BolError

EDITION = {"id": "release", "name": "Minecraft"}


class SetupOrJoinTests(unittest.TestCase):
    def test_with_no_other_game_it_is_the_full_setup(self):
        with mock.patch.object(gamesetup, "do_setup") as setup:
            gamesetup.setup_or_join(EDITION, "1.26.60", busy=lambda: None,
                                    profile_problem=lambda _op: None)
        setup.assert_called_once_with(mc_edition=EDITION,
                                      mc_version="1.26.60", progress=None)

    def test_an_installed_build_joins_the_running_games(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "release" / "1.26.60"
            with mock.patch.object(gamesetup, "version_dir",
                                   return_value=folder), \
                    mock.patch.object(gamesetup, "_game_root",
                                      return_value=folder), \
                    mock.patch.object(gamesetup, "use_game_dir") as use, \
                    mock.patch.object(gamesetup, "do_setup") as setup:
                gamesetup.setup_or_join(EDITION, "1.26.60",
                                        busy=lambda: True,
                                        profile_problem=lambda _op: None)
        setup.assert_not_called()
        use.assert_called_once_with(folder)

    def test_a_build_to_download_says_why_it_waits(self):
        with mock.patch.object(gamesetup, "_game_root", return_value=None), \
                mock.patch.object(gamesetup, "do_setup") as setup:
            with self.assertRaises(BolError) as raised:
                gamesetup.setup_or_join(EDITION, "1.26.70",
                                        busy=lambda: "games",
                                        profile_problem=lambda _op: None)
        setup.assert_not_called()
        said = str(raised.exception)
        self.assertIn("1.26.70 is not installed yet", said)
        self.assertIn("already installed", said)


    def test_this_profiles_own_installation_is_not_other_games(self):
        # #412: a download from the Installations page held the files, and
        # PLAY said "other games are running" with none running.
        with mock.patch.object(gamesetup, "do_setup") as setup, \
                mock.patch.object(gamesetup, "use_game_dir") as use:
            with self.assertRaises(BolError) as raised:
                gamesetup.setup_or_join(EDITION, "1.26.65.1",
                                        busy=lambda: "update",
                                        profile_problem=lambda op: (
                                            f"Cannot {op}: this launcher is "
                                            "still installing"))
        setup.assert_not_called()
        use.assert_not_called()
        said = str(raised.exception)
        self.assertIn("still installing", said)
        self.assertNotIn("games already running", said)

    def test_another_profiles_installation_is_named_as_one(self):
        with mock.patch.object(gamesetup, "_game_root", return_value=None), \
                mock.patch.object(gamesetup, "do_setup") as setup:
            with self.assertRaises(BolError) as raised:
                gamesetup.setup_or_join(EDITION, "1.26.70",
                                        busy=lambda: "update",
                                        profile_problem=lambda _op: None)
        setup.assert_not_called()
        said = str(raised.exception)
        self.assertIn("installing or updating", said)
        self.assertNotIn("games already running", said)


class SharedAssetsBusyTests(unittest.TestCase):
    def test_tells_sharing_games_from_an_exclusive_hold(self):
        with tempfile.TemporaryDirectory() as tmp:
            games = Path(tmp) / "games"
            with mock.patch.object(prefix, "GAMES", games):
                lock = Path(tmp) / ".shared-assets.lock"
                fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
                try:
                    self.assertIsNone(prefix.shared_assets_holder())
                    fcntl.flock(fd, fcntl.LOCK_SH)
                    self.assertEqual(prefix.shared_assets_holder(), "games")
                    fcntl.flock(fd, fcntl.LOCK_EX)
                    self.assertEqual(prefix.shared_assets_holder(), "update")
                finally:
                    os.close(fd)
                self.assertIsNone(prefix.shared_assets_holder())

    def test_profile_busy_sees_the_profiles_own_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(prefix, "DATA", Path(tmp)):
                self.assertFalse(prefix.profile_busy())
                with prefix.prefix_operation_lock("install"):
                    self.assertTrue(prefix.profile_busy())
                self.assertFalse(prefix.profile_busy())


    def test_reports_a_held_shared_lock_and_never_keeps_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            games = Path(tmp) / "games"
            with mock.patch.object(prefix, "GAMES", games):
                self.assertFalse(prefix.shared_assets_busy())
                lock = Path(tmp) / ".shared-assets.lock"
                fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
                try:
                    self.assertFalse(prefix.shared_assets_busy())
                    fcntl.flock(fd, fcntl.LOCK_SH)
                    self.assertTrue(prefix.shared_assets_busy())
                finally:
                    os.close(fd)
                self.assertFalse(prefix.shared_assets_busy())


class InstallBuildOnlyTests(unittest.TestCase):
    """Standalone build downloads from Installations run beside a playing game
    without mutating DATA/content, settings, engine, or prefix."""

    def test_downloads_beside_a_running_game_without_touching_active_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            games = Path(tmp) / "games"
            dest = games / "release" / "1.26.71.1"
            dest.mkdir(parents=True)
            lock = Path(tmp) / ".shared-assets.lock"
            fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
            try:
                # Running game holds shared assets in LOCK_SH.
                fcntl.flock(fd, fcntl.LOCK_SH)
                with mock.patch.object(prefix, "GAMES", games), \
                        mock.patch.object(gamesetup, "GAMES", games), \
                        mock.patch.object(gamesetup.hostarch, "problem",
                                          return_value=None), \
                        mock.patch.object(gamesetup.instances, "game_dir_in_use",
                                          return_value=False), \
                        mock.patch.object(gamesetup, "mkdirs"), \
                        mock.patch.object(gamesetup, "prune_legacy_game_archives"), \
                        mock.patch.object(gamesetup, "install_game",
                                          return_value=dest) as ig, \
                        mock.patch.object(gamesetup, "_prepare_build_files") as prep, \
                        mock.patch.object(gamesetup, "use_game_dir") as use, \
                        mock.patch.object(gamesetup, "do_setup") as setup:
                    got = gamesetup.install_build_only(EDITION, "1.26.71.1")
            finally:
                os.close(fd)
        self.assertEqual(got, dest)
        ig.assert_called_once_with(EDITION, "1.26.71.1", None)
        prep.assert_called_once_with(dest)
        use.assert_not_called()
        setup.assert_not_called()

    def test_refuses_when_another_build_download_holds_the_install_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            games = Path(tmp) / "games"
            games.mkdir()
            with mock.patch.object(prefix, "GAMES", games), \
                    mock.patch.object(gamesetup, "GAMES", games), \
                    mock.patch.object(gamesetup.hostarch, "problem",
                                      return_value=None), \
                    mock.patch.object(gamesetup.instances, "game_dir_in_use",
                                      return_value=False), \
                    prefix.build_install_lock("first"):
                with self.assertRaises(BolError) as raised:
                    gamesetup.install_build_only(EDITION, "1.26.71.1")
        self.assertIn("already in progress", str(raised.exception))

    def test_refuses_reinstalling_a_build_that_is_currently_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            games = Path(tmp) / "games"
            dest = games / "release" / "1.26.71.1"
            with mock.patch.object(gamesetup, "version_dir", return_value=dest), \
                    mock.patch.object(gamesetup.hostarch, "problem",
                                      return_value=None), \
                    mock.patch.object(gamesetup.instances, "game_dir_in_use",
                                      return_value=True):
                with self.assertRaises(BolError) as raised:
                    gamesetup.install_build_only(EDITION, "1.26.71.1")
        self.assertIn("currently running", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
