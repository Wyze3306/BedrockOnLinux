"""Security tests for shared untrusted TAR extraction."""

import hashlib
import io
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import fixups, prefix
from bol.archive import copy_picked_folder, leaves_folder, safe_extract_tar
from bol.log import BolError
from bol.util import AssetMissing


class SafeTarExtractionTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)
        self.destination = self.base / "extract"

    def tearDown(self):
        self._td.cleanup()

    def _extract_members(self, members):
        path = self.base / "fixture.tar"
        with tarfile.open(path, "w") as archive:
            for member, payload in members:
                archive.addfile(
                    member,
                    io.BytesIO(payload) if payload is not None else None)
        with tarfile.open(path) as archive:
            safe_extract_tar(archive, self.destination)

    @staticmethod
    def _file(name, payload=b"payload", mode=0o644):
        member = tarfile.TarInfo(name)
        member.size = len(payload)
        member.mode = mode
        return member, payload

    def test_path_traversal_is_rejected_without_outside_write(self):
        with self.assertRaisesRegex(ValueError, "unsafe path"):
            self._extract_members([
                self._file("../outside.txt", b"escaped"),
            ])

        self.assertFalse((self.base / "outside.txt").exists())
        self.assertFalse(self.destination.exists())

    def test_absolute_and_embedded_dotdot_paths_are_rejected(self):
        for name in ("/tmp/bol-absolute", "safe/../outside.txt"):
            with self.subTest(name=name), self.assertRaisesRegex(
                    ValueError, "unsafe path"):
                self._extract_members([self._file(name)])

    def test_only_a_letter_from_a_to_z_is_a_drive(self):
        """isalpha() took any letter before a ":" for a Windows drive, so
        "é:notes.txt" was refused as a path out of the folder."""
        for name in ("C:/Users/x/pack", "z:x", "C:\\Windows", "/x",
                     "a/../../b"):
            with self.subTest(name=name):
                self.assertTrue(leaves_folder(name))
        for name in ("é:notes.txt", "Ω:x", "ß:", "Ｃ:/x", "ж:/x", "1:x",
                     "notes:v2.txt", ":x", ""):
            with self.subTest(name=name):
                self.assertFalse(leaves_folder(name))
        self._extract_members([self._file("é:notes.txt", b"kept")])
        self.assertEqual((self.destination / "é:notes.txt").read_bytes(),
                         b"kept")

    def test_escaping_symbolic_link_is_rejected(self):
        member = tarfile.TarInfo("bundle/link")
        member.type = tarfile.SYMTYPE
        member.linkname = "../../outside.txt"

        with self.assertRaisesRegex(ValueError, "unsafe link"):
            self._extract_members([(member, None)])

    def test_escaping_hard_link_is_rejected(self):
        member = tarfile.TarInfo("bundle/link")
        member.type = tarfile.LNKTYPE
        member.linkname = "../outside.txt"

        with self.assertRaisesRegex(ValueError, "unsafe link"):
            self._extract_members([(member, None)])

    def test_member_below_internal_symlink_is_rejected(self):
        link = tarfile.TarInfo("bundle/link")
        link.type = tarfile.SYMTYPE
        link.linkname = "target"

        with self.assertRaisesRegex(ValueError, "nested below a symlink"):
            self._extract_members([
                (link, None),
                self._file("bundle/link/file.txt"),
            ])

    def test_fifo_and_other_special_entries_are_rejected(self):
        fifo = tarfile.TarInfo("bundle/fifo")
        fifo.type = tarfile.FIFOTYPE

        with self.assertRaisesRegex(ValueError, "unsupported entry"):
            self._extract_members([(fifo, None)])

    def test_regular_archive_and_internal_links_extract(self):
        root = tarfile.TarInfo("bundle")
        root.type = tarfile.DIRTYPE
        root.mode = 0o755
        links = tarfile.TarInfo("bundle/links")
        links.type = tarfile.DIRTYPE
        links.mode = 0o755
        symlink = tarfile.TarInfo("bundle/links/current")
        symlink.type = tarfile.SYMTYPE
        symlink.linkname = "../payload.txt"
        hardlink = tarfile.TarInfo("bundle/copy.txt")
        hardlink.type = tarfile.LNKTYPE
        hardlink.linkname = "bundle/payload.txt"

        self._extract_members([
            (root, None),
            (links, None),
            self._file("bundle/payload.txt", b"trusted payload", 0o755),
            (hardlink, None),
            (symlink, None),
        ])

        payload = self.destination / "bundle/payload.txt"
        copy = self.destination / "bundle/copy.txt"
        current = self.destination / "bundle/links/current"
        self.assertEqual(payload.read_bytes(), b"trusted payload")
        self.assertEqual(copy.read_bytes(), b"trusted payload")
        self.assertEqual(payload.stat().st_ino, copy.stat().st_ino)
        self.assertTrue(os.access(payload, os.X_OK))
        self.assertTrue(current.is_symlink())
        self.assertEqual(os.readlink(current), "../payload.txt")
        self.assertEqual(current.read_bytes(), b"trusted payload")

    def test_partial_tree_is_removed_when_stream_read_fails(self):
        first, first_data = self._file("bundle/first.txt", b"first")
        second, _second_data = self._file("bundle/second.txt", b"second")

        class BrokenArchive:
            @staticmethod
            def getmembers():
                return [first, second]

            @staticmethod
            def extractfile(member):
                if member is second:
                    raise tarfile.ReadError("simulated truncated archive")
                return io.BytesIO(first_data)

        with self.assertRaises(tarfile.ReadError):
            safe_extract_tar(BrokenArchive(), self.destination)

        self.assertFalse(self.destination.exists())


