"""Regression tests for Minecraft edition installation through Xodus."""
# SPDX-License-Identifier: MIT

import contextlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import games
from bol.log import BolError

_CATALOGUE = (
    {"version": "1.26.44.3",
     "urls": ["http://assets1.xboxlive.com/Z/a/"
              "7792d9ce-355a-493c-afbd-768f4a77c3b0/1.26.4403.0.b/x.msixvc"]},
    {"version": "1.26.42.1",
     "urls": ["http://assets1.xboxlive.com/Z/a/"
              "7792d9ce-355a-493c-afbd-768f4a77c3b0/1.26.4201.0.b/x.msixvc"]},
)


def _catalogue(installed=()):
    return [dict(entry, installed=entry["version"] in installed)
            for entry in _CATALOGUE]


def _write_game(root, marker=b"MZ game"):
    root.mkdir(parents=True, exist_ok=True)
    (root / "Minecraft.Windows.exe").write_bytes(marker)
    (root / "AppxManifest.xml").write_text(
        '<Package><Identity Version="1.26.3301.0" /></Package>',
        encoding="utf-8")
    return root


def _write_store_game(root, package=True):
    """A build downloaded from the Store: ciphertext exe, package beside it.

    The executable of a GDK title is kept encrypted at rest and decrypted out
    of the package at every launch, so a directory without that package holds
    a game that cannot start — which is what `package=False` writes.
    """
    _write_game(root, marker=b"\x9c\x1f encrypted")
    if package:
        (root / games.xodus.PACKAGE_CACHE).write_bytes(b"msixvc")
    return root


class EditionListingTests(unittest.TestCase):
    def test_beta_edition_is_hidden_unless_requested(self):
        stable = games.list_editions(include_beta=False)
        everything = games.list_editions(include_beta=True)

        self.assertTrue(stable)
        self.assertTrue(all(not e["beta"] for e in stable))
        self.assertTrue(any(e["beta"] for e in everything))
        self.assertGreater(len(everything), len(stable))


class VersionListingTests(unittest.TestCase):
    def test_builds_already_on_disk_are_marked(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _write_game(base / "release" / "1.26.42.1")
            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "version_catalogue",
                                      return_value=_CATALOGUE):
                builds = games.list_versions("release")

        by_version = {b["version"]: b for b in builds}
        # Switching back to a build you already have must cost nothing, so the
        # picker has to be able to say which those are.
        self.assertTrue(by_version["1.26.42.1"]["installed"])
        self.assertFalse(by_version["1.26.44.3"]["installed"])

    def test_a_build_that_lost_its_package_is_not_marked_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _write_store_game(base / "release" / "1.26.42.1", package=False)
            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "version_catalogue",
                                      return_value=_CATALOGUE):
                builds = games.list_versions("release")

        # Nothing in that folder can be launched, so offering it as a build
        # already on disk is offering a build that does not start.
        self.assertFalse(
            {b["version"]: b for b in builds}["1.26.42.1"]["installed"])

    def test_a_build_on_disk_the_index_dropped_is_still_offered(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _write_store_game(base / "release" / "1.26.30.5")
            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "version_catalogue",
                                      return_value=_CATALOGUE):
                builds = games.list_versions("release")

        versions = [b["version"] for b in builds]
        self.assertIn("1.26.30.5", versions)
        self.assertEqual(versions, sorted(
            versions, key=games.xodus.version_key, reverse=True))
        self.assertTrue({b["version"]: b
                         for b in builds}["1.26.30.5"]["installed"])

    def test_with_the_index_out_of_reach_the_builds_on_disk_remain(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _write_store_game(base / "release" / "1.26.42.1")
            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "version_catalogue",
                                      side_effect=games.xodus.XodusError(
                                          "offline")), \
                    mock.patch.object(games, "warn"):
                builds = games.list_versions("release")
                self.assertEqual([b["version"] for b in builds], ["1.26.42.1"])
                # About to download: there the index is not optional.
                with self.assertRaises(games.xodus.XodusError):
                    games.list_versions("release", offline_ok=False)

    def test_an_index_out_of_reach_is_said_in_plain_words(self):
        # Offline, the warning wrapped the error's own sentence and urllib's
        # in parentheses: "(Could not read the list of Minecraft builds
        # (<urlopen error [Errno -3] …>).)".
        import socket  # noqa: PLC0415
        import urllib.error  # noqa: PLC0415

        from bol import neterrors  # noqa: PLC0415

        def offline(*_args, **_kwargs):
            try:
                raise neterrors.note_host(urllib.error.URLError(
                    socket.gaierror(-3, "Temporary failure in name "
                                        "resolution")),
                    "https://raw.githubusercontent.com/gdk.json")
            except OSError as exc:
                raise games.xodus.XodusError(
                    f"Could not read the list of Minecraft builds ({exc}).") \
                    from exc

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _write_store_game(base / "release" / "1.26.42.1")
            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "version_catalogue",
                                      side_effect=offline), \
                    mock.patch.object(games, "warn") as warned:
                builds = games.list_versions("release")
        self.assertEqual([b["version"] for b in builds], ["1.26.42.1"])
        warned.assert_called_once_with(
            "The list of Minecraft builds could not be read, so only the "
            "builds already installed are listed. raw.githubusercontent.com "
            "could not be found, so this computer looks offline.")


