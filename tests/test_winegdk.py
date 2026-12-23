"""Regression tests for managed WineGDK engine installation and updates."""

import errno
import hashlib
import io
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
            mock.patch.object(winegdk, "_INSTALL_FAILURES", {}),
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

    def _deep_link_archive(self, extra=()):
        """The shape of the engine's ADO links (#426): a relative symlink
        seven directories down that climbs back to files/lib."""
        archive = self.base / "deep-link.tar.gz"
        ado = ("GDK-Proton-xuser/files/share/default_pfx/drive_c/"
               "Program Files/Common Files/System/ADO")
        payload = b"dll"
        with tarfile.open(archive, "w:gz") as tf:
            target = tarfile.TarInfo(
                "GDK-Proton-xuser/files/lib/wine/x86_64-windows/msado15.dll")
            target.size = len(payload)
            tf.addfile(target, io.BytesIO(payload))
            link = tarfile.TarInfo(ado + "/msado15.dll")
            link.type = tarfile.SYMTYPE
            link.linkname = ("../../../../../../../lib/wine/x86_64-windows/"
                             "msado15.dll")
            tf.addfile(link)
            for member in extra:
                tf.addfile(member)
        return archive, ado

    def _extract_deep_links(self):
        archive, ado = self._deep_link_archive()
        destination = self.base / "extract"
        destination.mkdir()
        with tarfile.open(archive) as tf:
            winegdk._extract_archive(tf, destination)
        link = destination / ado / "msado15.dll"
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.read_bytes(), b"dll")

    def test_a_deep_relative_symlink_inside_the_engine_is_extracted(self):
        self._extract_deep_links()

    @unittest.skipUnless(hasattr(tarfile, "data_filter"),
                         "no tarfile extraction filters")
    def test_python_3_10_12_filter_bug_is_worked_around(self):
        """Ubuntu 22.04's Python 3.10.12 checks a link's target from the
        extraction root (CPython gh-107845) and refused every engine."""
        with mock.patch.object(winegdk, "_data_filter_misreads_links",
                               return_value=True):
            self._extract_deep_links()

    @unittest.skipUnless(hasattr(tarfile, "data_filter"),
                         "no tarfile extraction filters")
    def test_the_corrected_filter_still_refuses_a_chained_link_escape(self):
        # engine/up -> ".." is the engine root; "hop" lexically stays inside
        # (engine/up/engine/up/.. -> engine/up/engine) but on disk it leaves.
        up = tarfile.TarInfo("engine/up")
        up.type = tarfile.SYMTYPE
        up.linkname = ".."
        hop = tarfile.TarInfo("hop")
        hop.type = tarfile.SYMTYPE
        hop.linkname = "engine/up/engine/up/.."
        archive = self.base / "chained.tar.gz"
        with tarfile.open(archive, "w:gz") as tf:
            tf.addfile(up)
            tf.addfile(hop)
        for misreads in (True, False):
            with self.subTest(misreads=misreads):
                destination = self.base / f"extract-{misreads}"
                destination.mkdir()
                with mock.patch.object(winegdk, "_data_filter_misreads_links",
                                       return_value=misreads), \
                        tarfile.open(archive) as tf:
                    try:
                        winegdk._extract_archive(tf, destination)
                    except tarfile.LinkOutsideDestinationError:
                        pass
                # Refused, or (Python 3.13+) rewritten to stay inside.
                hop_path = destination / "hop"
                if hop_path.is_symlink():
                    real = Path(os.path.realpath(hop_path))
                    self.assertTrue(
                        real.is_relative_to(destination.resolve()), real)

    def test_this_python_filter_is_probed_without_error(self):
        if hasattr(tarfile, "data_filter"):
            self.assertIsInstance(winegdk._data_filter_misreads_links(), bool)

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

    def test_an_engine_on_disk_is_selected_without_being_touched(self):
        # A profile made while another one plays has no engine in its
        # settings, and that game runs on this very tree (#551).
        self._write_engine(self.engine, "whatever")
        (self.engine / "files").mkdir(exist_ok=True)
        settings = {"proton_dir": str(self.engine)}
        with mock.patch.object(winegdk, "load_settings",
                               side_effect=lambda: dict(settings)), \
                mock.patch.object(winegdk, "save_settings") as save, \
                mock.patch.object(winegdk, "_install_prebuilt_winegdk") as get, \
                mock.patch.object(winegdk, "patch_proton") as patch:
            self.assertEqual(winegdk.use_engine_on_disk(), self.engine)
        self.assertFalse(get.called or patch.called)
        saved = save.call_args.args[0]
        self.assertEqual(saved["proton"], str(self.engine))
        self.assertEqual(saved["proton_source"], "winegdk")
        self.assertNotIn("proton_dir", saved)

    def test_no_engine_on_disk_selects_none(self):
        with mock.patch.object(winegdk, "load_settings", return_value={}), \
                mock.patch.object(winegdk, "save_settings") as save:
            self.assertIsNone(winegdk.use_engine_on_disk())
        self.assertFalse(save.called)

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
            with self.assertRaisesRegex(
                    BolError, "could not be downloaded: the network is "
                    r"unreachable\. Check the network"):
                winegdk.ensure_winegdk()

    def test_a_failed_download_is_said_in_plain_words(self):
        """It was "(Download failed after 5 attempts: <url>\n<urlopen error
        [SSL: WRONG_VERSION_NUMBER] wrong version number (_ssl.c:1001)>)",
        and the way round it only for an AppImage or a .pyz (#525)."""
        cut = util.DownloadFailed(
            "Download failed after 5 attempts: https://github.com/x\n"
            "<urlopen error [SSL: WRONG_VERSION_NUMBER] wrong version number "
            "(_ssl.c:1001)>", True, "<urlopen error [SSL: "
            "WRONG_VERSION_NUMBER] wrong version number (_ssl.c:1001)>")
        asset = f"GDK-Proton-xuser-{self.REV}.tar.gz"
        with mock.patch.object(winegdk, "download", side_effect=cut), \
                mock.patch.object(winegdk, "_UNPUBLISHED_REVS", set()), \
                mock.patch.object(winegdk, "load_settings", return_value={}), \
                mock.patch.object(winegdk, "https_proxy_in_use",
                                  return_value=False), \
                mock.patch.object(winegdk, "warn"):
            with self.assertRaises(BolError) as failed:
                winegdk.ensure_winegdk()
        said = str(failed.exception)
        self.assertTrue(said.startswith(
            f"The game engine {self.REV} could not be downloaded: the secure "
            "connection to github.com was answered by something else than "
            "github.com, so a proxy, a VPN, a filtering antivirus or router, "
            "or a captive portal on this network is in the way. Check the "
            "network connection and retry"), said)
        self.assertNotIn("urlopen", said)
        self.assertIn(f"save {util.files_url(asset)} in {self.cache}, then "
                      "try again.", said)

    def test_a_proxy_in_use_is_named(self):
        cut = util.DownloadFailed(
            "Download failed after 5 attempts: https://github.com/x\n"
            "IncompleteRead(0 bytes read, 336139319 more expected)", True,
            "IncompleteRead(0 bytes read, 336139319 more expected)")
        with mock.patch.object(winegdk, "download", side_effect=cut), \
                mock.patch.object(winegdk, "_UNPUBLISHED_REVS", set()), \
                mock.patch.object(winegdk, "load_settings", return_value={}), \
                mock.patch.object(winegdk, "https_proxy_in_use",
                                  return_value=True), \
                mock.patch.object(winegdk, "warn"):
            with self.assertRaises(BolError) as failed:
                winegdk.ensure_winegdk()
        self.assertIn("could not be downloaded: the connection to github.com "
                      "was cut. This session sends its connections through a "
                      "proxy (https_proxy): check that it is running and lets "
                      "github.com through.", str(failed.exception))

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


    def _download_as(self, source):
        def fetch(_url, dest, _label, **_kwargs):
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
        return fetch

    def _ensure_fails(self, download_side_effect):
        with mock.patch.object(winegdk, "download",
                               side_effect=download_side_effect), \
                mock.patch.object(winegdk, "_UNPUBLISHED_REVS", set()), \
                mock.patch.object(winegdk, "load_settings", return_value={}), \
                mock.patch.object(winegdk, "warn"), \
                self.assertRaises(BolError) as raised:
            winegdk.ensure_winegdk()
        return raised.exception

    def test_a_rejected_archive_is_not_blamed_on_the_network(self):
        """#426: the archive downloaded and matched its pin, then failed to
        unpack; the launcher said "Connect to the network and retry"."""
        archive = self._archive(marker="good")
        self.validator.side_effect = ValueError("simulated unpack refusal")
        exc = self._ensure_fails(self._download_as(archive))
        self.assertIn("could not unpack it (simulated unpack refusal)",
                      str(exc))
        self.assertNotIn("Connect to the network", str(exc))
        self.assertFalse(getattr(exc, "player_fixable", False))
        # Its bytes are the pinned ones: no 400 MB download again next time.
        self.assertTrue(
            (self.cache / f"GDK-Proton-xuser-{self.REV}.tar.gz").is_file())

    def test_a_checksum_mismatch_says_so_and_drops_the_archive(self):
        archive = self._archive(marker="good")
        winegdk.WINEGDK_ARCHIVE_SHA256 = "1" * 64
        exc = self._ensure_fails(self._download_as(archive))
        self.assertIn("was not the file this launcher expects", str(exc))
        self.assertIn("SHA-256 mismatch", str(exc))
        self.assertFalse(
            (self.cache / f"GDK-Proton-xuser-{self.REV}.tar.gz").exists())

    def test_a_full_disk_says_so(self):

        def full(_url, _dest, _label, **_kwargs):
            raise OSError(errno.ENOSPC, "No space left on device")

        exc = self._ensure_fails(full)
        self.assertIn("not enough free disk space", str(exc))
        self.assertTrue(exc.player_fixable)

    def test_a_cache_folder_that_cannot_be_written_is_not_the_network(self):
        """It was classed "network": check the connection, and a download
        that stopped resumes, for a folder no retry could write in."""
        from bol import util

        def refused(_url, dest, label, **_kwargs):
            try:
                raise PermissionError(errno.EACCES, "Permission denied",
                                      str(dest) + ".part")
            except OSError as e:
                raise util._not_saved(e, label, Path(dest).parent) from e

        exc = self._ensure_fails(refused)
        self.assertIn("could not be saved: this account may not write where "
                      "it goes, or its drive is read-only", str(exc))
        self.assertIn("This is not a network problem", str(exc))
        self.assertNotIn("Check the network connection", str(exc))
        self.assertTrue(exc.player_fixable)

        def read_only(_url, _dest, _label, **_kwargs):
            raise OSError(errno.EROFS, "Read-only file system")

        exc = self._ensure_fails(read_only)
        self.assertIn("This is not a network problem", str(exc))

    def test_a_full_disk_while_unpacking_says_so(self):
        archive = self._archive(marker="good")
        with mock.patch.object(
                winegdk, "_extract_archive",
                side_effect=OSError(errno.ENOSPC, "No space left on device")):
            exc = self._ensure_fails(self._download_as(archive))
        self.assertIn("not enough free disk space", str(exc))

    def test_an_engine_left_half_unpacked_by_a_killed_launcher_goes(self):
        """A launcher killed while it unpacked an engine left its
        ".xuser-dl-*" folder, gigabytes of it, and nothing removed it."""
        stale = self.proton_dir / ".xuser-dl-k1ll3d"
        (stale / "files" / "lib").mkdir(parents=True)
        (stale / "files" / "lib" / "wine.so").write_bytes(b"x" * 4096)
        other = self.proton_dir / ".xuser-dl-link"
        other.symlink_to(self.base)
        archive = self._archive(marker="good")
        with mock.patch.object(winegdk, "download",
                               side_effect=self._download_as(archive)):
            self.assertTrue(winegdk._install_prebuilt_winegdk())
        self.assertFalse(stale.exists())
        self.assertTrue(other.is_symlink())
        self.assertTrue(self.base.is_dir())

    def test_a_reason_does_not_outlive_a_later_success(self):
        archive = self._archive(marker="good")
        winegdk._INSTALL_FAILURES[self.REV] = ("network", "earlier")
        with mock.patch.object(winegdk, "download",
                               side_effect=self._download_as(archive)):
            self.assertTrue(winegdk._install_prebuilt_winegdk())
        self.assertNotIn(self.REV, winegdk._INSTALL_FAILURES)

if __name__ == "__main__":
    unittest.main()