class PickedFolderCopyTests(unittest.TestCase):
    """A folder the player picks to import is copied with its files, not
    with what its links reach: a link to the home folder copied all of it,
    one to its own folder went round until the path was too long, and one
    to /dev/zero filled the drive."""

    def test_only_files_folders_and_linked_plain_files_are_copied(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            elsewhere = root / "elsewhere"
            (elsewhere / "deep").mkdir(parents=True)
            (elsewhere / "deep" / "private.txt").write_text("private")
            (elsewhere / "shared.png").write_bytes(b"png")
            picked = root / "picked"
            (picked / "textures").mkdir(parents=True)
            (picked / "manifest.json").write_text("{}")
            (picked / "textures" / "a.png").write_bytes(b"a")
            (picked / "home").symlink_to(elsewhere)
            (picked / "textures" / "loop").symlink_to("..")
            (picked / "textures" / "b.png").symlink_to(
                elsewhere / "shared.png")
            (picked / "zeros").symlink_to("/dev/zero")
            (picked / "gone").symlink_to(root / "nothing")
            os.mkfifo(picked / "pipe")

            copy_picked_folder(picked, root / "copy")

            copied = sorted(str(p.relative_to(root / "copy"))
                            for p in (root / "copy").rglob("*"))
            self.assertEqual(copied, ["manifest.json", "textures",
                                      "textures/a.png", "textures/b.png"])
            self.assertFalse((root / "copy" / "textures" / "b.png")
                             .is_symlink())
            self.assertEqual((root / "copy" / "textures" / "b.png")
                             .read_bytes(), b"png")


class NetworkArchiveIntegrationTests(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.base = Path(self._td.name)

    def tearDown(self):
        self._td.cleanup()

    @staticmethod
    def _write_traversal_archive(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = b"malicious"
        member = tarfile.TarInfo("../outside.txt")
        member.size = len(payload)
        with tarfile.open(path, "w:gz") as archive:
            archive.addfile(member, io.BytesIO(payload))

    @staticmethod
    def _write_xcurl_archive(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(path, "w:gz") as archive:
            for name, payload in (
                    ("libcurl-4.dll", b"curl"),
                    ("xcurl-cashim.dll", b"shim")):
                member = tarfile.TarInfo(name)
                member.size = len(payload)
                archive.addfile(member, io.BytesIO(payload))

    @staticmethod
    def _write_umu_archive(path, launcher=b"umu launcher"):
        path.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(path, "w") as archive:
            directory = tarfile.TarInfo("umu/")
            directory.type = tarfile.DIRTYPE
            directory.mode = 0o755
            archive.addfile(directory)
            member = tarfile.TarInfo("umu/umu-run")
            member.mode = 0o755
            member.size = len(launcher)
            archive.addfile(member, io.BytesIO(launcher))

    def test_bad_umu_update_keeps_existing_launcher_and_cleans_staging(self):
        cache = self.base / "cache"
        umu_dir = self.base / "umu"
        umu_dir.mkdir()
        launcher = umu_dir / "umu-run"
        launcher.write_bytes(b"known-good launcher")
        package = cache / "umu-launcher.tar.gz"
        self._write_traversal_archive(package)
        package_sha = hashlib.sha256(package.read_bytes()).hexdigest()

        with mock.patch.object(prefix, "CACHE", cache), \
                mock.patch.object(prefix, "UMU_DIR", umu_dir), \
                mock.patch.object(prefix, "UMU_ASSET", package.name), \
                mock.patch.object(
                    prefix, "UMU_ARCHIVE_SHA256", package_sha), \
                mock.patch.object(prefix, "download"):
            with self.assertRaisesRegex(ValueError, "unsafe path"):
                prefix.ensure_umu(force=True)

        self.assertEqual(launcher.read_bytes(), b"known-good launcher")
        self.assertFalse((self.base / "outside.txt").exists())
        self.assertEqual(list(umu_dir.parent.glob(".umu-extract-*")), [])
        self.assertEqual(list(umu_dir.glob(".umu-run-*")), [])

    def test_umu_archive_hash_mismatch_is_rejected_after_download(self):
        """PLAY said "umu-launcher archive SHA-256 mismatch (expected <64
        hex digits>, got <64 more>)"; the sums go to the log now."""
        cache = self.base / "cache"
        umu_dir = self.base / "umu"
        umu_dir.mkdir()
        launcher = umu_dir / "umu-run"
        launcher.write_bytes(b"known-good launcher")
        package = cache / "umu-launcher.tar"
        package.parent.mkdir()
        package.write_bytes(b"stale archive")

        def bad_download(_url, destination, _label):
            Path(destination).write_bytes(b"wrong downloaded archive")

        with mock.patch.object(prefix, "CACHE", cache), \
                mock.patch.object(prefix, "UMU_DIR", umu_dir), \
                mock.patch.object(prefix, "UMU_ASSET", package.name), \
                mock.patch.object(
                    prefix, "UMU_ARCHIVE_SHA256", "0" * 64
                ), \
                mock.patch.object(
                    prefix, "download", side_effect=bad_download
                ), mock.patch.object(
                    prefix, "_server_found", return_value=True
                ), mock.patch.object(prefix, "warn") as logged:
            with self.assertRaises(BolError) as raised:
                prefix.ensure_umu(force=True)

        self.assertEqual(
            str(raised.exception),
            "The umu-launcher download is not the file it should be: "
            "something between this computer and GitHub (a Wi-Fi sign-in "
            "page, a proxy or a filtering antivirus) changed it on the way. "
            "It was deleted, so PLAY downloads it again; if this keeps "
            "happening, sign in to the network in a web browser first.")
        self.assertIn("archive SHA-256 mismatch (expected " + "0" * 64,
                      logged.call_args.args[0])
        self.assertEqual(launcher.read_bytes(), b"known-good launcher")
        self.assertFalse(package.exists())

    def test_umu_inner_launcher_hash_mismatch_keeps_existing_launcher(self):
        cache = self.base / "cache"
        umu_dir = self.base / "umu"
        umu_dir.mkdir()
        launcher = umu_dir / "umu-run"
        launcher.write_bytes(b"known-good launcher")
        package = cache / "umu-launcher.tar"
        self._write_umu_archive(package, b"unexpected inner launcher")
        package_hash = hashlib.sha256(package.read_bytes()).hexdigest()

        with mock.patch.object(prefix, "CACHE", cache), \
                mock.patch.object(prefix, "UMU_DIR", umu_dir), \
                mock.patch.object(prefix, "UMU_ASSET", package.name), \
                mock.patch.object(
                    prefix, "UMU_ARCHIVE_SHA256", package_hash
                ), \
                mock.patch.object(prefix, "UMU_RUN_SHA256", "0" * 64), \
                mock.patch.object(prefix, "download") as download:
            with self.assertRaisesRegex(ValueError, "umu-run SHA-256 mismatch"):
                prefix.ensure_umu(force=True)

        download.assert_not_called()
        self.assertEqual(launcher.read_bytes(), b"known-good launcher")
        self.assertEqual(list(umu_dir.parent.glob(".umu-extract-*")), [])
        self.assertEqual(list(umu_dir.glob(".umu-run-*")), [])

    def test_bad_xcurl_archive_keeps_existing_set_and_cleans_staging(self):
        cache = self.base / "cache"
        openssl_set = self.base / "xodus-xcurl/openssl-set"
        openssl_set.mkdir(parents=True)
        libcurl = openssl_set / "libcurl-4.dll"
        shim = openssl_set / "xcurl-cashim.dll"
        libcurl.write_bytes(b"known-good curl")
        shim.write_bytes(b"known-good shim")
        archive_name = (
            "openssl-xcurl-set-" + fixups.OPENSSL_XCURL_REV + ".tar.gz")
        package = cache / archive_name
        self._write_traversal_archive(package)
        package_sha = hashlib.sha256(package.read_bytes()).hexdigest()

        with mock.patch.object(fixups, "CACHE", cache), \
                mock.patch.object(
                    fixups, "OPENSSL_XCURL_SET", openssl_set), \
                mock.patch.object(
                    fixups, "OPENSSL_XCURL_ARCHIVE_SHA256", package_sha), \
                mock.patch.object(fixups, "download") as download:
            self.assertTrue(fixups.ensure_openssl_xcurl_set())

        download.assert_called_once()
        self.assertEqual(libcurl.read_bytes(), b"known-good curl")
        self.assertEqual(shim.read_bytes(), b"known-good shim")
        self.assertFalse((self.base / "outside.txt").exists())
        self.assertFalse(package.exists())
        self.assertEqual(
            list(openssl_set.parent.glob(".set-dl-*")), [])

    def test_xcurl_uses_hash_pinned_appimage_sibling_without_network(self):
        candidate = self.base / "candidate"
        candidate.mkdir()
        appimage = candidate / "BedrockOnLinux-1.3.0-x86_64.AppImage"
        appimage.write_bytes(b"launcher fixture")
        archive_name = (
            "openssl-xcurl-set-" + fixups.OPENSSL_XCURL_REV + ".tar.gz")
        package = candidate / archive_name
        self._write_xcurl_archive(package)
        package_sha = hashlib.sha256(package.read_bytes()).hexdigest()
        openssl_set = self.base / "installed/openssl-set"

        with mock.patch.dict(os.environ, {"APPIMAGE": str(appimage)}), \
                mock.patch.object(
                    fixups, "OPENSSL_XCURL_SET", openssl_set), \
                mock.patch.object(
                    fixups, "OPENSSL_XCURL_ARCHIVE_SHA256", package_sha), \
                mock.patch.object(fixups, "download") as download:
            self.assertTrue(fixups.ensure_openssl_xcurl_set())

        download.assert_not_called()
        self.assertEqual((openssl_set / "libcurl-4.dll").read_bytes(), b"curl")
        self.assertEqual((openssl_set / "xcurl-cashim.dll").read_bytes(), b"shim")
        self.assertEqual((openssl_set / ".rev").read_text(),
                         fixups.OPENSSL_XCURL_REV)

    def test_xcurl_replaces_bad_remote_cache_in_the_same_call(self):
        cache = self.base / "cache"
        archive_name = (
            "openssl-xcurl-set-" + fixups.OPENSSL_XCURL_REV + ".tar.gz")
        package = cache / archive_name
        package.parent.mkdir(parents=True)
        package.write_bytes(b"corrupt cached archive")
        reviewed = self.base / "reviewed.tar.gz"
        self._write_xcurl_archive(reviewed)
        package_sha = hashlib.sha256(reviewed.read_bytes()).hexdigest()
        openssl_set = self.base / "installed/openssl-set"

        def download_reviewed(_url, destination, _label, **_kwargs):
            destination.write_bytes(reviewed.read_bytes())

        with mock.patch.object(fixups, "CACHE", cache), \
                mock.patch.object(
                    fixups, "OPENSSL_XCURL_SET", openssl_set), \
                mock.patch.object(
                    fixups, "OPENSSL_XCURL_ARCHIVE_SHA256", package_sha), \
                mock.patch.object(
                    fixups, "download", side_effect=download_reviewed) as download:
            self.assertTrue(fixups.ensure_openssl_xcurl_set())

        download.assert_called_once()
        self.assertEqual(hashlib.sha256(package.read_bytes()).hexdigest(),
                         package_sha)
        self.assertEqual((openssl_set / "libcurl-4.dll").read_bytes(), b"curl")
        self.assertEqual((openssl_set / "xcurl-cashim.dll").read_bytes(), b"shim")

    def test_xcurl_set_comes_from_the_store_then_its_own_release(self):
        # Before the launcher's file store (docs/release-files.md), the set
        # was published under xcurl-<rev>; it is read from there when the
        # store does not have it.
        cache = self.base / "cache"
        archive_name = (
            "openssl-xcurl-set-" + fixups.OPENSSL_XCURL_REV + ".tar.gz")
        reviewed = self.base / "reviewed.tar.gz"
        self._write_xcurl_archive(reviewed)
        package_sha = hashlib.sha256(reviewed.read_bytes()).hexdigest()
        openssl_set = self.base / "installed/openssl-set"
        urls = []

        def store_is_empty(url, destination, _label, missing_ok=False,
                           **_kwargs):
            urls.append(url)
            if "/files/" in url and missing_ok:
                raise AssetMissing(url)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(reviewed.read_bytes())

        with mock.patch.object(fixups, "CACHE", cache), \
                mock.patch.object(
                    fixups, "OPENSSL_XCURL_SET", openssl_set), \
                mock.patch.object(
                    fixups, "OPENSSL_XCURL_ARCHIVE_SHA256", package_sha), \
                mock.patch.object(
                    fixups, "download", side_effect=store_is_empty):
            self.assertTrue(fixups.ensure_openssl_xcurl_set())

        base = ("https://github.com/Wyze3306/BedrockOnLinux/releases/"
                "download")
        self.assertEqual(urls, [
            f"{base}/files/{archive_name}",
            f"{base}/xcurl-{fixups.OPENSSL_XCURL_REV}/{archive_name}"])
        self.assertEqual((openssl_set / "libcurl-4.dll").read_bytes(), b"curl")

    def test_an_unpublished_xcurl_set_keeps_the_installed_one(self):
        openssl_set = self.base / "xodus-xcurl/openssl-set"
        openssl_set.mkdir(parents=True)
        (openssl_set / "libcurl-4.dll").write_bytes(b"known-good curl")
        (openssl_set / "xcurl-cashim.dll").write_bytes(b"known-good shim")

        def nowhere(url, _destination, _label, missing_ok=False, **_kwargs):
            raise AssetMissing(url) if missing_ok else BolError(url)

        with mock.patch.object(fixups, "CACHE", self.base / "cache"), \
                mock.patch.object(
                    fixups, "OPENSSL_XCURL_SET", openssl_set), \
                mock.patch.object(fixups, "download", side_effect=nowhere), \
                mock.patch.object(fixups, "warn") as warned:
            self.assertTrue(fixups.ensure_openssl_xcurl_set())

        self.assertTrue(any("not published yet" in str(call)
                            for call in warned.call_args_list))
        self.assertEqual((openssl_set / "libcurl-4.dll").read_bytes(),
                         b"known-good curl")

    def test_xcurl_retries_once_after_remote_tar_read_failure(self):
        cache = self.base / "cache"
        archive_name = (
            "openssl-xcurl-set-" + fixups.OPENSSL_XCURL_REV + ".tar.gz")
        package = cache / archive_name
        self._write_xcurl_archive(package)
        package_bytes = package.read_bytes()
        package_sha = hashlib.sha256(package_bytes).hexdigest()
        openssl_set = self.base / "installed/openssl-set"
        real_extract = fixups.safe_extract_tar
        extraction_attempts = 0

        def flaky_extract(archive, destination):
            nonlocal extraction_attempts
            extraction_attempts += 1
            if extraction_attempts == 1:
                raise tarfile.ReadError("simulated truncated cached TAR")
            return real_extract(archive, destination)

        def download_reviewed(_url, destination, _label, **_kwargs):
            destination.write_bytes(package_bytes)

        with mock.patch.object(fixups, "CACHE", cache), \
                mock.patch.object(
                    fixups, "OPENSSL_XCURL_SET", openssl_set), \
                mock.patch.object(
                    fixups, "OPENSSL_XCURL_ARCHIVE_SHA256", package_sha), \
                mock.patch.object(
                    fixups, "safe_extract_tar", side_effect=flaky_extract), \
                mock.patch.object(
                    fixups, "download", side_effect=download_reviewed) as download:
            self.assertTrue(fixups.ensure_openssl_xcurl_set())

        self.assertEqual(extraction_attempts, 2)
        download.assert_called_once()
        self.assertEqual((openssl_set / "libcurl-4.dll").read_bytes(), b"curl")

    def test_xcurl_never_deletes_or_redownloads_invalid_local_sibling(self):
        candidate = self.base / "candidate"
        candidate.mkdir()
        appimage = candidate / "BedrockOnLinux-1.3.0-x86_64.AppImage"
        appimage.write_bytes(b"launcher fixture")
        archive_name = (
            "openssl-xcurl-set-" + fixups.OPENSSL_XCURL_REV + ".tar.gz")
        package = candidate / archive_name
        original = b"invalid explicit sibling"
        package.write_bytes(original)
        openssl_set = self.base / "installed/openssl-set"

        with mock.patch.dict(os.environ, {"APPIMAGE": str(appimage)}), \
                mock.patch.object(
                    fixups, "OPENSSL_XCURL_SET", openssl_set), \
                mock.patch.object(
                    fixups, "OPENSSL_XCURL_ARCHIVE_SHA256", "0" * 64), \
                mock.patch.object(fixups, "download") as download:
            self.assertFalse(fixups.ensure_openssl_xcurl_set())

        self.assertEqual(package.read_bytes(), original)
        download.assert_not_called()

    def test_xcurl_never_deletes_local_sibling_with_invalid_tar(self):
        candidate = self.base / "candidate"
        candidate.mkdir()
        appimage = candidate / "BedrockOnLinux-1.3.0-x86_64.AppImage"
        appimage.write_bytes(b"launcher fixture")
        archive_name = (
            "openssl-xcurl-set-" + fixups.OPENSSL_XCURL_REV + ".tar.gz")
        package = candidate / archive_name
        self._write_traversal_archive(package)
        original = package.read_bytes()
        package_sha = hashlib.sha256(original).hexdigest()
        openssl_set = self.base / "installed/openssl-set"

        with mock.patch.dict(os.environ, {"APPIMAGE": str(appimage)}), \
                mock.patch.object(
                    fixups, "OPENSSL_XCURL_SET", openssl_set), \
                mock.patch.object(
                    fixups, "OPENSSL_XCURL_ARCHIVE_SHA256", package_sha), \
                mock.patch.object(fixups, "download") as download:
            self.assertFalse(fixups.ensure_openssl_xcurl_set())

        self.assertEqual(package.read_bytes(), original)
        self.assertFalse((self.base / "outside.txt").exists())
        self.assertEqual(
            list(openssl_set.parent.glob(".set-dl-*")), [])
        download.assert_not_called()


class LibHttpClientRoutingPatchTests(unittest.TestCase):
    PREFIX = (b"\x83\xc0\xfe\xba\x04\x00\x00\x00\x48\x8d\x0d"
              b"\x11\x22\x33\x44\x83\xf8\x06")

    def test_provider_gate_is_patched_once(self):
        with tempfile.TemporaryDirectory() as td:
            game = Path(td)
            dll = game / "libHttpClient.GDK.dll"
            dll.write_bytes(b"header" + self.PREFIX
                            + b"\x0f\x87\x01\x02\x03\x04" + b"tail")
            with mock.patch.object(fixups, "warn") as warn:
                fixups._patch_lhc_xcurl_gate(game)
            self.assertIn(b"\x90" * 6, dll.read_bytes())
            warn.assert_not_called()

    def test_already_patched_provider_gate_is_silent(self):
        with tempfile.TemporaryDirectory() as td:
            game = Path(td)
            dll = game / "libHttpClient.GDK.dll"
            original = b"header" + self.PREFIX + b"\x90" * 6 + b"tail"
            dll.write_bytes(original)
            with mock.patch.object(fixups, "warn") as warn, \
                    mock.patch.object(fixups, "apply_patch") as apply:
                fixups._patch_lhc_xcurl_gate(game)
            self.assertEqual(dll.read_bytes(), original)
            warn.assert_not_called()
            apply.assert_not_called()


if __name__ == "__main__":
    unittest.main()