class InstallTests(unittest.TestCase):
    def setUp(self):
        # install_game() consults the configured game_dir to find a copy
        # inherited from before the Store switch. Without this the tests would
        # read whatever is installed on the machine running them.
        self.settings = {}
        for target, kwargs in (
                ("load_settings", {"side_effect": lambda: dict(self.settings)}),
                ("list_versions", {"return_value": _catalogue()})):
            patcher = mock.patch.object(games, target, **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _edition(self):
        return {"id": "release", "product": "9NBLGGH2JHXJ",
                "name": "Minecraft for Windows", "beta": False}

    def test_no_version_named_installs_the_newest(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            def fake_install(url, dest, progress=None):
                _write_game(Path(dest))

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "install",
                                      side_effect=fake_install) as install:
                root = games.install_game(self._edition())

            self.assertEqual(root, base / "release" / "1.26.44.3")
            # Every mirror of that build, so a truncated body is retryable.
            self.assertTrue(all("1.26.4403" in url
                                for url in install.call_args[0][0]))
            record = json.loads(
                (base / "release" / "1.26.44.3"
                 / games._INSTALL_METADATA).read_text())
            self.assertEqual(record["version"], "1.26.44.3")

    def test_a_named_version_is_the_one_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            def fake_install(url, dest, progress=None):
                _write_game(Path(dest))

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "install",
                                      side_effect=fake_install) as install:
                root = games.install_game(self._edition(), "1.26.42.1")

            self.assertEqual(root, base / "release" / "1.26.42.1")
            self.assertTrue(all("1.26.4201" in url
                                for url in install.call_args[0][0]))

    def test_an_install_first_removes_other_builds_unfinished_downloads(self):
        # The part file of a download nobody went back to is the size of
        # the whole package. It stayed for good, in a folder the list of
        # builds does not show and Remove refuses, and took the room the
        # next download measured.
        stage = games.xodus._DOWNLOAD_STAGE
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            orphan = base / "release" / "1.26.30.5"
            partial = base / "release" / "1.26.20.0"
            beside = _write_store_game(base / "release" / "1.26.42.1")
            target = base / "release" / "1.26.44.3"
            for folder in (orphan, partial, beside, target):
                folder.mkdir(parents=True, exist_ok=True)
                (folder / (stage + ".part")).write_bytes(os.urandom(8192))
                (folder / (stage + ".part.meta")).write_text("{}")
            (partial / "data").mkdir()
            (beside / ".xodus-streaming-tmp.msixvc").write_bytes(b"cache")
            seen = []

            def fake_install(url, dest, progress=None):
                seen.append(sorted(
                    str(path.relative_to(base)) for path in base.rglob(".*")
                    if path.name.startswith(".xodus-")))
                _write_game(Path(dest))

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games, "info") as said, \
                    mock.patch.object(games.xodus, "install",
                                      side_effect=fake_install):
                games.install_game(self._edition(), "1.26.44.3")
            left = sorted(path.relative_to(base).as_posix()
                          for path in (base / "release").iterdir())
            self.assertTrue(games._game_root(beside))

        self.assertEqual(seen, [[
            "release/1.26.42.1/.xodus-streaming.msixvc",
            f"release/1.26.44.3/{stage}.part",
            f"release/1.26.44.3/{stage}.part.meta"]])
        # A folder that held only the download goes with it; one that holds
        # anything else keeps it.
        self.assertEqual(left, ["release/1.26.20.0", "release/1.26.42.1",
                                "release/1.26.44.3"])
        said_lines = [call.args[0] for call in said.call_args_list]
        self.assertIn(
            "Removed what unfinished downloads of Minecraft for Windows "
            "1.26.20.0, Minecraft for Windows 1.26.30.5 and Minecraft for "
            "Windows 1.26.42.1 left behind (24 KiB).", said_lines)

    def test_a_build_already_on_disk_is_not_downloaded_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _write_game(base / "release" / "1.26.42.1")

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "install") as install:
                games.install_game(self._edition(), "1.26.42.1")

            install.assert_not_called()

    def test_a_store_build_with_its_package_is_not_downloaded_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _write_store_game(base / "release" / "1.26.42.1")

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "install") as install:
                games.install_game(self._edition(), "1.26.42.1")

            install.assert_not_called()

    def test_a_store_build_that_lost_its_package_is_downloaded_again(self):
        # Issue #216. The folder still holds an executable and a manifest, so
        # it used to count as installed: the download was skipped and every
        # launch died on the package that decrypts the executable, with the
        # only way out being to delete the build by hand — the launcher offers
        # no reinstall of its own.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _write_store_game(base / "release" / "1.26.42.1", package=False)

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(
                        games.xodus, "install",
                        side_effect=lambda url, dest, progress=None:
                            _write_store_game(Path(dest))) as install:
                root = games.install_game(self._edition(), "1.26.42.1")

            install.assert_called_once()
            self.assertEqual(root, base / "release" / "1.26.42.1")

    def test_a_download_that_leaves_no_package_is_rejected(self):
        # The other half: repairing it must actually produce a build that can
        # be decrypted, or install_game would hand the launcher the same
        # unplayable folder and report it as a fresh install.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(
                        games.xodus, "install",
                        side_effect=lambda url, dest, progress=None:
                            _write_store_game(Path(dest), package=False)), \
                    self.assertRaises(BolError):
                games.install_game(self._edition(), "1.26.42.1")

    def test_a_delisted_version_falls_back_to_the_newest(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            def fake_install(url, dest, progress=None):
                _write_game(Path(dest))

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "install",
                                      side_effect=fake_install):
                root = games.install_game(self._edition(), "1.0.0.0")

            # A build Microsoft stopped serving must not leave PLAY dead.
            self.assertEqual(root, base / "release" / "1.26.44.3")

    def test_a_build_on_disk_starts_once_the_index_stops_listing_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _write_store_game(base / "release" / "1.26.30.5")

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "install") as install, \
                    mock.patch.object(games, "warn") as warned:
                root = games.install_game(self._edition(), "1.26.30.5")

            self.assertEqual(root, base / "release" / "1.26.30.5")
            install.assert_not_called()
            warned.assert_not_called()

    def test_a_build_on_disk_starts_with_the_index_out_of_reach(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _write_store_game(base / "release" / "1.26.42.1")

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games, "list_versions",
                                      side_effect=BolError("offline")), \
                    mock.patch.object(games.xodus, "install") as install:
                root = games.install_game(self._edition(), "1.26.42.1")

            self.assertEqual(root, base / "release" / "1.26.42.1")
            install.assert_not_called()

    def test_an_empty_catalogue_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(games, "GAMES", Path(tmp)), \
                mock.patch.object(games, "list_versions", return_value=[]), \
                self.assertRaises(BolError):
            games.install_game(self._edition())

    def test_an_install_from_before_the_store_switch_still_starts(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            # The pre-Store layout is GAMES/<version-tag>/, not
            # GAMES/<edition>/<version>/.
            legacy = _write_game(base / "1.26.42.1" / "Microsoft.MinecraftUWP")
            self.settings["game_dir"] = str(legacy)

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(
                        games.xodus, "install",
                        side_effect=BolError("downloader not published")):
                root = games.install_game(self._edition())

            # An upgrade must not strand a player on a game they already have.
            self.assertEqual(root, legacy)

    def test_being_signed_out_is_surfaced_not_swallowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            legacy = _write_game(base / "1.26.42.1" / "Microsoft.MinecraftUWP")
            self.settings["game_dir"] = str(legacy)

            # NotSignedIn is a BolError, so the inherited-copy fallback would
            # otherwise eat it and the launcher would keep starting the old
            # build instead of offering the sign-in that would update it.
            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(
                        games.xodus, "install",
                        side_effect=games.xodus.NotSignedIn("sign in")), \
                    self.assertRaises(games.xodus.NotSignedIn):
                games.install_game(self._edition())

    def test_a_failed_download_with_nothing_installed_is_an_error(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(games, "GAMES", Path(tmp)), \
                mock.patch.object(games.xodus, "install",
                                  side_effect=BolError("no network")), \
                self.assertRaises(BolError):
            games.install_game(self._edition())

    def test_incomplete_tree_after_streaming_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            def truncated(url, dest, progress=None):
                Path(dest).mkdir(parents=True, exist_ok=True)
                (Path(dest) / "Minecraft.Windows.exe").write_bytes(b"MZ")

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "install",
                                      side_effect=truncated), \
                    self.assertRaises(BolError):
                games.install_game(self._edition())

    def _stop_first_download(self, base, said=None):
        """install_game() with a first download that stops halfway, as the
        launcher being closed or the computer turned off stops it: the
        executable and the manifest are written, and nothing after runs.
        Returns the options each download was asked for."""
        calls = []

        def download(url, dest, progress=None, **options):
            calls.append(options)
            _write_game(Path(dest))
            if len(calls) == 1:
                raise _Stopped()

        patches = [mock.patch.object(games, "GAMES", base),
                   mock.patch.object(games.xodus, "install",
                                     side_effect=download)]
        if said is not None:
            patches.append(said)
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            with self.assertRaises(_Stopped):
                games.install_game(self._edition(), "1.26.44.3")
        return calls

    def test_a_download_that_stopped_halfway_is_not_an_installed_build(self):
        # #524: xodus-cli writes a build one file at a time. A download that
        # stopped halfway left the executable and the manifest beside a part
        # of the rest, and a build whose executable is plain counted as
        # installed: PLAY said "already installed" and started a game
        # without its DLLs, which closed with c0000135 before any window.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dest = base / "release" / "1.26.44.3"
            self._stop_first_download(base)
            with mock.patch.object(games, "GAMES", base):
                self.assertIsNone(games._game_root(dest))
                self.assertEqual(games.installed_versions("release"), set())
                self.assertGreater(games.unfinished_install(dest)["since"], 0)

    def test_the_next_play_installs_it_again_in_the_same_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dest = base / "release" / "1.26.44.3"
            calls = self._stop_first_download(base)
            # What the folder got meanwhile: LeviLamina's mods.
            (dest / "mods" / "a-mod").mkdir(parents=True)
            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games, "info") as said, \
                    mock.patch.object(
                        games.xodus, "install",
                        side_effect=lambda url, folder, progress=None,
                        **options: (calls.append(options),
                                    _write_game(Path(folder)))):
                root = games.install_game(self._edition(), "1.26.44.3")
                self.assertEqual(games._game_root(dest), dest)
            self.assertEqual(root, dest)
            self.assertTrue((dest / "mods" / "a-mod").is_dir())
            self.assertFalse((dest / games._UNFINISHED_INSTALL).exists())
            record = json.loads(
                (dest / games._INSTALL_METADATA).read_text(encoding="utf-8"))
        # The second download is told to install the whole build again.
        self.assertEqual(calls, [{}, {"repair": True}])
        self.assertNotIn("repaired_missing", record)
        lines = [call.args[0] for call in said.call_args_list]
        self.assertNotIn("Minecraft for Windows 1.26.44.3 already installed",
                         lines)
        self.assertIn("Minecraft for Windows 1.26.44.3 is not complete (its "
                      "download stopped before the end): it is installed "
                      "again, in its own folder.", lines)

    def test_a_build_installed_before_the_mark_stays_installed(self):
        # Builds an earlier launcher installed carry no mark either way.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dest = _write_game(base / "release" / "1.26.44.3")
            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "install") as install:
                self.assertEqual(games._game_root(dest), dest)
                games.install_game(self._edition(), "1.26.44.3")
        install.assert_not_called()

    def test_an_install_that_wrote_nothing_leaves_no_folder(self):
        for failure in (games.xodus.NotSignedIn("sign in"),
                        BolError("no network"),
                        games.Cancelled("Download stopped.")):
            with self.subTest(failure=type(failure).__name__), \
                    tempfile.TemporaryDirectory() as tmp:
                base = Path(tmp)
                with mock.patch.object(games, "GAMES", base), \
                        mock.patch.object(games.xodus, "install",
                                          side_effect=failure), \
                        self.assertRaises(type(failure)):
                    games.install_game(self._edition(), "1.26.44.3")
                self.assertEqual(list((base / "release").iterdir()), [])

    def test_a_download_stopped_from_the_launcher_takes_its_folder(self):
        # Nothing of it can be resumed, and the build was not here before.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            def stopped(url, dest, progress=None):
                _write_game(Path(dest))
                raise games.Cancelled("Download stopped.")

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "install",
                                      side_effect=stopped), \
                    self.assertRaises(games.Cancelled):
                games.install_game(self._edition(), "1.26.44.3")
            self.assertEqual(list((base / "release").iterdir()), [])

    def test_stopping_a_repair_keeps_the_build_and_its_mark(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dest = base / "release" / "1.26.44.3"
            self._stop_first_download(base)
            (dest / "mods").mkdir()

            def stopped(url, folder, progress=None, **options):
                raise games.Cancelled("Download stopped.")

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "install",
                                      side_effect=stopped), \
                    self.assertRaises(games.Cancelled):
                games.install_game(self._edition(), "1.26.44.3")
            self.assertTrue((dest / "mods").is_dir())
            self.assertIsNotNone(games.unfinished_install(dest))

    def test_a_repair_drops_the_copies_its_download_made_redundant(self):
        # The download put the package's own file back over each one the
        # launcher had changed. A copy that is that file again goes, so the
        # setup that follows puts the launcher's file back as on a new
        # build: install_gdk_xbox_dlls() skips a DLL whose copy exists.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dest = base / "release" / "1.26.44.3"
            self._stop_first_download(base)
            (dest / "libHttpClient.GDK.dll").write_bytes(b"launcher's")
            (dest / "libHttpClient.GDK.dll.bol-orig").write_bytes(b"package's")
            hbui = dest / "data" / "gui" / "dist" / "hbui"
            hbui.mkdir(parents=True)
            (hbui / "index.js.bol-orig").write_bytes(b"not this file")

            def download(url, folder, progress=None, **options):
                _write_game(Path(folder))
                (Path(folder) / "libHttpClient.GDK.dll").write_bytes(
                    b"package's")
                (hbui / "index.js").write_bytes(b"the package's")

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.xodus, "install",
                                      side_effect=download):
                games.install_game(self._edition(), "1.26.44.3")
            self.assertFalse(
                (dest / "libHttpClient.GDK.dll.bol-orig").exists())
            # Not the file it sits beside: kept.
            self.assertTrue((hbui / "index.js.bol-orig").exists())

    def test_windows_update_builds_get_no_mark(self):
        # They are unpacked beside their folder and swapped in whole: a stop
        # leaves the folder as it was, and a mark on a build left untouched
        # would only download it again.
        edition = {"id": "education", "product": "9NBLGGH4R2R6",
                   "name": "Minecraft Education", "beta": False,
                   "source": "windows-update"}
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            seen = []

            def unpack(edition, entry, dest, progress=None):
                seen.append(sorted(path.name for path in base.rglob("*")))
                raise _Stopped()

            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games.wustore, "install",
                                      side_effect=unpack), \
                    self.assertRaises(_Stopped):
                games.install_game(edition, "1.26.44.3")
        self.assertEqual(seen, [["education"]])

    def test_a_build_missing_dlls_of_its_own_is_installed_again(self):
        # #524 as it reached the reporter: a build an earlier launcher left
        # without v8_libbase.dll, which its launch found missing.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            dest = _write_game(base / "release" / "1.26.44.3")
            calls = []
            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games, "info") as said, \
                    mock.patch.object(
                        games.xodus, "install",
                        side_effect=lambda url, folder, progress=None,
                        **options: (calls.append(options),
                                    _write_game(Path(folder)))):
                self.assertEqual(games.repair_missing_files(
                    dest, ["v8_libbase.dll"], mark=True), "pending")
                games.install_game(self._edition(), "1.26.44.3")
                self.assertEqual(games._game_root(dest), dest)
                # It did not bring the file back: another launch that finds
                # it missing downloads nothing more.
                self.assertEqual(games.repair_missing_files(
                    dest, ["V8_LIBBASE.DLL"], mark=True), "repeated")
                self.assertEqual(games._game_root(dest), dest)
        self.assertEqual(calls, [{"repair": True}])
        lines = [call.args[0] for call in said.call_args_list]
        self.assertIn("Minecraft for Windows 1.26.44.3 is not complete (its "
                      "last launch found v8_libbase.dll missing from it): it "
                      "is installed again, in its own folder.", lines)


