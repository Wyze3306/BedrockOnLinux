"""Regression tests for managed WineGDK engine installation and updates."""

import io
import hashlib
import os
import shutil
import sys
import tarfile
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from bol import proton, util, winegdk
from bol.log import BolError


class ManagedProtonTests(unittest.TestCase):
    def test_legacy_canonical_winegdk_path_is_not_custom(self):
        canonical = Path("/tmp/bol-managed/GDK-Proton-xuser")
        settings = {
            "proton_source": "winegdk",
            "proton_dir": str(canonical),
            "proton_url": "https://legacy.invalid/engine.tar.gz",
        }
        with mock.patch.object(proton, "WINEGDK_OUT", canonical), \
                mock.patch.object(proton, "load_settings", return_value=settings):
            self.assertFalse(proton.custom_proton())

    def test_canonical_path_without_source_is_migrated_as_managed(self):
        canonical = Path("/tmp/bol-managed/GDK-Proton-xuser")
        with mock.patch.object(proton, "WINEGDK_OUT", canonical), \
                mock.patch.object(
                    proton, "load_settings",
                    return_value={"proton_dir": str(canonical)}):
            self.assertFalse(proton.custom_proton())

    def test_managed_engine_keeps_relaxed_binary_patching(self):
        with tempfile.TemporaryDirectory() as td:
            canonical = Path(td) / "GDK-Proton-xuser"
            canonical.mkdir()
            with mock.patch.object(proton, "WINEGDK_OUT", canonical), \
                    mock.patch.object(proton, "die") as die, \
                    mock.patch.object(proton, "warn") as warn:
                proton.patch_proton(canonical, strict=True)

        die.assert_not_called()
        warn.assert_called_once()