class MissingFilesRepairTests(unittest.TestCase):
    """What a launch that found DLLs of the game's own missing does (#524)."""

    NAMES = ["v8_libbase.dll", "Microsoft.Xbox.Services.C.Thunks.dll"]

    @contextlib.contextmanager
    def _build(self, edition="release"):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            folder = _write_game(base / edition / "1.26.71.1")
            with mock.patch.object(games, "GAMES", base):
                yield folder

    def test_the_build_is_marked_for_the_next_play(self):
        with self._build() as folder:
            # Only looked at: nothing changes.
            self.assertIsNone(games.repair_missing_files(folder, self.NAMES))
            self.assertEqual(games._game_root(folder), folder)
            self.assertEqual(games.repair_missing_files(
                folder, self.NAMES, mark=True), "pending")
            self.assertIsNone(games._game_root(folder))
            self.assertEqual(games.unfinished_install(folder)["missing"],
                             ["Microsoft.Xbox.Services.C.Thunks.dll",
                              "v8_libbase.dll"])
            self.assertEqual(
                games.repair_missing_files(folder, self.NAMES), "pending")

    def test_the_games_own_folder_inside_the_build_marks_the_build(self):
        with self._build() as folder:
            game = _write_game(folder / "game")
            self.assertEqual(games.repair_missing_files(
                game, self.NAMES, mark=True), "pending")
            self.assertTrue((folder / games._UNFINISHED_INSTALL).is_file())
            self.assertIsNone(games._game_root(game))

    def test_a_file_that_is_in_the_folder_after_all_marks_nothing(self):
        with self._build() as folder:
            (folder / "sub").mkdir()
            (folder / "sub" / "V8_LIBBASE.DLL").write_bytes(b"MZ")
            self.assertIsNone(games.repair_missing_files(
                folder, self.NAMES, mark=True))
            self.assertIsNone(games.unfinished_install(folder))

    def test_what_a_new_download_did_not_bring_is_not_fetched_again(self):
        with self._build() as folder:
            games._write_install_record(
                folder, {"id": "release", "product": "9NBLGGH2JHXJ"},
                "1.26.71.1", "x", repaired_missing=self.NAMES)
            self.assertEqual(games.repair_missing_files(
                folder, self.NAMES[:1], mark=True), "repeated")
            self.assertIsNone(games.unfinished_install(folder))
            # Another file than those is another repair.
            self.assertEqual(games.repair_missing_files(
                folder, ["PlayFabCore.dll"], mark=True), "pending")

    def test_a_build_the_launcher_does_not_download_is_left_alone(self):
        # Windows Update's and wine-uwp's builds are installed whole, never
        # over themselves; a folder of the player's own is theirs.
        for edition in ("education", "uwp"):
            with self.subTest(edition=edition), \
                    self._build(edition) as folder:
                self.assertIsNone(games.repair_missing_files(
                    folder, self.NAMES, mark=True))
                self.assertIsNone(games.unfinished_install(folder))
        with tempfile.TemporaryDirectory() as tmp:
            own = _write_game(Path(tmp) / "mine")
            with mock.patch.object(games, "GAMES", Path(tmp) / "games"):
                self.assertIsNone(games.repair_missing_files(
                    own, self.NAMES, mark=True))
            self.assertFalse((own / games._UNFINISHED_INSTALL).exists())