class WineGDKInstallTests(unittest.TestCase):
    REV = "wow64-archs-r12"

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)
        self.proton_dir = self.base / "proton"
        self.engine = self.proton_dir / "GDK-Proton-xuser"
        self.cache = self.base / "cache"
        self.validator = mock.Mock(name="validate_engine_manifest")
        fake_vkd3d = types.ModuleType("bol.vkd3d")
        fake_vkd3d.validate_engine_manifest = self.validator

        self._patches = [
            mock.patch.object(winegdk, "PROTON_DIR", self.proton_dir),
            mock.patch.object(winegdk, "WINEGDK_OUT", self.engine),
            mock.patch.object(winegdk, "CACHE", self.cache),
            mock.patch.object(winegdk, "WINEGDK_BUILD_REV", self.REV),
            mock.patch.object(winegdk, "WINEGDK_ARCHIVE_SHA256", "0" * 64),
            mock.patch.dict(sys.modules, {"bol.vkd3d": fake_vkd3d}),
            mock.patch.dict(os.environ, {"BOL_ENGINE_ARCHIVE": ""}),
        ]
        for patcher in self._patches:
            patcher.start()

    def tearDown(self):
        for patcher in reversed(self._patches):
            patcher.stop()
        self._td.cleanup()

    def _write_engine(self, root, marker):
        root.mkdir(parents=True, exist_ok=True)
        (root / "files").mkdir()
        (root / "proton").write_text(marker)

    def _archive(self, name="engine.tar.gz", marker="new"):
        source = self.base / (name + "-source") / "GDK-Proton-xuser"
        self._write_engine(source, marker)
        archive = self.base / name
        with tarfile.open(archive, "w:gz") as tf:
            tf.add(source, arcname=source.name)
        winegdk.WINEGDK_ARCHIVE_SHA256 = hashlib.sha256(
            archive.read_bytes()).hexdigest()
        return archive

    def test_archive_path_escape_is_rejected(self):
        archive = self.base / "escape.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            member = tarfile.TarInfo("../outside-engine")
            payload = b"escape"
            member.size = len(payload)
            tf.addfile(member, io.BytesIO(payload))
        destination = self.base / "extract"
        destination.mkdir()

        with tarfile.open(archive) as tf, self.assertRaises(
                (tarfile.TarError, ValueError)):
            winegdk._extract_archive(tf, destination)
        self.assertFalse((self.base / "outside-engine").exists())

    def test_archive_symlink_escape_is_rejected(self):
        archive = self.base / "symlink-escape.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            member = tarfile.TarInfo("engine/escape")
            member.type = tarfile.SYMTYPE
            member.linkname = "../../outside-engine"
            tf.addfile(member)
        destination = self.base / "extract"
        destination.mkdir()

        with tarfile.open(archive) as tf, self.assertRaisesRegex(
                ValueError, "unsafe symlink"):
            winegdk._extract_archive(tf, destination)

    def test_archive_member_below_symlink_is_rejected(self):
        archive = self.base / "nested-symlink.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            link = tarfile.TarInfo("engine/link")
            link.type = tarfile.SYMTYPE
            link.linkname = "target"
            tf.addfile(link)
            payload = b"must not be written through a link"
            nested = tarfile.TarInfo("engine/link/file")
            nested.size = len(payload)
            tf.addfile(nested, io.BytesIO(payload))
        destination = self.base / "extract"
        destination.mkdir()

        with tarfile.open(archive) as tf, self.assertRaisesRegex(
                ValueError, "nested below a symlink"):
            winegdk._extract_archive(tf, destination)

    def test_archive_hardlink_is_rejected_on_every_python_version(self):
        archive = self.base / "hardlink.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            payload = b"target"
            target = tarfile.TarInfo("engine/target")
            target.size = len(payload)
            tf.addfile(target, io.BytesIO(payload))
            link = tarfile.TarInfo("engine/link")
            link.type = tarfile.LNKTYPE
            link.linkname = "engine/target"
            tf.addfile(link)
        destination = self.base / "extract"
        destination.mkdir()

        with tarfile.open(archive) as tf, self.assertRaisesRegex(
                ValueError, "unsupported entry"):
            winegdk._extract_archive(tf, destination)

    def test_wire_removes_legacy_custom_fields(self):
        settings = {
            "proton_dir": str(self.engine),
            "proton_url": "https://legacy.invalid/engine.tar.gz",
            "winegdk_built": "prebuilt:old",
        }
        with mock.patch.object(winegdk, "load_settings", return_value=settings), \
                mock.patch.object(winegdk, "save_settings") as save, \
                mock.patch.object(winegdk, "patch_proton"):
            self.assertEqual(winegdk._wire_winegdk(), self.engine)

        saved = save.call_args.args[0]
        self.assertEqual(saved["proton_source"], "winegdk")
        self.assertEqual(saved["proton"], str(self.engine))
        self.assertNotIn("proton_dir", saved)
        self.assertNotIn("proton_url", saved)

    def test_local_archive_is_validated_and_activated_without_network(self):
        self._write_engine(self.engine, "old")
        archive = self._archive(marker="new")

        with mock.patch.dict(os.environ, {"BOL_ENGINE_ARCHIVE": str(archive)}), \
                mock.patch.object(winegdk, "download") as download:
            installed = winegdk._install_prebuilt_winegdk(force=True)

        self.assertTrue(installed)
        self.assertEqual((self.engine / "proton").read_text(), "new")
        self.assertTrue(archive.is_file(), "force must not delete a local archive")
        download.assert_not_called()
        self.assertEqual(self.validator.call_count, 1)
        self.assertEqual(self.validator.call_args.args[1], self.REV)
        self.assertTrue(self.validator.call_args.kwargs["enforce_pins"])

    def test_appimage_automatically_uses_exact_sibling_engine(self):
        asset = f"GDK-Proton-xuser-{self.REV}.tar.gz"
        archive = self._archive(name=asset, marker="sibling-r12")
        appimage = self.base / "BedrockOnLinux-1.3.0-x86_64.AppImage"
        appimage.write_bytes(b"fixture")

        with mock.patch.dict(
                os.environ,
                {"BOL_ENGINE_ARCHIVE": "", "APPIMAGE": str(appimage)}), \
                mock.patch.object(winegdk, "download") as download:
            installed = winegdk._install_prebuilt_winegdk()

        self.assertTrue(installed)
        self.assertEqual((self.engine / "proton").read_text(), "sibling-r12")
        self.assertEqual(archive.parent, appimage.parent)
        download.assert_not_called()

    def test_remote_download_ignores_stale_release_metadata(self):
        fresh = self._archive(name="fresh.tar.gz", marker="fresh")
        asset = f"GDK-Proton-xuser-{self.REV}.tar.gz"
        stale_metadata = self.cache / (
            "releases_Wyze3306_BedrockOnLinux_30.json")
        stale_metadata.parent.mkdir(parents=True)
        stale_metadata.write_text(
            '[{"tag_name":"engine-old","assets":[]}]',
            encoding="utf-8",
        )

        def download_fresh(_url, dest, _label, **_kwargs):
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(fresh, dest)

        with mock.patch.object(
                winegdk, "download",
                side_effect=download_fresh) as download:
            installed = winegdk._install_prebuilt_winegdk()

        self.assertTrue(installed)
        # The launcher's file store first (docs/release-files.md).
        download.assert_called_once_with(
            "https://github.com/Wyze3306/BedrockOnLinux/releases/download/"
            f"files/{asset}",
            self.cache / asset,
            "Game engine",
            missing_ok=True,
            progress=None,
        )
        self.assertEqual((self.engine / "proton").read_text(), "fresh")
        self.assertTrue(stale_metadata.is_file())

    def test_an_engine_missing_from_the_store_comes_from_its_own_release(self):
        fresh = self._archive(name="fresh.tar.gz", marker="fresh")
        asset = f"GDK-Proton-xuser-{self.REV}.tar.gz"
        base = "https://github.com/Wyze3306/BedrockOnLinux/releases/download"
        urls = []

        def store_is_empty(url, dest, _label, missing_ok=False, **_kwargs):
            urls.append((url, missing_ok))
            if "/files/" in url:
                raise util.AssetMissing(url)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(fresh, dest)

        with mock.patch.object(winegdk, "download",
                               side_effect=store_is_empty):
            installed = winegdk._install_prebuilt_winegdk()

        self.assertTrue(installed)
        self.assertEqual(urls, [
            (f"{base}/files/{asset}", True),
            (f"{base}/engine-{self.REV}/{asset}", False),
        ])
        self.assertEqual((self.engine / "proton").read_text(), "fresh")

    def test_an_engine_published_nowhere_asks_for_a_newer_launcher(self):
        """A pinned engine removed from GitHub never comes back by retrying,
        so the player is told to update the launcher, not to check the
        network (#400)."""
        def gone(url, _dest, _label, **_kwargs):
            raise util.AssetMissing(url)

        with mock.patch.object(winegdk, "download", side_effect=gone), \
                mock.patch.object(winegdk, "_UNPUBLISHED_REVS", set()), \
                mock.patch.object(winegdk, "load_settings", return_value={}), \
                mock.patch.object(winegdk, "warn"):
            with self.assertRaises(BolError) as raised:
                winegdk.ensure_winegdk()

        message = str(raised.exception)
        self.assertIn("not published any more", message)
        self.assertIn("Update BedrockOnLinux", message)
        self.assertIn("/releases", message)
        self.assertNotIn("Connect to the network", message)

    CHOSEN = "wow64-archs-r13"

    def _chosen_download(self, archive, checksum=None, missing=False):
        """A fake download of the chosen revision and its sidecar."""
        asset = f"GDK-Proton-xuser-{self.CHOSEN}.tar.gz"
        digest = checksum or hashlib.sha256(archive.read_bytes()).hexdigest()
        urls = []

        def fetch(url, dest, _label, missing_ok=False, **_kwargs):
            urls.append(url)
            if missing:
                raise util.AssetMissing(url)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if url.endswith(".sha256"):
                dest.write_text(f"{digest}  {asset}\n", encoding="ascii")
            else:
                shutil.copyfile(archive, dest)
        return fetch, urls, asset

    def test_a_chosen_engine_is_checked_against_its_published_sha256(self):
        archive = self._archive(marker="chosen")
        fetch, urls, asset = self._chosen_download(archive)
        settings = {"engine_rev": self.CHOSEN}
        eng = winegdk.engine_for("x86_64", settings=settings)
        self.assertFalse(eng.reviewed)

        with mock.patch.object(winegdk, "download", side_effect=fetch):
            installed = winegdk._install_prebuilt_winegdk(eng=eng)

        self.assertTrue(installed)
        base = ("https://github.com/Wyze3306/BedrockOnLinux/releases/"
                "download/files/")
        self.assertEqual(urls, [base + asset + ".sha256", base + asset])
        self.assertEqual((self.engine / "proton").read_text(), "chosen")
        self.assertEqual(self.validator.call_args.args[1], self.CHOSEN)
        self.assertFalse(self.validator.call_args.kwargs["enforce_pins"])
        self.assertFalse(self.validator.call_args.kwargs["reviewed"])
        self.assertFalse((self.cache / (asset + ".sha256")).exists())

    def test_a_chosen_engine_unlike_its_checksum_is_refused(self):
        self._write_engine(self.engine, "pinned")
        archive = self._archive(marker="tampered")
        fetch, _urls, asset = self._chosen_download(archive,
                                                    checksum="1" * 64)
        eng = winegdk.engine_for("x86_64",
                                 settings={"engine_rev": self.CHOSEN})

        with mock.patch.object(winegdk, "download", side_effect=fetch), \
                mock.patch.object(winegdk, "warn") as warn:
            installed = winegdk._install_prebuilt_winegdk(eng=eng)

        self.assertFalse(installed)
        self.assertIn("SHA-256 mismatch", warn.call_args.args[0])
        self.assertEqual((self.engine / "proton").read_text(), "pinned")
        self.assertFalse((self.cache / asset).exists())

    def test_a_chosen_engine_that_cannot_be_had_gives_way_to_the_pinned(self):
        """The player is never left without an engine, and is told."""
        self._write_engine(self.engine, "pinned")
        fetch, _urls, _asset = self._chosen_download(self.base / "none",
                                                     checksum="1" * 64,
                                                     missing=True)

        def validate(_root, rev, **_kwargs):
            if rev != self.REV:
                raise BolError("Game engine revision mismatch")

        self.validator.side_effect = validate
        settings = {"engine_rev": self.CHOSEN}
        with mock.patch.object(winegdk, "download", side_effect=fetch), \
                mock.patch.object(winegdk, "_UNPUBLISHED_REVS", set()), \
                mock.patch.object(winegdk, "load_settings",
                                  return_value=settings), \
                mock.patch.object(winegdk, "save_settings"), \
                mock.patch.object(winegdk, "patch_proton"), \
                mock.patch.object(winegdk, "info"), \
                mock.patch.object(winegdk, "warn") as warn:
            wired = winegdk.ensure_winegdk()

        self.assertEqual(wired, self.engine)
        self.assertEqual((self.engine / "proton").read_text(), "pinned")
        said = " ".join(call.args[0] for call in warn.call_args_list)
        self.assertIn(f"chosen in Settings ({self.CHOSEN}) is not used", said)
        self.assertIn("it is not published", said)
        self.assertIn(f"recommended one ({self.REV})", said)

    def test_another_revision_is_an_update_not_a_damaged_engine(self):
        """Switching to or from a chosen engine, or a launcher update, says
        which engine replaces which, without a warning."""
        self._write_engine(self.engine, "chosen")
        (self.engine / "engine-manifest.json").write_text(
            '{"schema": 1, "build_rev": "%s"}' % self.CHOSEN,
            encoding="utf-8")
        archive = self._archive(name=f"GDK-Proton-xuser-{self.REV}.tar.gz",
                                marker="pinned")

        def validate(root, rev, **_kwargs):
            if root == self.engine and \
                    (root / "proton").read_text() == "chosen":
                raise BolError("Game engine revision mismatch")

        self.validator.side_effect = validate

        def fetch(_url, dest, _label, **_kwargs):
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(archive, dest)

        with mock.patch.object(winegdk, "download", side_effect=fetch), \
                mock.patch.object(winegdk, "load_settings", return_value={}), \
                mock.patch.object(winegdk, "save_settings"), \
                mock.patch.object(winegdk, "patch_proton"), \
                mock.patch.object(winegdk, "info") as info, \
                mock.patch.object(winegdk, "warn") as warn:
            winegdk.ensure_winegdk()

        self.assertEqual((self.engine / "proton").read_text(), "pinned")
        warn.assert_not_called()
        said = [call.args[0] for call in info.call_args_list]
        self.assertIn(
            f"Updating the game engine {self.CHOSEN} → {self.REV} …", said)

    def test_the_archives_of_the_pinned_and_chosen_engines_are_kept(self):
        with mock.patch.object(winegdk, "load_settings",
                               return_value={"engine_rev": self.CHOSEN}):
            names = winegdk._current_archive_names()
        self.assertIn(f"GDK-Proton-xuser-{self.REV}.tar.gz", names)
        self.assertIn(f"GDK-Proton-xuser-{self.CHOSEN}.tar.gz", names)

    def test_an_unreachable_engine_still_asks_to_retry(self):
        def offline(url, _dest, _label, **_kwargs):
            raise OSError("Network is unreachable")

        with mock.patch.object(winegdk, "download", side_effect=offline), \
                mock.patch.object(winegdk, "_UNPUBLISHED_REVS", set()), \
                mock.patch.object(winegdk, "load_settings", return_value={}), \
                mock.patch.object(winegdk, "warn"):
            with self.assertRaisesRegex(BolError, "Connect to the network"):
                winegdk.ensure_winegdk()

    def test_download_prunes_the_archives_of_other_engine_revisions(self):
        """An update must not need room for every engine it ever installed."""
        fresh = self._archive(name="fresh.tar.gz", marker="fresh")
        asset = f"GDK-Proton-xuser-{self.REV}.tar.gz"
        self.cache.mkdir(parents=True)
        stale = [
            self.cache / "GDK-Proton-xuser-wow64-archs-native13.tar.gz",
            self.cache / "GDK-Proton-xuser-wow64-archs-native17.tar.gz",
            self.cache / "GDK-Proton-xuser-wow64-archs-native17.tar.gz.part",
        ]
        kept = [
            self.cache / "umu-launcher-1.2.9-zipapp.tar",
            self.cache / "gdk-links.json",
            self.cache / "GDK-Proton-xuser-notes.txt",
        ]
        for path in stale + kept:
            path.write_bytes(b"cached")

        def download_fresh(_url, dest, _label, **_kwargs):
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(fresh, dest)

        with mock.patch.object(winegdk, "download",
                               side_effect=download_fresh), \
                mock.patch.object(winegdk, "info") as said:
            installed = winegdk._install_prebuilt_winegdk()

        self.assertTrue(installed)
        for path in stale:
            self.assertFalse(path.exists(), path.name)
        for path in kept:
            self.assertTrue(path.exists(), path.name)
        self.assertTrue((self.cache / asset).is_file())
        self.assertTrue(any("older game engines" in call.args[0]
                            for call in said.call_args_list))

    def test_download_keeps_the_pinned_archive_it_can_reuse(self):
        archive = self._archive(name="cached.tar.gz", marker="cached")
        asset = f"GDK-Proton-xuser-{self.REV}.tar.gz"
        self.cache.mkdir(parents=True)
        shutil.copyfile(archive, self.cache / asset)
        old = self.cache / "GDK-Proton-xuser-wow64-archs-native16.tar.gz"
        old.write_bytes(b"old")

        with mock.patch.object(winegdk, "download") as download:
            installed = winegdk._install_prebuilt_winegdk()

        self.assertTrue(installed)
        download.assert_not_called()
        self.assertTrue((self.cache / asset).is_file())
        self.assertFalse(old.exists())

    def test_a_local_archive_leaves_the_cache_alone(self):
        archive = self._archive(marker="local")
        self.cache.mkdir(parents=True)
        old = self.cache / "GDK-Proton-xuser-wow64-archs-native16.tar.gz"
        old.write_bytes(b"old")

        with mock.patch.dict(os.environ, {"BOL_ENGINE_ARCHIVE": str(archive)}):
            installed = winegdk._install_prebuilt_winegdk()

        self.assertTrue(installed)
        self.assertTrue(old.exists())

    def test_force_deletes_cached_archive_and_downloads_again(self):
        self._write_engine(self.engine, "old")
        fresh = self._archive(name="fresh.tar.gz", marker="fresh")
        asset = f"GDK-Proton-xuser-{self.REV}.tar.gz"
        cached = self.cache / asset
        cached.parent.mkdir(parents=True)
        cached.write_bytes(b"stale cached bytes")
        cached.with_suffix(cached.suffix + ".part").write_bytes(b"stale part")

        def download_fresh(_url, dest, _label, **_kwargs):
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(fresh, dest)

        with mock.patch.object(winegdk, "download",
                               side_effect=download_fresh) as download:
            installed = winegdk._install_prebuilt_winegdk(force=True)

        self.assertTrue(installed)
        download.assert_called_once()
        self.assertFalse(cached.with_suffix(cached.suffix + ".part").exists())
        self.assertEqual((self.engine / "proton").read_text(), "fresh")

    def test_remote_download_failure_keeps_current_engine(self):
        self._write_engine(self.engine, "known-good")

        with mock.patch.object(
                winegdk, "download",
                side_effect=OSError("simulated network failure")):
            installed = winegdk._install_prebuilt_winegdk(force=True)

        self.assertFalse(installed)
        self.assertEqual((self.engine / "proton").read_text(), "known-good")
        self.validator.assert_not_called()

    def test_manifest_failure_keeps_current_engine(self):
        self._write_engine(self.engine, "known-good")
        archive = self._archive(marker="bad-update")
        self.validator.side_effect = ValueError("wrong vkd3d version")

        with mock.patch.dict(os.environ, {"BOL_ENGINE_ARCHIVE": str(archive)}):
            installed = winegdk._install_prebuilt_winegdk(force=True)

        self.assertFalse(installed)
        self.assertEqual((self.engine / "proton").read_text(), "known-good")
        self.assertFalse(self.engine.with_name(
            "." + self.engine.name + ".rollback").exists())

    def test_archive_hash_mismatch_keeps_current_engine(self):
        self._write_engine(self.engine, "known-good")
        archive = self._archive(marker="untrusted-update")
        winegdk.WINEGDK_ARCHIVE_SHA256 = "0" * 64

        with mock.patch.dict(os.environ, {"BOL_ENGINE_ARCHIVE": str(archive)}):
            installed = winegdk._install_prebuilt_winegdk(force=True)

        self.assertFalse(installed)
        self.assertEqual((self.engine / "proton").read_text(), "known-good")
        self.assertTrue(archive.is_file(), "a local candidate belongs to the user")
        self.validator.assert_not_called()

    def test_activation_failure_rolls_back_current_engine(self):
        self._write_engine(self.engine, "known-good")
        candidate = self.base / "candidate"
        self._write_engine(candidate, "candidate")
        original_replace = Path.replace

        def fail_candidate(path, target):
            if path == candidate:
                raise OSError("simulated rename failure")
            return original_replace(path, target)

        with mock.patch.object(Path, "replace", autospec=True,
                               side_effect=fail_candidate):
            with self.assertRaises(OSError):
                winegdk._activate_engine_locked(candidate)

        self.assertEqual((self.engine / "proton").read_text(), "known-good")
        self.assertTrue(candidate.exists())
        self.assertFalse(self.engine.with_name(
            "." + self.engine.name + ".rollback").exists())

    def test_rollback_cleanup_failure_does_not_reject_active_candidate(self):
        self._write_engine(self.engine, "known-good")
        candidate = self.base / "candidate"
        self._write_engine(candidate, "candidate")
        rollback = self.engine.with_name(
            "." + self.engine.name + ".rollback")
        original_remove = winegdk.remove_path

        def fail_rollback_cleanup(path):
            if Path(path) == rollback:
                raise OSError("simulated cleanup failure")
            return original_remove(path)

        with mock.patch.object(
                winegdk, "remove_path", side_effect=fail_rollback_cleanup):
            winegdk._activate_engine_locked(candidate)

        self.assertEqual((self.engine / "proton").read_text(), "candidate")
        self.assertEqual((rollback / "proton").read_text(), "known-good")
        self.assertFalse(candidate.exists())

    def _accept_only_marker(self, accepted):
        def validate(root, _revision, **_kwargs):
            marker = (Path(root) / "proton").read_text()
            if marker != accepted:
                raise ValueError("manifest marker is " + marker)
        self.validator.side_effect = validate

    def test_offline_start_restores_valid_interrupted_rollback(self):
        rollback = self.engine.with_name(
            "." + self.engine.name + ".rollback")
        self._write_engine(rollback, "current-r11")
        self._accept_only_marker("current-r11")
        settings = {"winegdk_built": "prebuilt:" + self.REV}

        with mock.patch.object(winegdk, "load_settings",
                               return_value=settings), \
                mock.patch.object(winegdk, "_install_prebuilt_winegdk") \
                as install, \
                mock.patch.object(winegdk, "_wire_winegdk",
                                  return_value=self.engine):
            result = winegdk.ensure_winegdk()

        self.assertEqual(result, self.engine)
        self.assertEqual((self.engine / "proton").read_text(), "current-r11")
        self.assertFalse(rollback.exists())
        install.assert_not_called()

    def test_valid_active_engine_discards_stale_interrupted_rollback(self):
        self._write_engine(self.engine, "current-r11")
        rollback = self.engine.with_name(
            "." + self.engine.name + ".rollback")
        self._write_engine(rollback, "stale-r10")
        self._accept_only_marker("current-r11")
        settings = {"winegdk_built": "prebuilt:" + self.REV}

        with mock.patch.object(winegdk, "load_settings",
                               return_value=settings), \
                mock.patch.object(winegdk, "_install_prebuilt_winegdk") \
                as install, \
                mock.patch.object(winegdk, "_wire_winegdk",
                                  return_value=self.engine):
            result = winegdk.ensure_winegdk()

        self.assertEqual(result, self.engine)
        self.assertEqual((self.engine / "proton").read_text(), "current-r11")
        self.assertFalse(rollback.exists())
        install.assert_not_called()

    def test_valid_rollback_replaces_invalid_interrupted_active_tree(self):
        self._write_engine(self.engine, "corrupt-active")
        rollback = self.engine.with_name(
            "." + self.engine.name + ".rollback")
        self._write_engine(rollback, "current-r11")
        self._accept_only_marker("current-r11")
        settings = {"winegdk_built": "prebuilt:" + self.REV}

        with mock.patch.object(winegdk, "load_settings",
                               return_value=settings), \
                mock.patch.object(winegdk, "_install_prebuilt_winegdk") \
                as install, \
                mock.patch.object(winegdk, "_wire_winegdk",
                                  return_value=self.engine):
            result = winegdk.ensure_winegdk()

        self.assertEqual(result, self.engine)
        self.assertEqual((self.engine / "proton").read_text(), "current-r11")
        self.assertFalse(rollback.exists())
        install.assert_not_called()

    def test_invalid_active_and_rollback_are_preserved_until_replacement(self):
        self._write_engine(self.engine, "corrupt-active")
        rollback = self.engine.with_name(
            "." + self.engine.name + ".rollback")
        self._write_engine(rollback, "stale-r10")
        self._accept_only_marker("never")
        settings = {"winegdk_built": "prebuilt:" + self.REV}

        with mock.patch.object(winegdk, "load_settings",
                               return_value=settings), \
                mock.patch.object(winegdk, "_install_prebuilt_winegdk",
                                  return_value=False) as install:
            with self.assertRaises(BolError):
                winegdk.ensure_winegdk()

        self.assertEqual((self.engine / "proton").read_text(),
                         "corrupt-active")
        self.assertEqual((rollback / "proton").read_text(), "stale-r10")
        install.assert_called_once_with(
            None, force=False, eng=winegdk.engine_for("x86_64"))

    def test_unavailable_update_keeps_current_without_source_fallback(self):
        self._write_engine(self.engine, "known-good")
        settings = {"winegdk_built": "prebuilt:wow64-archs-r8"}
        with mock.patch.object(winegdk, "load_settings", return_value=settings), \
                mock.patch.object(winegdk, "_install_prebuilt_winegdk",
                                  return_value=False), \
                mock.patch.object(winegdk, "_wire_winegdk",
                                  return_value=self.engine) as wire:
            result = winegdk.ensure_winegdk(force=True)

        self.assertEqual(result, self.engine)
        self.assertEqual((self.engine / "proton").read_text(), "known-good")
        wire.assert_called_once_with(winegdk.engine_for("x86_64"))

    def test_matching_settings_do_not_hide_stale_installed_manifest(self):
        self._write_engine(self.engine, "stale-r10")
        settings = {"winegdk_built": "prebuilt:" + self.REV}
        self.validator.side_effect = ValueError("manifest has r10")

        with mock.patch.object(winegdk, "load_settings", return_value=settings), \
                mock.patch.object(winegdk, "_install_prebuilt_winegdk",
                                  return_value=False) as install, \
                mock.patch.object(winegdk, "_wire_winegdk",
                                  return_value=self.engine):
            with self.assertRaisesRegex(
                    BolError, "Flatpak and packaged-app users"):
                winegdk.ensure_winegdk()

        install.assert_called_once_with(
            None, force=False, eng=winegdk.engine_for("x86_64"))

    def test_valid_manifest_repairs_stale_settings_without_downloading(self):
        self._write_engine(self.engine, "current-r11")
        settings = {"winegdk_built": "prebuilt:wow64-archs-r10"}

        with mock.patch.object(winegdk, "load_settings", return_value=settings), \
                mock.patch.object(winegdk, "save_settings") as save, \
                mock.patch.object(winegdk, "_install_prebuilt_winegdk") as install, \
                mock.patch.object(winegdk, "_wire_winegdk",
                                  return_value=self.engine):
            result = winegdk.ensure_winegdk()

        self.assertEqual(result, self.engine)
        install.assert_not_called()
        self.validator.assert_called_once()
        self.assertEqual(save.call_args.args[0]["winegdk_built"],
                         "prebuilt:" + self.REV)


if __name__ == "__main__":
    unittest.main()