class _Stopped(BaseException):
    """The process ending mid-download: nothing after it runs."""


class SelectionTests(unittest.TestCase):
    def test_managed_folder_records_edition_and_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            games_dir = base / "games"
            root = _write_game(games_dir / "preview" / "1.26.50.25")
            settings = {}

            with mock.patch.object(games, "GAMES", games_dir), \
                    mock.patch.object(games, "CONTENT", base / "content"), \
                    mock.patch.object(games, "load_settings",
                                      side_effect=lambda: dict(settings)), \
                    mock.patch.object(games, "save_settings",
                                      side_effect=settings.update):
                games.use_game_dir(root)

        self.assertEqual(settings["mc_edition"], "preview")
        self.assertEqual(settings["mc_version"], "1.26.50.25")
        # Also kept for that edition alone, so the launcher comes back to
        # it after another game was picked (#434).
        self.assertEqual(settings["edition_versions"],
                         {"preview": "1.26.50.25"})

    def test_imported_folder_leaves_the_selection_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            root = _write_game(base / "elsewhere")
            settings = {"mc_edition": "release"}

            with mock.patch.object(games, "GAMES", base / "games"), \
                    mock.patch.object(games, "CONTENT", base / "content"), \
                    mock.patch.object(games, "load_settings",
                                      side_effect=lambda: dict(settings)), \
                    mock.patch.object(games, "save_settings",
                                      side_effect=settings.update):
                games.use_game_dir(root)

        # A copy from outside the managed tree is not an edition; keeping the
        # previous choice would let the next setup reinstall over it.
        self.assertEqual(settings["mc_edition"], "release")
        # Its own build is still reported, from the manifest.
        self.assertEqual(settings["mc_version"], "1.26.33.1")

    def test_auto_selection_prefers_the_remembered_choice(self):
        edition, version = games._auto_selection(
            {"mc_edition": "preview", "mc_version": "1.26.50.25"})
        self.assertEqual(edition["id"], "preview")
        self.assertEqual(version, "1.26.50.25")

    def test_auto_selection_falls_back_to_the_stable_edition(self):
        edition, version = games._auto_selection({})
        self.assertFalse(edition["beta"])
        # No version means "whatever is newest", which install_game resolves.
        self.assertIsNone(version)


class ManifestVersionTests(unittest.TestCase):
    def test_appx_third_field_is_split_back_into_minor_patch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "AppxManifest.xml").write_text(
                '<Package><Identity Version="1.26.2004.0" /></Package>',
                encoding="utf-8")
            self.assertEqual(games.mc_version_str(root), "1.26.20.4")

    def test_a_three_digit_minor_keeps_all_three(self):
        # 1.21.120.4 is "1.21.12004.0" in its manifest; reading two digits for
        # the minor made it 1.21.12.4, a version that does not exist.
        for appx, mojang in (("1.21.12004.0", "1.21.120.4"),
                             ("1.21.13201.0", "1.21.132.1"),
                             ("1.26.5203.0", "1.26.52.3"),
                             ("1.26.301.0", "1.26.3.1")):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "appxmanifest.xml").write_text(
                    f'<Package><Identity Version="{appx}" /></Package>',
                    encoding="utf-8")
                self.assertEqual(games.mc_version_str(root), mojang, appx)

    def test_the_windows_10_beta_numbering_is_read_back(self):
        # 0.13 to 0.16 packed minor and patch into the second field: the
        # report said "Minecraft version 0.142.1" for 0.14.2.1 (#441).
        for appx, mojang in (("0.130.0.0", "0.13.0.0"), ("0.140.1.0", "0.14.0.1"),
                             ("0.142.1.0", "0.14.2.1"), ("0.154.1.0", "0.15.4.1"),
                             ("0.1510.0.0", "0.15.10.0"),
                             ("0.1600.5.0", "0.16.0.5"),
                             ("0.1601.0.0", "0.16.1.0")):
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "AppxManifest.xml").write_text(
                    f'<Package><Identity Version="{appx}" /></Package>',
                    encoding="utf-8")
                self.assertEqual(games.mc_version_str(root), mojang, appx)


class LegacyArchiveTests(unittest.TestCase):
    """#289: the zips launchers before 2.1 downloaded are not kept forever."""

    def test_the_old_game_archives_go_and_nothing_else_does(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            legacy = [
                "Microsoft.MinecraftUWP_1.26.4403.0_x64__8wekyb3d8bbwe.zip",
                "Microsoft.MinecraftWindowsBeta_1.26.5020.0_x64__8wekyb3d8"
                "bbwe.zip",
                "Microsoft.MinecraftUWP_1.26.4201.0_x64__8wekyb3d8bbwe.zip"
                ".part",
            ]
            kept = [
                "GDK-Proton-xuser-wow64-archs-native18.tar.gz",
                "xodus-cli-4615749c6e02-p4.tar.gz",
                "releases_mc_360001186971_100.json",
                "some-addon.zip",
                "auto-inject-0123456789abcdef.dll",
            ]
            for name in legacy + kept:
                (cache / name).write_bytes(b"12345")
            (cache / "minecraft-folder.zip").mkdir()
            with mock.patch.object(games, "info") as said:
                freed = games.prune_legacy_game_archives(cache)
            remaining = sorted(path.name for path in cache.iterdir())
        self.assertEqual(freed, 5 * len(legacy))
        self.assertEqual(remaining, sorted(kept + ["minecraft-folder.zip"]))
        self.assertIn("3 Minecraft archive(s)", said.call_args.args[0])

    def test_a_cache_with_nothing_to_remove_says_nothing(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(games, "info") as said:
            self.assertEqual(games.prune_legacy_game_archives(Path(tmp)), 0)
            self.assertEqual(
                games.prune_legacy_game_archives(Path(tmp) / "missing"), 0)
        said.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class UnfinishedDownloadTests(unittest.TestCase):
    def _part(self, folder, age):
        folder.mkdir(parents=True, exist_ok=True)
        part = folder / (games.xodus._DOWNLOAD_STAGE + ".part")
        part.write_bytes(os.urandom(4096))
        stamp = 1_000_000_000 - age
        os.utime(part, (stamp, stamp))
        return part

    def test_setup_spares_a_download_written_to_lately(self):
        # Setup removes the ones left a week or more, for when no build is
        # ever installed again; a recent one is there to be resumed.
        week = games.UNFINISHED_DOWNLOAD_AGE
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            recent = self._part(base / "release" / "1.26.44.3", week - 60)
            stale = self._part(base / "preview" / "1.26.50.20", week + 60)
            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games, "info") as said:
                freed = games.prune_unfinished_downloads(
                    max_age=week, now=1_000_000_000)
            self.assertTrue(recent.exists())
            self.assertFalse(stale.parent.exists())
        self.assertEqual(freed, 4096)
        said.assert_called_once_with(
            "Removed what an unfinished download of Minecraft Preview for "
            "Windows 1.26.50.20 left behind (4 KiB).")

    def test_a_folder_left_with_only_the_mark_of_an_install_goes(self):
        # An install stopped before it wrote anything of the build leaves
        # the mark it put on the folder alone in there (#524).
        week = games.UNFINISHED_DOWNLOAD_AGE
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            alone = base / "release" / "1.26.44.3"
            recent = base / "release" / "1.26.43.1"
            started = _write_game(base / "release" / "1.26.42.1")
            for folder, age in ((alone, week + 60), (recent, week - 60),
                                (started, week + 60)):
                folder.mkdir(parents=True, exist_ok=True)
                mark = folder / games._UNFINISHED_INSTALL
                mark.write_text("{}", encoding="utf-8")
                stamp = 1_000_000_000 - age
                os.utime(mark, (stamp, stamp))
            with mock.patch.object(games, "GAMES", base), \
                    mock.patch.object(games, "info") as said:
                freed = games.prune_unfinished_downloads(
                    max_age=week, now=1_000_000_000)
            self.assertFalse(alone.exists())
            self.assertTrue((recent / games._UNFINISHED_INSTALL).exists())
            # What it wrote is the next PLAY's to finish.
            self.assertTrue((started / games._UNFINISHED_INSTALL).exists())
        self.assertEqual(freed, 0)
        said.assert_not_called()

    def test_nothing_to_remove_says_nothing(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(games, "info") as said:
            base = Path(tmp)
            _write_game(base / "release" / "1.26.44.3")
            # A build from before the Store, its own empty folder included.
            (_write_game(base / "1.20.0") / "empty").mkdir()
            with mock.patch.object(games, "GAMES", base):
                self.assertEqual(games.prune_unfinished_downloads(), 0)
            with mock.patch.object(games, "GAMES", base / "missing"):
                self.assertEqual(games.prune_unfinished_downloads(), 0)
            self.assertTrue((base / "release" / "1.26.44.3").is_dir())
            self.assertTrue((base / "1.20.0" / "empty").is_dir())
        said.assert_not_called()


class InstalledBuildTests(unittest.TestCase):
    """What is on disk, and removing one of it (issue #214).

    Every build is downloaded into a folder of its own, which is what makes
    switching back to one instant -- and what makes them pile up: nothing but
    `rm -rf` ever removed one, so trying three builds cost three copies of a
    2.5 GiB game and the launcher never mentioned it.
    """

    @contextlib.contextmanager
    def _tree(self, settings=None):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            games_dir = base / "games"
            games_dir.mkdir(parents=True)
            store = dict(settings or {})
            with mock.patch.object(games, "GAMES", games_dir), \
                    mock.patch.object(games, "CONTENT", base / "content"), \
                    mock.patch.object(games, "load_settings",
                                      side_effect=lambda: dict(store)), \
                    mock.patch.object(games, "save_settings",
                                      side_effect=lambda new: (store.clear(),
                                                               store.update(new))):
                yield base, games_dir, store

    def test_every_downloaded_build_is_listed_newest_first(self):
        with self._tree() as (_base, games_dir, _settings):
            _write_store_game(games_dir / "release" / "1.26.42.1")
            _write_store_game(games_dir / "release" / "1.26.44.3")
            _write_game(games_dir / "preview" / "1.26.50.25")

            builds = games.installed_builds()

        self.assertEqual([b["version"] for b in builds],
                         ["1.26.50.25", "1.26.44.3", "1.26.42.1"])
        self.assertEqual({b["edition"] for b in builds}, {"release", "preview"})
        self.assertTrue(all(b["managed"] and b["playable"] for b in builds))

    def test_a_build_from_before_the_store_switch_is_listed_too(self):
        # games/<version>/, with no edition folder above it: the layout an
        # upgrade inherits. It is a real build and the one some players are
        # still on, so it is listed -- and it is removable, because it is the
        # copy that is most often the duplicate.
        with self._tree() as (_base, games_dir, _settings):
            _write_game(games_dir / "1.26.44.3")

            builds = games.installed_builds()

        self.assertEqual(len(builds), 1)
        self.assertTrue(builds[0]["legacy"])
        self.assertTrue(builds[0]["managed"])
        self.assertIsNone(builds[0]["edition"])

    def test_a_build_that_lost_its_package_is_listed_as_incomplete(self):
        with self._tree() as (_base, games_dir, _settings):
            _write_store_game(games_dir / "release" / "1.26.44.3",
                              package=False)

            builds = games.installed_builds()

        # It has an exe and a manifest and it cannot start (#216): saying so
        # is the difference between "remove this" and "download it again".
        self.assertFalse(builds[0]["playable"])

    def test_a_build_whose_install_did_not_finish_is_incomplete(self):
        # #524: what PLAY downloads again, in Settings ▸ Versions as such.
        with self._tree() as (_base, games_dir, _settings):
            folder = _write_game(games_dir / "release" / "1.26.71.1")
            (folder / games._UNFINISHED_INSTALL).write_text(
                "{}", encoding="utf-8")
            builds = games.installed_builds(with_size=False)
        self.assertEqual([b["version"] for b in builds], ["1.26.71.1"])
        self.assertFalse(builds[0]["playable"])

    def test_a_nested_build_uses_the_package_beside_its_executable(self):
        with self._tree() as (_base, games_dir, settings):
            folder = games_dir / "release" / "1.26.44.3"
            root = _write_store_game(folder / "game", package=False)
            settings["game_dir"] = str(root)
            (folder / games.xodus.PACKAGE_CACHE).write_bytes(b"misplaced")
            builds = games.installed_builds(with_size=False)
            self.assertEqual([b["path"] for b in builds], [folder])
            self.assertTrue(builds[0]["in_use"])
            self.assertFalse(builds[0]["playable"])
            _write_store_game(root)
            self.assertTrue(games.installed_builds(with_size=False)[0]["playable"])

    def test_the_build_the_launcher_would_start_is_marked(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            games_dir = base / "games"
            root = _write_store_game(games_dir / "release" / "1.26.44.3")
            _write_store_game(games_dir / "release" / "1.26.42.1")
            settings = {"game_dir": str(root)}
            with mock.patch.object(games, "GAMES", games_dir), \
                    mock.patch.object(games, "CONTENT", base / "content"), \
                    mock.patch.object(games, "load_settings",
                                      return_value=settings):
                builds = games.installed_builds()

        in_use = [b["version"] for b in builds if b["in_use"]]
        self.assertEqual(in_use, ["1.26.44.3"])

    def test_a_folder_the_player_pointed_at_is_listed_but_not_ours(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            games_dir = base / "games"
            games_dir.mkdir(parents=True)
            elsewhere = _write_game(base / "somewhere" / "Minecraft")
            settings = {"game_dir": str(elsewhere)}
            with mock.patch.object(games, "GAMES", games_dir), \
                    mock.patch.object(games, "CONTENT", base / "content"), \
                    mock.patch.object(games, "load_settings",
                                      return_value=settings):
                builds = games.installed_builds()

        self.assertEqual(len(builds), 1)
        self.assertTrue(builds[0]["in_use"])
        self.assertFalse(builds[0]["managed"])

    def test_removing_a_build_frees_its_folder_and_nothing_else(self):
        with self._tree() as (base, games_dir, _settings):
            keep = _write_store_game(games_dir / "release" / "1.26.44.3")
            drop = _write_store_game(games_dir / "release" / "1.26.42.1")
            # Worlds and settings live in the prefix, beside the account that
            # made them -- never in a build folder. This is the promise every
            # "Remove" button in the launcher makes.
            worlds = base / "prefix" / "minecraftWorlds" / "my world"
            worlds.mkdir(parents=True)

            with mock.patch("bol.prefix._mc_running", return_value=False):
                freed = games.remove_build(drop)

            self.assertGreater(freed, 0)
            self.assertFalse(drop.exists())
            self.assertTrue(keep.exists())
            self.assertTrue(worlds.exists())

    def test_removing_the_build_in_use_takes_the_selection_with_it(self):
        with self._tree() as (base, games_dir, settings):
            root = _write_store_game(games_dir / "release" / "1.26.44.3")
            settings["game_dir"] = str(root)
            content = base / "content"
            content.symlink_to(root)
            with mock.patch.object(games, "CONTENT", content), \
                    mock.patch("bol.prefix._mc_running", return_value=False):
                games.remove_build(root)

            # A setting left pointing at a folder that is gone turns the next
            # PLAY into a launch failure instead of the download it should be.
            self.assertNotIn("game_dir", settings)
            self.assertFalse(content.is_symlink())

    def test_a_folder_outside_the_games_tree_is_never_removed(self):
        with self._tree() as (base, _games_dir, _settings):
            elsewhere = _write_game(base / "somewhere" / "Minecraft")

            with mock.patch("bol.prefix._mc_running", return_value=False), \
                    self.assertRaises(BolError):
                games.remove_build(elsewhere)

            self.assertTrue(elsewhere.exists())

    def test_the_games_folder_itself_is_never_removed(self):
        with self._tree() as (_base, games_dir, _settings):
            _write_store_game(games_dir / "release" / "1.26.44.3")

            with mock.patch("bol.prefix._mc_running", return_value=False), \
                    self.assertRaises(BolError):
                games.remove_build(games_dir)

            self.assertTrue(games_dir.exists())

    def test_nothing_is_removed_while_minecraft_is_running(self):
        with self._tree() as (_base, games_dir, _settings):
            root = _write_store_game(games_dir / "release" / "1.26.44.3")

            with mock.patch("bol.prefix._mc_running", return_value=True), \
                    self.assertRaises(BolError):
                games.remove_build(root)

            self.assertTrue(root.exists())

    def test_a_whole_edition_folder_is_never_removed(self):
        # games/<edition>/ holds every build of that edition and has exactly
        # the depth of the pre-Store layout, so it is the one path a check on
        # depth alone would wave through.
        with self._tree() as (_base, games_dir, _settings):
            _write_store_game(games_dir / "release" / "1.26.44.3")

            with mock.patch("bol.prefix._mc_running", return_value=False), \
                    self.assertRaises(BolError):
                games.remove_build(games_dir / "release")

            self.assertTrue((games_dir / "release" / "1.26.44.3").exists())

    def test_a_folder_that_holds_no_build_is_left_alone(self):
        with self._tree() as (_base, games_dir, _settings):
            stray = games_dir / "release" / "notes"
            stray.mkdir(parents=True)
            (stray / "readme.txt").write_text("mine", encoding="utf-8")

            with mock.patch("bol.prefix._mc_running", return_value=False), \
                    self.assertRaises(BolError):
                games.remove_build(stray)

            self.assertTrue(stray.exists())


class BuildsPilingUpAreMentionedTests(unittest.TestCase):
    """A download never removes the build it follows, and nothing said so.

    That is the right behaviour -- it is what makes going back to a build
    instant -- but it was completely silent, so a few version changes quietly
    became 10 GiB and the launcher read as downloading Minecraft over and
    over (issue #214).
    """

    def setUp(self):
        patcher = mock.patch.object(games.xodus, "version_catalogue",
                                    side_effect=lambda _e, **k: list(_CATALOGUE))
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def _edition():
        return {"id": "release", "product": "9NBLGGH2JHXJ",
                "name": "Minecraft for Windows", "beta": False}

    def _install(self, base, version):
        def fake_install(_url, dest, progress=None):
            _write_game(Path(dest))

        said = []
        with mock.patch.object(games, "GAMES", base), \
                mock.patch.object(games, "info", side_effect=said.append), \
                mock.patch.object(games, "load_settings", return_value={}), \
                mock.patch.object(games.xodus, "install",
                                  side_effect=fake_install):
            games.install_game(self._edition(), version)
        return said

    def test_the_builds_left_behind_are_named_after_a_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _write_game(base / "release" / "1.26.42.1")

            said = self._install(base, "1.26.44.3")

        mention = [line for line in said if "still installed" in line]
        self.assertEqual(len(mention), 1)
        self.assertIn("Settings ▸ Versions", mention[0])

    def test_the_first_build_is_not_talked_about(self):
        with tempfile.TemporaryDirectory() as tmp:
            said = self._install(Path(tmp), "1.26.44.3")

        self.assertFalse([line for line in said if "still installed" in line])


class ReplacedBuildTests(unittest.TestCase):
    """"Keep Minecraft up to date" deletes the build PLAY moved away from."""

    @contextlib.contextmanager
    def _tree(self, other_profile_game_dir=None, shortcuts=()):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            games_dir = base / "games"
            new = _write_store_game(games_dir / "release" / "1.26.63.1")
            old = _write_store_game(games_dir / "release" / "1.26.60.5")
            store = {"game_dir": str(new)}
            profiles = base / "profiles"
            listed = []
            if other_profile_game_dir is not None:
                (profiles / "server").mkdir(parents=True)
                (profiles / "server" / "settings.json").write_text(
                    json.dumps({"game_dir": str(other_profile_game_dir(
                        games_dir))}), encoding="utf-8")
                listed = [{"name": "Server", "slug": "server",
                           "path": str(profiles / "server")}]
            with mock.patch.object(games, "GAMES", games_dir), \
                    mock.patch.object(games, "CONTENT", base / "content"), \
                    mock.patch.object(games, "load_settings",
                                      side_effect=lambda: dict(store)), \
                    mock.patch.object(games, "save_settings",
                                      side_effect=lambda new: (
                                          store.clear(), store.update(new))), \
                    mock.patch("bol.profiles.profiles_root",
                               return_value=profiles), \
                    mock.patch("bol.profiles.list_profiles",
                               return_value=listed), \
                    mock.patch("bol.shortcuts.load",
                               return_value=list(shortcuts)), \
                    mock.patch("bol.prefix._mc_running", return_value=False):
                yield base, games_dir, new, old

    def test_the_replaced_build_goes_and_the_worlds_stay(self):
        with self._tree() as (base, games_dir, new, old):
            worlds = base / "prefix" / "minecraftWorlds" / "my world"
            worlds.mkdir(parents=True)
            preview = _write_store_game(games_dir / "preview" / "1.26.50.25")

            removed = games.remove_replaced_builds(new)

            self.assertEqual(removed, ["1.26.60.5"])
            self.assertFalse(old.exists())
            self.assertTrue(new.exists())
            self.assertTrue(worlds.exists())
            # Another edition is not what this build replaced.
            self.assertTrue(preview.exists())

    def test_a_newer_build_is_never_removed(self):
        with self._tree() as (_base, _games_dir, new, old):
            self.assertEqual(games.remove_replaced_builds(old), [])
            self.assertTrue(new.exists())

    def test_a_build_with_mods_is_kept(self):
        with self._tree() as (_base, _games_dir, new, old):
            (old / "mods" / "MyMod").mkdir(parents=True)

            self.assertEqual(games.remove_replaced_builds(new), [])
            self.assertTrue(old.exists())

    def test_a_build_another_profile_plays_is_kept(self):
        def held(games_dir):
            return games_dir / "release" / "1.26.60.5"

        with self._tree(other_profile_game_dir=held) as (
                _base, _games_dir, new, old):
            self.assertEqual(games.remove_replaced_builds(new), [])
            self.assertTrue(old.exists())

    def test_a_build_a_shortcut_starts_is_kept(self):
        shortcut = {"edition": "release", "version": "1.26.60.5"}
        with self._tree(shortcuts=[shortcut]) as (
                _base, _games_dir, new, old):
            self.assertEqual(games.remove_replaced_builds(new), [])
            self.assertTrue(old.exists())

    def test_an_imported_copy_removes_nothing(self):
        with self._tree() as (base, _games_dir, _new, old):
            elsewhere = _write_game(base / "somewhere" / "Minecraft")

            self.assertEqual(games.remove_replaced_builds(elsewhere), [])
            self.assertTrue(old.exists())

    def test_a_running_game_only_leaves_the_build_in_place(self):
        with self._tree() as (_base, _games_dir, new, old), \
                mock.patch("bol.prefix._mc_running", return_value=True):
            self.assertEqual(games.remove_replaced_builds(new), [])
            self.assertTrue(old.exists())

    def test_only_bedrock_is_kept_up_to_date(self):
        on = {"auto_update_game": True}
        self.assertTrue(games.keeps_up_to_date("release", on))
        self.assertTrue(games.keeps_up_to_date("preview", on))
        for edition_id in ("uwp", "dungeons", "education", "unknown"):
            self.assertFalse(games.keeps_up_to_date(edition_id, on))
        self.assertFalse(games.keeps_up_to_date("release", {}))
