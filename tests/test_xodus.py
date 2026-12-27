"""Regression tests for the Xodus acquisition wrapper."""
# SPDX-License-Identifier: MIT

import contextlib
import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bol import auth, profiles, xodus
from bol.log import is_fixable

# The sign-in stand-ins are shell scripts that really run. A build sandbox
# such as Guix's has no /bin/sh, so they name the shell PATH finds (#303).
SH = shutil.which("sh") or "/bin/sh"


def _wait_for_sign_in(timeout=10):
    """Wait for the stand-in sign-in to be up; False if it never came.

    Without the deadline, a stand-in that could not start was a test suite
    that never finished rather than one that failed (#303).
    """
    deadline = time.monotonic() + timeout
    while not xodus.login_running():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.02)
    return True


def _cli_archive(path, body=b"#!/bin/sh\nexit 0\n"):
    """A tarball shaped like the published xodus-cli asset."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(path, "w:gz") as archive:
        for name, data in (("xodus-cli", body),
                           ("LICENSE.GPL-3.0", b"GPL"),
                           ("SOURCE-COMMIT", b"deadbeef\n")):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755 if name == "xodus-cli" else 0o644
            archive.addfile(info, io.BytesIO(data))
    return hashlib.sha256(path.read_bytes()).hexdigest()


# Choosing the WebKitGTK asks the host's EGL whether an old host library
# could draw. The stand-ins below draw nothing, so no test depends on the
# graphics stack of the machine running it.
_EGL_PATCH = mock.patch.object(xodus.webview, "host_egl_failure",
                               lambda env=None: None)
# Likewise its GIO, whether the proxy resolver it would pick survives (#249).
_PROXY_PATCH = mock.patch.object(xodus.webview, "host_proxy_aborts",
                                 lambda env=None: False)


def setUpModule():
    _EGL_PATCH.start()
    _PROXY_PATCH.start()


def tearDownModule():
    _EGL_PATCH.stop()
    _PROXY_PATCH.stop()


@contextlib.contextmanager
def _own_home(tmp):
    """Point the module at a throwaway Xodus home.

    Every one of these paths is derived from DATA, and the migration writes
    real files, so a test that used the module's own constants would sign the
    developer's machine in or out.
    """
    tmp = Path(tmp)
    home = tmp / "xodus-home"
    with mock.patch.object(xodus, "XODUS_HOME", home), \
            mock.patch.object(xodus, "XODUS_KEYRING",
                              home / ".xodus-keyring.ron"), \
            mock.patch.object(xodus, "LEGACY_XODUS_KEYRING",
                              tmp / "home" / ".xodus-keyring.ron"):
        yield home


class EditionTests(unittest.TestCase):
    def test_known_editions_resolve_to_store_product_ids(self):
        self.assertEqual(xodus.edition("release")["product"], "9NBLGGH2JHXJ")
        self.assertEqual(xodus.edition("preview")["product"], "9P5X4QVLC2XR")
        self.assertIsNone(xodus.edition("nope"))

    def test_list_editions_returns_copies(self):
        first = xodus.list_editions()
        first[0]["name"] = "mutated"
        self.assertNotEqual(xodus.list_editions()[0]["name"], "mutated")


_RELEASE_CID = "7792d9ce-355a-493c-afbd-768f4a77c3b0"
_PREVIEW_CID = "98bd2335-9b01-4e4c-bd05-ccc01614078b"


def _cdn(content_id, build="1.26.4403.0"):
    return (f"http://assets1.xboxlive.com/Z/abc/{content_id}/{build}.def/"
            "Microsoft.MinecraftUWP_x64__8wekyb3d8bbwe.msixvc")


class IndexedUrlTests(unittest.TestCase):
    """The build index decides what gets downloaded, so entries are checked."""

    def setUp(self):
        self.release = xodus.edition("release")

    def test_a_matching_cdn_url_is_accepted(self):
        url = _cdn(_RELEASE_CID)
        self.assertEqual(xodus._indexed_url(self.release, url), url)

    def test_another_host_is_refused(self):
        self.assertIsNone(xodus._indexed_url(
            self.release,
            f"http://evil.example/Z/abc/{_RELEASE_CID}/1.0/x.msixvc"))

    def test_a_lookalike_host_is_refused(self):
        # "xboxlive.com.evil.test" must not pass for "xboxlive.com".
        self.assertIsNone(xodus._indexed_url(
            self.release,
            f"http://assets1.xboxlive.com.evil.test/Z/a/{_RELEASE_CID}/x.msixvc"))

    def test_another_products_content_id_is_refused(self):
        # Otherwise picking Preview could download the Release package.
        self.assertIsNone(
            xodus._indexed_url(self.release, _cdn(_PREVIEW_CID)))

    def test_a_non_package_url_is_refused(self):
        self.assertIsNone(xodus._indexed_url(
            self.release, f"http://assets1.xboxlive.com/Z/a/{_RELEASE_CID}/x.exe"))


class CatalogueTests(unittest.TestCase):
    def _payload(self):
        return {
            "release": {
                "1.26.42.1": [_cdn(_RELEASE_CID, "1.26.4201.0")],
                "1.26.44.3": [_cdn(_RELEASE_CID, "1.26.4403.0")],
                "1.21.120.4": [_cdn(_RELEASE_CID, "1.21.12004.0")],
                "1.26.40.5": ["http://evil.example/x.msixvc"],
            },
            "preview": {"1.26.50.25": [_cdn(_PREVIEW_CID, "1.26.5025.0")]},
        }

    def test_builds_are_listed_newest_first(self):
        with mock.patch.object(xodus, "_fetch_with_fallback",
                               return_value=self._payload()):
            builds = xodus.version_catalogue("release")

        # String order would put 1.21.120.4 above 1.26.42.1.
        self.assertEqual([b["version"] for b in builds],
                         ["1.26.44.3", "1.26.42.1", "1.21.120.4"])

    def test_an_entry_with_no_usable_url_is_dropped(self):
        with mock.patch.object(xodus, "_fetch_with_fallback",
                               return_value=self._payload()):
            builds = xodus.version_catalogue("release")

        self.assertNotIn("1.26.40.5", [b["version"] for b in builds])

    def test_each_edition_reads_its_own_channel(self):
        with mock.patch.object(xodus, "_fetch_with_fallback",
                               return_value=self._payload()):
            builds = xodus.version_catalogue("preview")

        self.assertEqual([b["version"] for b in builds], ["1.26.50.25"])

    def test_a_missing_channel_is_an_error(self):
        with mock.patch.object(xodus, "_fetch_with_fallback",
                               return_value={"release": {}}), \
                self.assertRaises(xodus.XodusError):
            xodus.version_catalogue("preview")

    def test_an_unknown_edition_lists_nothing(self):
        self.assertEqual(xodus.version_catalogue("nope"), [])


class EnsureCliTests(unittest.TestCase):
    def test_matching_digest_installs_the_binary(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            asset = base / "sibling" / "xodus-cli-testrev.tar.gz"
            digest = _cli_archive(asset)
            target = base / "xodus"

            with mock.patch.object(xodus, "XODUS_REV", "testrev"), \
                    mock.patch.object(xodus, "XODUS_ARCHIVE_SHA256", digest), \
                    mock.patch.object(xodus, "XODUS_DIR", target), \
                    mock.patch.object(xodus, "XODUS_BIN", target / "xodus-cli"), \
                    mock.patch.object(xodus.sys, "argv",
                                      [str(asset.parent / "launcher")]):
                binary = xodus.ensure_cli()

            self.assertTrue(binary.is_file())
            self.assertTrue(os.access(binary, os.X_OK))
            self.assertEqual((target / ".rev").read_text().strip(), "testrev")
            # The GPL source offer has to travel with the binary.
            self.assertTrue((target / "LICENSE.GPL-3.0").is_file())

    def test_wrong_digest_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            asset = base / "sibling" / "xodus-cli-testrev.tar.gz"
            _cli_archive(asset)
            target = base / "xodus"

            with mock.patch.object(xodus, "XODUS_REV", "testrev"), \
                    mock.patch.object(xodus, "XODUS_ARCHIVE_SHA256", "00" * 32), \
                    mock.patch.object(xodus, "XODUS_DIR", target), \
                    mock.patch.object(xodus, "XODUS_BIN", target / "xodus-cli"), \
                    mock.patch.object(xodus.sys, "argv",
                                      [str(asset.parent / "launcher")]), \
                    self.assertRaises(xodus.XodusError):
                xodus.ensure_cli()

            self.assertFalse((target / "xodus-cli").exists())

    def test_a_download_that_fails_its_digest_is_fetched_afresh(self):
        # And the player is told to try again, which then downloads it anew:
        # a sign-in that stopped on this said only "SHA-256 mismatch" (#481).
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "xodus"
            cached = base / "cache" / "xodus-cli-testrev.tar.gz"

            def bad_download(url, dest, *args, **kwargs):
                Path(dest).parent.mkdir(parents=True, exist_ok=True)
                Path(dest).write_bytes(b"not the archive")
                return dest

            with mock.patch.object(xodus, "XODUS_REV", "testrev"), \
                    mock.patch.object(xodus, "XODUS_ARCHIVE_SHA256", "00" * 32), \
                    mock.patch.object(xodus, "XODUS_DIR", target), \
                    mock.patch.object(xodus, "XODUS_BIN", target / "xodus-cli"), \
                    mock.patch.object(xodus, "CACHE", base / "cache"), \
                    mock.patch.object(xodus, "download", bad_download), \
                    mock.patch.object(xodus.sys, "argv",
                                      [str(base / "none" / "launcher")]), \
                    mock.patch.dict(os.environ, {"APPIMAGE": ""}), \
                    self.assertRaises(xodus.XodusError) as raised:
                xodus.ensure_cli()

            self.assertIn("Try again: it is downloaded afresh",
                          str(raised.exception))
            self.assertFalse(cached.exists())

    def test_the_download_goes_by_the_name_the_play_bar_knows(self):
        # PLAY's bar tells xodus-cli from the game's own download by this
        # label, and names it instead of "Downloading Minecraft…" (#481).
        from bol.log import BolError
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "xodus"
            labels = []

            def offline(url, dest, label, *args, **kwargs):
                labels.append(label)
                raise BolError("offline")

            with mock.patch.object(xodus, "XODUS_REV", "testrev"), \
                    mock.patch.object(xodus, "XODUS_ARCHIVE_SHA256", "00" * 32), \
                    mock.patch.object(xodus, "XODUS_DIR", target), \
                    mock.patch.object(xodus, "XODUS_BIN", target / "xodus-cli"), \
                    mock.patch.object(xodus, "CACHE", base / "cache"), \
                    mock.patch.object(xodus, "download", offline), \
                    mock.patch.object(xodus.sys, "argv",
                                      [str(base / "none" / "launcher")]), \
                    mock.patch.dict(os.environ, {"APPIMAGE": ""}), \
                    self.assertRaises(xodus.XodusError):
                xodus.ensure_cli()

            self.assertEqual(labels, [xodus.CLI_LABEL])

    def test_unset_pin_refuses_to_install_anything(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            asset = base / "sibling" / "xodus-cli-testrev.tar.gz"
            _cli_archive(asset)
            target = base / "xodus"

            with mock.patch.object(xodus, "XODUS_REV", "testrev"), \
                    mock.patch.object(xodus, "XODUS_ARCHIVE_SHA256", ""), \
                    mock.patch.object(xodus, "XODUS_DIR", target), \
                    mock.patch.object(xodus, "XODUS_BIN", target / "xodus-cli"), \
                    mock.patch.object(xodus.sys, "argv",
                                      [str(asset.parent / "launcher")]), \
                    self.assertRaises(xodus.XodusError) as raised:
                xodus.ensure_cli()

            self.assertIn("XODUS_ARCHIVE_SHA256", str(raised.exception))


class FirstInstallRaceTests(unittest.TestCase):
    """A sign-in and PLAY both fetched xodus-cli on a first start: two
    downloads into one .part file, and PLAY failed on the file the sign-in
    had already renamed, "[Errno 2] No such file or directory" (#481)."""

    def test_two_first_installs_download_once_and_both_succeed(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            published = base / "published" / "xodus-cli-testrev.tar.gz"
            digest = _cli_archive(published)
            target = base / "xodus"
            started, release = threading.Event(), threading.Event()
            calls, results, errors = [], [], []

            def slow_download(url, dest, *args, **kwargs):
                calls.append(url)
                part = Path(dest).with_name(Path(dest).name + ".part")
                part.parent.mkdir(parents=True, exist_ok=True)
                part.write_bytes(published.read_bytes())
                started.set()
                release.wait(10)
                part.replace(dest)
                return dest

            def install():
                try:
                    results.append(xodus.ensure_cli())
                except BaseException as exc:  # noqa: BLE001 - examined below
                    errors.append(exc)

            with mock.patch.object(xodus, "XODUS_REV", "testrev"), \
                    mock.patch.object(xodus, "XODUS_ARCHIVE_SHA256", digest), \
                    mock.patch.object(xodus, "XODUS_DIR", target), \
                    mock.patch.object(xodus, "XODUS_BIN", target / "xodus-cli"), \
                    mock.patch.object(xodus, "CACHE", base / "cache"), \
                    mock.patch.object(xodus, "download", slow_download), \
                    mock.patch.object(xodus.sys, "argv",
                                      [str(base / "none" / "launcher")]), \
                    mock.patch.dict(os.environ, {"APPIMAGE": ""}):
                first = threading.Thread(target=install)
                first.start()
                self.assertTrue(started.wait(5))
                second = threading.Thread(target=install)
                second.start()
                time.sleep(0.5)
                release.set()
                first.join(10)
                second.join(10)

            self.assertEqual(errors, [])
            self.assertEqual(len(calls), 1)
            self.assertEqual(results, [target / "xodus-cli"] * 2)


# What `xodus-cli login` leaves in the keyring, reduced to the entry names the
# launcher reads.
SIGNED_IN = (b'(service: "Xodus Service", user: "device-tokens")'
             b'(service: "Xodus Service", user: "user-tokens")'
             b'(service: "Xodus Service", user: "user-DA")')


def pretty_keyring(**entries):
    """A keyring as keyring-core's file store writes it: RON, pretty-printed,
    each secret a list of byte values one to a line. ``entries`` maps an
    entry name (dashes as underscores, but for "dev_license", which has
    one) to its secret."""
    lines = ["{"]
    for name, secret in entries.items():
        if name != "dev_license":
            name = name.replace("_", "-")
        lines += ["    (",
                  '        service: "Xodus Service",',
                  f'        user: "{name}",',
                  "    ): {",
                  '        "6f1d0c2e-3b9a-4c1e-8d2f-0a5b7c9e1f34": (',
                  "            secret: ["]
        lines += [f"                {byte}," for byte in secret]
        lines += ["            ],",
                  "            comment: None,",
                  "            creation_date: None,",
                  "        ),",
                  "    },"]
    lines.append("}")
    return ("\n".join(lines) + "\n").encode()


def account_keyring(puid, username="player@example.com"):
    """A keyring signed in to one account, as `xodus-cli login` leaves it."""
    user = ('{"puid":"%s","username":"%s"}' % (puid, username)).encode()
    return pretty_keyring(dev_license=b"{}", device_tokens=b"{}",
                          user_tokens=b"{}", user_DA=user)


class KeyringAccountTests(unittest.TestCase):
    """#463: which account a sign-in holds, so the launcher can tell the
    account the game plays as from the one that downloads it."""

    def test_the_account_is_read_from_its_user_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            keyring = Path(tmp) / ".xodus-keyring.ron"
            keyring.write_bytes(account_keyring("0003BFFD12345678",
                                                "Steve@Example.com"))
            self.assertEqual(xodus.keyring_account(keyring),
                             {"puid": "0003BFFD12345678",
                              "username": "Steve@Example.com"})

    def test_the_download_keyring_is_the_default(self):
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp) as home:
            home.mkdir(parents=True)
            (home / ".xodus-keyring.ron").write_bytes(account_keyring("42"))
            self.assertEqual(xodus.keyring_account()["puid"], "42")

    def test_a_compact_keyring_reads_the_same(self):
        with tempfile.TemporaryDirectory() as tmp:
            keyring = Path(tmp) / ".xodus-keyring.ron"
            user = list(b'{"puid":"7","username":"a@b.c"}')
            keyring.write_bytes(
                b'{(service: "Xodus Service", user: "user-tokens"): '
                b'{"u1": (secret: [123, 125], comment: None, '
                b'creation_date: None)}, '
                b'(service: "Xodus Service", user: "user-DA"): '
                b'{"u2": (secret: ' + str(user).encode() + b', '
                b'comment: None, creation_date: None)}}')
            self.assertEqual(xodus.keyring_account(keyring)["puid"], "7")

    def test_a_signed_out_or_unreadable_keyring_holds_no_account(self):
        with tempfile.TemporaryDirectory() as tmp:
            keyring = Path(tmp) / ".xodus-keyring.ron"
            self.assertIsNone(xodus.keyring_account(keyring))
            # Signed out: `xodus-cli logout` keeps only the device.
            keyring.write_bytes(pretty_keyring(dev_license=b"{}"))
            self.assertIsNone(xodus.keyring_account(keyring))
            keyring.write_bytes(SIGNED_IN)
            self.assertIsNone(xodus.keyring_account(keyring))
            keyring.write_bytes(pretty_keyring(user_tokens=b"{}",
                                               user_DA=b"not json"))
            self.assertIsNone(xodus.keyring_account(keyring))


class SignedInTests(unittest.TestCase):
    @contextlib.contextmanager
    def _keyring(self, tmp, body):
        with _own_home(tmp) as home:
            home.mkdir(parents=True)
            (home / ".xodus-keyring.ron").write_bytes(body)
            yield

    def test_device_credentials_alone_are_not_a_sign_in(self):
        # Every xodus command that needs an identity provisions device
        # credentials first, so the keyring exists long before anyone signs in.
        with tempfile.TemporaryDirectory() as tmp, \
                self._keyring(tmp, b'("device-tokens",("dev_license","..."))'):
            self.assertFalse(xodus.signed_in())

    def test_a_signed_in_account_is_a_sign_in(self):
        with tempfile.TemporaryDirectory() as tmp, \
                self._keyring(tmp, SIGNED_IN):
            self.assertTrue(xodus.signed_in())

    def test_user_tokens_without_the_account_are_not_a_sign_in(self):
        # Every license request reads the account's "user-DA" entry too; a
        # keyring without it made the download panic on NotFound (#260).
        with tempfile.TemporaryDirectory() as tmp, \
                self._keyring(tmp, b'("device-tokens",...)("user-tokens",...)'):
            self.assertFalse(xodus.signed_in())

    def test_a_missing_keyring_is_not_a_sign_in(self):
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp):
            self.assertFalse(xodus.signed_in())


class XodusHomeTests(unittest.TestCase):
    """Where the Microsoft Store session is kept (issue #198).

    Xodus writes its keyring to $HOME, and inside the Flatpak $HOME is a tmpfs
    that goes away with the sandbox. That is not an ordinary sign-out: with no
    device credentials on file the next command provisions a *new* Microsoft
    device, and an account may hold ten before the Store refuses to license
    the game at all.
    """

    def _legacy(self, tmp, body=SIGNED_IN):
        path = Path(tmp) / "home" / ".xodus-keyring.ron"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        # What Xodus itself leaves in a home directory: File::create, so
        # 0666 & ~umask -- the mode the Steam Deck report showed.
        os.chmod(path, 0o644)
        return path

    def test_xodus_runs_in_a_home_of_the_launchers_own(self):
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp) as home, \
                mock.patch.object(xodus.webview, "apply", return_value={}):
            env = xodus._env(Path("/opt/xodus-cli"))

        self.assertEqual(env["HOME"], str(home))

    def test_a_world_readable_keyring_is_made_private(self):
        # Xodus writes the keyring with a plain fs::write, so every install
        # signed in before #379 has it 0644 -- with the account's Passport
        # session in it. fs::write keeps the mode on later rewrites.
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp) as home, \
                mock.patch.object(xodus.webview, "apply", return_value={}):
            home.mkdir(mode=0o700)
            keyring = home / ".xodus-keyring.ron"
            keyring.write_bytes(SIGNED_IN)
            os.chmod(keyring, 0o644)

            xodus._env(Path("/opt/xodus-cli"))

            self.assertEqual(keyring.stat().st_mode & 0o777, 0o600)
            self.assertEqual(keyring.read_bytes(), SIGNED_IN)

    def test_no_keyring_is_made_up(self):
        # Xodus cannot parse an empty keyring, so none is created to chmod.
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp) as home, \
                mock.patch.object(xodus.webview, "apply", return_value={}):
            xodus._env(Path("/opt/xodus-cli"))

            self.assertFalse((home / ".xodus-keyring.ron").exists())

    def test_a_trace_level_from_the_shell_does_not_reach_xodus(self):
        # At trace, xodus-cli logs decrypted request bodies -- the RST2.srf
        # token exchanges -- into logs/store-*.log (#379).
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp), \
                mock.patch.object(xodus.webview, "apply", return_value={}), \
                mock.patch.dict(os.environ, {"XODUS_LOG": "trace"}):
            os.environ.pop("BOL_XODUS_LOG", None)
            env = xodus._env(Path("/opt/xodus-cli"))

        self.assertNotIn("XODUS_LOG", env)

    def test_the_launchers_own_switch_stops_at_debug(self):
        cases = {
            "trace": "debug",
            "TRACE": "debug",
            "info": "info",
            "xodus=trace,reqwest=trace": "xodus=debug,reqwest=debug",
            "warn,xodus_cli=debug": "warn,xodus_cli=debug",
        }
        for asked, passed in cases.items():
            with self.subTest(asked=asked), \
                    tempfile.TemporaryDirectory() as tmp, _own_home(tmp), \
                    mock.patch.object(xodus.webview, "apply",
                                      return_value={}), \
                    mock.patch.dict(os.environ, {"BOL_XODUS_LOG": asked,
                                                 "XODUS_LOG": "trace"}):
                env = xodus._env(Path("/opt/xodus-cli"))

            self.assertEqual(env["XODUS_LOG"], passed)

    def test_the_home_is_private(self):
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp) as home:
            xodus.home()

            # It holds the tokens that are the account.
            self.assertEqual(home.stat().st_mode & 0o777, 0o700)

    def test_a_sign_in_made_before_the_move_is_taken_along(self):
        # Signing in again is not free: it spends one of the ten devices.
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp) as home:
            legacy = self._legacy(tmp)

            self.assertTrue(xodus.signed_in())

            copied = home / ".xodus-keyring.ron"
            self.assertEqual(copied.read_bytes(), legacy.read_bytes())
            # Tighter than the file it came from: these tokens are the
            # account, and the launcher owns where they land now.
            self.assertEqual(copied.stat().st_mode & 0o777, 0o600)
            # Copied, not moved: an older launcher on the same machine keeps
            # the session it wrote.
            self.assertTrue(legacy.exists())

    def test_the_session_in_use_is_never_overwritten_by_the_old_one(self):
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp) as home:
            self._legacy(tmp, b'("user-tokens","stale")')
            home.mkdir(parents=True)
            (home / ".xodus-keyring.ron").write_bytes(b'("user-tokens","live")')

            xodus.home()

            self.assertEqual((home / ".xodus-keyring.ron").read_bytes(),
                             b'("user-tokens","live")')

    def test_asking_whether_anyone_is_signed_in_writes_nothing(self):
        # Every window refresh asks; doctor asks. None of them is a reason to
        # create anything in the data directory.
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp) as home:
            self.assertFalse(xodus.signed_in())

            self.assertFalse(home.exists())

    def test_unlinking_the_account_drops_the_copy_left_behind(self):
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp), \
                mock.patch.object(xodus, "ensure_cli",
                                  return_value=Path("/bin/true")), \
                mock.patch.object(xodus.webview, "apply", return_value={}):
            legacy = self._legacy(tmp)
            xodus.signed_in()

            xodus.logout()

            # "Unlink this account" cannot leave live tokens in $HOME.
            self.assertFalse(legacy.exists())

    def test_a_keyring_that_cannot_be_copied_is_not_a_sign_in(self):
        # Whatever goes wrong here, the launcher has to keep working: it can
        # offer the sign-in, which is worth one device rather than a crash.
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp), \
                mock.patch.object(xodus, "_WARNED", {}), \
                mock.patch.object(xodus.tempfile, "mkstemp",
                                  side_effect=OSError("no space")), \
                mock.patch.object(xodus, "warn") as warned:
            self._legacy(tmp)

            self.assertFalse(xodus.signed_in())
            self.assertFalse(xodus.signed_in())

        self.assertEqual(warned.call_count, 1)

    def test_a_home_that_cannot_be_created_is_reported_once(self):
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp), \
                mock.patch.object(xodus.Path, "mkdir",
                                  side_effect=OSError("read-only")), \
                mock.patch.object(xodus, "_WARNED", {}), \
                mock.patch.object(xodus, "warn") as warned:
            xodus.home()
            xodus.home()

        self.assertEqual(warned.call_count, 1)


class FailureLineTests(unittest.TestCase):
    def test_a_panic_reports_its_message_not_the_backtrace_note(self):
        tail = [
            "thread 'main' (586427) panicked at src/package.rs:86:50:",
            "called `Result::unwrap()` on an `Err` value: NotFound",
            "note: run with `RUST_BACKTRACE=1` environment variable",
        ]
        # Taking the last line would report the note and hide the cause.
        self.assertEqual(xodus._failure_line(tail),
                         "called `Result::unwrap()` on an `Err` value: NotFound")

    def test_an_ordinary_error_reports_its_last_line(self):
        self.assertEqual(
            xodus._failure_line(["connecting", "", "could not reach the CDN"]),
            "could not reach the CDN")

    def test_nothing_printed_reports_nothing(self):
        self.assertEqual(xodus._failure_line([]), "")


class InstallErrorTests(unittest.TestCase):
    def setUp(self):
        # install() records what the downloader printed; nothing here is
        # allowed near the launcher's real data directory.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.object(xodus, "DOWNLOAD_LOG",
                                  Path(tmp.name) / "store-download.log")
        patch.start()
        self.addCleanup(patch.stop)

    def _patched(self, code, tail):
        return (
            mock.patch.object(xodus, "ensure_cli",
                              return_value=Path("/bin/true")),
            mock.patch.object(xodus, "signed_in", return_value=True),
            mock.patch.object(xodus, "_run_streaming",
                              return_value=(code, tail)),
            # The pre-flight room check asks the CDN how big the package is;
            # nothing here is allowed near the network.
            mock.patch.object(xodus, "_package_size", return_value=0),
        )

    def test_unowned_game_is_reported_as_ownership(self):
        ensure, signed, stream, size = self._patched(
            1, ["Package was not found, is it owned by the user?"])
        with tempfile.TemporaryDirectory() as tmp, \
                ensure, signed, stream, size:
            with self.assertRaises(xodus.NotOwned) as raised:
                xodus.install("9NBLGGH2JHXJ", Path(tmp))
        self.assertIn("does not own", str(raised.exception))
        # Its steps are the player's: another account, another platform.
        self.assertTrue(raised.exception.player_fixable)
        # #529: the Download Minecraft row has no sign-out; "Use another
        # account" is what it offers.
        self.assertIn('click "Use another account" next to Download '
                      'Minecraft', str(raised.exception))
        self.assertNotIn("sign out of Download Minecraft",
                         str(raised.exception))

    def test_device_limit_and_full_disk_are_the_players_to_fix(self):
        from bol.log import is_fixable
        for text in (["Device group is full"],
                     ["not enough free disk space on /home: need 2 bytes"]):
            ensure, signed, stream, size = self._patched(1, text)
            with tempfile.TemporaryDirectory() as tmp, \
                    ensure, signed, stream, size:
                with self.assertRaises(xodus.XodusError) as raised:
                    xodus.install("9NBLGGH2JHXJ", Path(tmp))
            self.assertTrue(is_fixable(raised.exception), text)

    def test_expired_session_is_reported_as_sign_in(self):
        ensure, signed, stream, size = self._patched(1, ["Invalid STS token"])
        with tempfile.TemporaryDirectory() as tmp, \
                ensure, signed, stream, size:
            with self.assertRaises(xodus.NotSignedIn):
                xodus.install("9NBLGGH2JHXJ", Path(tmp))

    def test_an_exhausted_device_pool_says_where_devices_are_removed(self):
        # The account is out of Store devices -- most likely because every
        # Flatpak restart claimed another one (issue #198). Microsoft's own
        # sentence does not say where they are given back.
        ensure, signed, stream, size = self._patched(1, [
            "not entitled to this content: Device group is full, please "
            "remove a device and try again."])
        with tempfile.TemporaryDirectory() as tmp, \
                ensure, signed, stream, size:
            with self.assertRaises(xodus.XodusError) as raised:
                xodus.install("9NBLGGH2JHXJ", Path(tmp))
        message = str(raised.exception)
        self.assertIn("account.microsoft.com/devices/content", message)
        # Not an ownership failure, which is what "not entitled" looks like.
        self.assertNotIsInstance(raised.exception, xodus.NotOwned)

    def test_a_licence_type_the_downloader_cannot_name_is_explained(self):
        # Microsoft issued the licence for a "Trial" entitlement, and the
        # pinned xodus-cli deserializes four types that are not that one, so
        # it panicked in the middle of the download instead of ever saying
        # the word licence.
        ensure, signed, stream, size = self._patched(101, [
            "thread 'main' panicked at "
            "crates/xodus/src/licensing/content.rs:76:64:",
            'called `Result::unwrap()` on an `Err` value: Custom("unknown '
            'variant `Trial`, expected one of `Device`, `User`, `Full`, '
            '`KeyHolder`")',
            "note: run with `RUST_BACKTRACE=1` environment variable",
        ])
        with tempfile.TemporaryDirectory() as tmp, \
                ensure, signed, stream, size:
            with self.assertRaises(xodus.XodusError) as raised:
                xodus.install("9NBLGGH2JHXJ", Path(tmp))
        message = str(raised.exception)
        self.assertIn("licence", message)
        self.assertNotIn("unwrap", message)
        # The account holds a licence -- reading it is what failed -- so this
        # is not the "you do not own it" answer.
        self.assertNotIsInstance(raised.exception, xodus.NotOwned)

    def test_a_licence_the_patched_downloader_refuses_is_explained(self):
        # What the same failure says once the patched binary is what runs:
        # a printed reason, and exit 0 like every other early return.
        ensure, signed, stream, size = self._patched(0, [
            "the license could not be read: unknown variant `Trial`"])
        with tempfile.TemporaryDirectory() as tmp, \
                ensure, signed, stream, size:
            with self.assertRaises(xodus.XodusError) as raised:
                xodus.install("9NBLGGH2JHXJ", Path(tmp))
        self.assertIn("licence", str(raised.exception))

    def test_other_failures_keep_the_last_line(self):
        ensure, signed, stream, size = self._patched(1, ["", "disk on fire"])
        with tempfile.TemporaryDirectory() as tmp, \
                ensure, signed, stream, size:
            with self.assertRaises(xodus.XodusError) as raised:
                xodus.install("9NBLGGH2JHXJ", Path(tmp))
        self.assertIn("disk on fire", str(raised.exception))

    def test_signed_out_never_starts_a_download(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(xodus, "ensure_cli",
                                  return_value=Path("/bin/true")), \
                mock.patch.object(xodus, "signed_in", return_value=False), \
                mock.patch.object(xodus, "_run_streaming") as stream:
            with self.assertRaises(xodus.NotSignedIn):
                xodus.install("9NBLGGH2JHXJ", Path(tmp))
        stream.assert_not_called()


def _install_build(dest):
    """Write what a finished xodus-cli download leaves behind."""
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "Minecraft.Windows.exe").write_bytes(b"MZ")
    (dest / "appxmanifest.xml").write_text("<Package/>")
    (dest / ".xodus-streaming.msixvc").write_bytes(b"cache")


class InstallCacheTests(unittest.TestCase):
    """A retry has to be a retry.

    xodus-cli re-opens the package cache it left in the destination, so a
    short one poisons every later attempt: it panics reading past the end
    ("cache ended before cached_len"), or exits 0 with an empty delta and
    installs nothing at all.
    """

    def setUp(self):
        # install() records what the downloader printed; nothing here is
        # allowed near the launcher's real data directory.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.object(xodus, "DOWNLOAD_LOG",
                                  Path(tmp.name) / "store-download.log")
        patch.start()
        self.addCleanup(patch.stop)

    def _install(self, dest, runs, product="9NBLGGH2JHXJ", size=0,
                 free=40 << 30):
        calls = []

        def fake(cmd, progress=None, record=None):
            calls.append(cmd[2])
            code, tail = runs[len(calls) - 1](dest)
            # As _run_streaming does: what the downloader printed goes to
            # the download log.
            for line in tail if record else ():
                record(line)
            return code, tail

        # A fixed figure, so the suite does not depend on the disk it runs on.
        room = mock.patch.object(xodus, "_free_space", return_value=free) \
            if free is not None else contextlib.nullcontext()
        with mock.patch.object(xodus, "ensure_cli",
                               return_value=Path("/bin/true")), \
                mock.patch.object(xodus, "signed_in", return_value=True), \
                mock.patch.object(xodus, "_package_size", return_value=size), \
                room, \
                mock.patch.object(xodus, "_run_streaming", side_effect=fake):
            try:
                xodus.install(product, dest)
            except xodus.XodusError as exc:
                return calls, exc
        return calls, None

    _MIRRORS = ["http://assets1.xboxlive.com/14/a.msixvc",
                "http://assets2.xboxlive.com/14/a.msixvc"]

    @staticmethod
    def _reqwest_failed(host, cause):
        """xodus-cli's panic when reqwest fails on ``host``, ``cause`` being
        the error's source as reqwest's Debug output spells it."""
        return lambda d: (101, [
            "thread 'main' (100751) panicked at crates/xodus-cli/src/"
            "commands/streaming.rs:132:10:",
            "ok: Custom { kind: Other, error: reqwest::Error { kind: "
            f'Request, url: "http://{host}/14/a.msixvc", source: {cause} }} }}',
            "note: run with `RUST_BACKTRACE=1` environment variable to "
            "display a backtrace"])

    def _every_round_fails(self, first, second):
        """Install from both mirrors, ``first`` and ``second`` failing each
        time they are tried; what was tried, the error and the warnings."""
        rounds = 1 + xodus._NETWORK_ROUNDS
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(xodus, "_NETWORK_PAUSE", 0), \
                mock.patch.object(xodus, "warn") as warned:
            dest = Path(tmp) / "1.26.70.3"
            calls, exc = self._install(dest, [first, second] * rounds,
                                       self._MIRRORS)
        self.assertIsInstance(exc, xodus.XodusError)
        said = " ".join(call.args[0] for call in warned.call_args_list)
        return calls, str(exc), said

    def test_a_failed_download_drops_the_cache_it_left_behind(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.42.1"
            dest.mkdir()
            (dest / ".xodus-streaming.msixvc").write_bytes(b"truncated")
            (dest / ".xodus-streaming-tmp.msixvc").write_bytes(b"partial")
            _, exc = self._install(dest, [lambda d: (101, ["panicked at x:1:2", "ok: Header(Io(...))"])])
            self.assertIsNotNone(exc)
            self.assertEqual(list(dest.glob(".xodus-streaming*")), [])

    def test_a_failed_reinstall_keeps_a_playable_builds_cache(self):
        # xodus-cli run decrypts the keep_encrypted segments out of that file
        # at every launch, so deleting it would break the build still on disk.
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.44.3"
            _install_build(dest)
            (dest / ".xodus-streaming-tmp.msixvc").write_bytes(b"partial")
            self._install(dest, [lambda d: (1, ["the CDN hung up"])])
            self.assertTrue((dest / ".xodus-streaming.msixvc").exists())
            self.assertFalse((dest / ".xodus-streaming-tmp.msixvc").exists())

    def test_exiting_zero_without_installing_anything_is_a_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.42.1"
            dest.mkdir()
            (dest / ".xodus-streaming.msixvc").write_bytes(b"truncated")
            _, exc = self._install(dest, [lambda d: (0, ["Complete"])])
            self.assertIn("installed no game", str(exc))
            self.assertEqual(list(dest.glob(".xodus-streaming*")), [])

    def test_exiting_zero_without_the_package_is_a_failure(self):
        # Every path that ends xodus-cli early -- no licence, no disk space --
        # returns before it renames the package into place, and still exits 0.
        # Over an older build already unpacked here that read as a finished
        # install, and the game died at launch instead, on a package that was
        # never written.
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.44.3"
            _install_build(dest)
            (dest / xodus.PACKAGE_CACHE).unlink()
            _, exc = self._install(
                dest,
                [lambda d: (0, ["not enough free disk space on /home: need "
                                "8 bytes, have 4 bytes (files: 8)"])])
            self.assertIsNotNone(exc)
            self.assertIn("not enough room", str(exc))

    def test_a_truncated_mirror_falls_through_to_the_next_one(self):
        mirrors = ["http://assets1.xboxlive.com/a.msixvc",
                   "http://assets2.xboxlive.com/a.msixvc"]
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.42.1"

            def truncated(d):
                (d / ".xodus-streaming.msixvc").write_bytes(b"short")
                return (101, ["panicked at x:1:2", "ok: Header(Io(...))"])

            def complete(d):
                _install_build(d)
                return (0, ["Complete"])

            calls, exc = self._install(dest, [truncated, complete], mirrors)
            self.assertIsNone(exc)
            self.assertEqual(calls, mirrors)
            # The good mirror's cache survives; only the bad one's was dropped.
            self.assertTrue((dest / ".xodus-streaming.msixvc").exists())

    _TIMED_OUT = (101, [
        "thread 'main' panicked at crates/xodus-cli/src/commands/"
        "streaming.rs:120:10:",
        'ok: Custom { kind: Other, error: reqwest::Error { kind: Request, '
        'url: "http://assets2.xboxlive.com/a.msixvc", source: hyper::Error('
        'Io, Os { code: 110, kind: TimedOut, message: "Connection timed '
        'out" }) } }'])

    def test_a_dropped_connection_gets_another_round_of_mirrors(self):
        # #443: one drop on each of the two mirrors, seconds apart, ended
        # the whole install.
        mirrors = ["http://assets1.xboxlive.com/a.msixvc",
                   "http://assets2.xboxlive.com/a.msixvc"]

        def complete(d):
            _install_build(d)
            return (0, ["Complete"])

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(xodus, "_NETWORK_PAUSE", 0), \
                mock.patch.object(xodus, "warn") as warned:
            dest = Path(tmp) / "1.26.70.3"
            drop = lambda d: self._TIMED_OUT  # noqa: E731
            calls, exc = self._install(dest, [drop, drop, complete], mirrors)
        self.assertIsNone(exc)
        self.assertEqual(calls, mirrors + mirrors[:1])
        said = " ".join(call.args[0] for call in warned.call_args_list)
        self.assertIn("trying the Microsoft mirrors again", said)

    def test_a_network_that_stays_down_gives_up_after_a_few_rounds(self):
        mirrors = ["http://assets1.xboxlive.com/a.msixvc",
                   "http://assets2.xboxlive.com/a.msixvc"]
        rounds = 1 + xodus._NETWORK_ROUNDS
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(xodus, "_NETWORK_PAUSE", 0), \
                mock.patch.object(xodus, "warn"):
            dest = Path(tmp) / "1.26.70.3"
            calls, exc = self._install(
                dest, [lambda d: self._TIMED_OUT] * (2 * rounds), mirrors)
        self.assertIsInstance(exc, xodus.XodusError)
        self.assertEqual(calls, mirrors * rounds)

    def test_an_unreachable_network_is_waited_for_then_said_plainly(self):
        # #475: no route to either mirror. The install gave up after one
        # try of each and showed reqwest's Debug dump; github.com, which
        # has no IPv6 address, said the same in that session, so it was
        # the computer being offline, not one address family.
        mirrors = ["http://assets1.xboxlive.com/14/a.msixvc",
                   "http://assets2.xboxlive.com/14/a.msixvc"]

        def unreachable(host):
            return lambda d: (101, [
                "thread 'main' (100751) panicked at crates/xodus-cli/src/"
                "commands/streaming.rs:132:10:",
                "ok: Custom { kind: Other, error: reqwest::Error { kind: "
                f'Request, url: "http://{host}/14/a.msixvc", source: '
                "hyper_util::client::legacy::Error(Connect, ConnectError("
                '"tcp connect error", 192.0.2.10:80, Os { code: 101, kind: '
                'NetworkUnreachable, message: "Network is unreachable" })) } }',
                "note: run with `RUST_BACKTRACE=1` environment variable to "
                "display a backtrace"])

        rounds = 1 + xodus._NETWORK_ROUNDS
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(xodus, "_NETWORK_PAUSE", 0), \
                mock.patch.object(xodus, "warn") as warned:
            dest = Path(tmp) / "1.26.70.3"
            calls, exc = self._install(
                dest, [unreachable("assets1.xboxlive.com"),
                       unreachable("assets2.xboxlive.com")] * rounds, mirrors)
        self.assertEqual(calls, mirrors * rounds)
        said = " ".join(call.args[0] for call in warned.call_args_list)
        self.assertIn("trying the Microsoft mirrors again", said)
        message = str(exc)
        self.assertIn(
            "could not reach assets1.xboxlive.com or assets2.xboxlive.com "
            "(Network is unreachable)", message)
        self.assertIn("no route to the internet", message)
        self.assertNotIn("reqwest", message)

    def test_a_connection_that_keeps_dropping_is_said_plainly(self):
        # #443, round after round: one mirror's stream ended early, the
        # other's timed out, and what was left at the end was reqwest's
        # Debug dump.
        cut = lambda d: (101, [  # noqa: E731
            "thread 'main' panicked at crates/xodus-cli/src/commands/"
            "streaming.rs:120:10:",
            'no err: Custom { kind: UnexpectedEof, error: "upstream ended '
            'before requested prefix was cached" }'])
        timed_out = self._reqwest_failed(
            "assets2.xboxlive.com",
            "hyper_util::client::legacy::Error(SendRequest, hyper::Error(Io, "
            'Os { code: 110, kind: TimedOut, message: "Connection timed '
            'out" }))')
        calls, message, said = self._every_round_fails(cut, timed_out)
        self.assertEqual(calls, self._MIRRORS * (1 + xodus._NETWORK_ROUNDS))
        self.assertIn(
            "The Minecraft download failed: the connection to "
            "assets1.xboxlive.com or assets2.xboxlive.com timed out. Each of "
            "Microsoft's download servers was tried again", message)
        self.assertIn("Nothing is wrong with the account or the game", message)
        self.assertNotIn("reqwest", message)
        self.assertIn("the connection to assets1.xboxlive.com was cut. "
                      "Retrying from another Microsoft mirror", said)
        # The dump itself is kept for whoever reads the report.
        self.assertIn(
            "Error(SendRequest, hyper::Error(Io, Os { code: 110, kind: "
            "TimedOut", xodus.DOWNLOAD_LOG.read_text())

    _REFUSED_AT = (
        "hyper_util::client::legacy::Error(Connect, ConnectError(\"tcp "
        "connect error\", {address}, Os {{ code: 111, kind: "
        'ConnectionRefused, message: "Connection refused" }}))')

    def _refused(self, address):
        """Both mirrors refused at ``address``: what was tried, and the error."""
        cause = self._REFUSED_AT.format(address=address)
        calls, message, _ = self._every_round_fails(
            self._reqwest_failed("assets1.xboxlive.com", cause),
            self._reqwest_failed("assets2.xboxlive.com", cause))
        return calls, message

    def test_a_refused_connection_is_said_plainly(self):
        with mock.patch.object(xodus.proxy, "current_status",
                               return_value=None):
            calls, message = self._refused("192.0.2.10:80")
        # An answer rather than a drop: another round gets the same one.
        self.assertEqual(calls, self._MIRRORS)
        self.assertIn(
            "The Minecraft download failed: the connection to "
            "assets1.xboxlive.com or assets2.xboxlive.com was refused. "
            "Something between this computer and Microsoft refused it: a "
            "firewall", message)
        self.assertNotIn("reqwest", message)

    def test_a_name_a_dns_blocker_answered_is_said_plainly(self):
        # Pi-hole and AdGuard Home answer 0.0.0.0 (or ::) for a name they
        # block, and nothing listens there.
        for address, shown in (("0.0.0.0:80", "0.0.0.0"), ("[::]:80", "::")):
            with self.subTest(address=address), \
                    mock.patch.object(xodus.proxy, "current_status",
                                      return_value=None):
                _, message = self._refused(address)
                self.assertIn(
                    "assets1.xboxlive.com or assets2.xboxlive.com led to "
                    f"{shown}, where nothing answers. {shown} is not a "
                    "Microsoft server: it is the answer a DNS blocker gives",
                    message)
                self.assertNotIn("reqwest", message)

    @staticmethod
    def _busy(host, status="Status(503, None)"):
        """xodus-cli's panic when ``host`` answers that it cannot serve the
        package for now, as #499 reported it."""
        return lambda d: (101, [
            "thread 'main' (100751) panicked at crates/xodus-cli/src/"
            "commands/streaming.rs:132:10:",
            "ok: Custom { kind: Other, error: reqwest::Error { kind: "
            f'{status}, url: "http://{host}/14/a.msixvc" }} }}',
            "note: run with `RUST_BACKTRACE=1` environment variable to "
            "display a backtrace"])

    def _busy_install(self, runs):
        """Install from both mirrors through ``runs``: what was tried, the
        error, the warnings and the pauses between rounds."""
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(xodus, "_pause_download") as paused, \
                mock.patch.object(xodus, "warn") as warned:
            dest = Path(tmp) / "1.26.70.3"
            calls, exc = self._install(dest, runs, self._MIRRORS)
        said = " ".join(call.args[0] for call in warned.call_args_list)
        pauses = [call.args[0] for call in paused.call_args_list]
        return calls, exc, said, pauses

    def test_a_busy_cdn_is_asked_again_after_a_pause(self):
        # #499: both mirrors answered 503 a few seconds apart, and that was
        # the install's end. Microsoft's CDN is back within minutes.
        def complete(d):
            _install_build(d)
            return (0, ["Complete"])

        calls, exc, said, pauses = self._busy_install(
            [self._busy("assets1.xboxlive.com"),
             self._busy("assets2.xboxlive.com"),
             self._busy("assets1.xboxlive.com"), complete])
        self.assertIsNone(exc)
        self.assertEqual(calls, self._MIRRORS * 2)
        self.assertEqual(pauses, [xodus._BUSY_PAUSES[0]])
        self.assertIn("Microsoft's download servers are busy right now", said)
        self.assertIn("Trying every Microsoft mirror again in "
                      f"{xodus._BUSY_PAUSES[0]} seconds", said)

    def test_a_cdn_that_stays_busy_says_so_and_to_try_later(self):
        rounds = 1 + len(xodus._BUSY_PAUSES)
        calls, exc, _said, pauses = self._busy_install(
            [self._busy("assets1.xboxlive.com"),
             self._busy("assets2.xboxlive.com")] * rounds)
        self.assertEqual(calls, self._MIRRORS * rounds)
        # Longer each time, as an overloaded server needs.
        self.assertEqual(pauses, list(xodus._BUSY_PAUSES))
        self.assertEqual(pauses, sorted(pauses))
        message = str(exc)
        self.assertIn(
            "The Minecraft download failed: Microsoft's download servers are "
            "busy right now (assets1.xboxlive.com and assets2.xboxlive.com "
            "answer HTTP 503 Service Unavailable)", message)
        self.assertIn("Try again later.", message)
        self.assertNotIn("reqwest", message)
        # Nothing to report: the player can only wait.
        self.assertTrue(is_fixable(exc))
        # The dump itself is kept for whoever reads the report.
        self.assertIn("Status(503, None)", xodus.DOWNLOAD_LOG.read_text())

    def test_other_busy_answers_are_waited_out_too(self):
        for status, said in (("Status(429, None)", "HTTP 429 Too Many"),
                             ("Status(502, None)", "HTTP 502 Bad Gateway"),
                             ("Status(504, None)", "HTTP 504 Gateway")):
            with self.subTest(status=status):
                rounds = 1 + len(xodus._BUSY_PAUSES)
                calls, exc, _said, _pauses = self._busy_install(
                    [self._busy("assets1.xboxlive.com", status),
                     self._busy("assets2.xboxlive.com", status)] * rounds)
                self.assertEqual(calls, self._MIRRORS * rounds)
                self.assertIn(said, str(exc))

    def test_a_refusal_to_serve_is_not_waited_for(self):
        # 403 and 404 are answers about the package, not about the load:
        # asking again in a minute gets the same one.
        rounds = 1 + len(xodus._BUSY_PAUSES)
        calls, exc, _said, pauses = self._busy_install(
            [self._busy("assets1.xboxlive.com", "Status(404, None)"),
             self._busy("assets2.xboxlive.com", "Status(404, None)")]
            * rounds)
        self.assertEqual(calls, self._MIRRORS)
        self.assertEqual(pauses, [])
        self.assertNotIn("busy", str(exc))
        self.assertEqual(
            str(exc),
            "The Minecraft download failed: Microsoft's download servers "
            "assets1.xboxlive.com and assets2.xboxlive.com would not serve "
            "the package (HTTP 404 Not Found).")

    def test_a_refusal_to_serve_is_said_plainly(self):
        # #513: the server the Store named for a title answered 403, and the
        # player read reqwest's Debug dump.
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(xodus, "_pause_download") as paused, \
                mock.patch.object(xodus, "warn"):
            calls, exc = self._install(
                Path(tmp) / "current",
                [self._busy("assets1.xboxlive.cn", "Status(403, None)")],
                "9P5786PJB9RP")
        self.assertEqual(calls, ["9P5786PJB9RP"])
        paused.assert_not_called()
        self.assertEqual(
            str(exc),
            "The Minecraft download failed: Microsoft's download server "
            "assets1.xboxlive.cn would not serve the package (HTTP 403 "
            "Forbidden).")
        self.assertFalse(is_fixable(exc))
        self.assertIn("Status(403, None)", xodus.DOWNLOAD_LOG.read_text())

    @staticmethod
    def _none_served(*refusals):
        """What xodus-cli prints when no server the Store lists serves the
        package (64d39eb87a56-p16 on): why each one did not, then that none
        did. ``refusals`` are (host, status) pairs, in the Store's order."""
        return lambda d: (1, [
            "ok: Custom { kind: Other, error: reqwest::Error { kind: "
            f'{status}, url: "http://{host}/5/a.msixvc" }} }}'
            for host, status in refusals] + [
            f"No download server served the package ({len(refusals)} tried)"])

    def test_every_server_that_refused_is_named(self):
        # xodus-cli now asks each server the Store lists, one after the
        # other, before it gives up (#513).
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(xodus, "_pause_download") as paused, \
                mock.patch.object(xodus, "warn"):
            calls, exc = self._install(Path(tmp) / "current", [
                self._none_served(
                    ("assets1.xboxlive.cn", "Status(403, None)"),
                    ("assets2.xboxlive.cn", "Status(403, None)"),
                    ("assets1.xboxlive.com", "Status(404, None)"))],
                "9P5786PJB9RP")
        self.assertEqual(calls, ["9P5786PJB9RP"])
        paused.assert_not_called()
        self.assertEqual(
            str(exc),
            "The Minecraft download failed: Microsoft's download servers "
            "assets1.xboxlive.cn, assets2.xboxlive.cn and "
            "assets1.xboxlive.com would not serve the package (HTTP 403 "
            "Forbidden, HTTP 404 Not Found).")
        self.assertFalse(is_fixable(exc))

    def test_a_refusal_another_server_made_up_for_is_not_the_failure(self):
        # The first server refused, the next one served the package, and the
        # download failed later on something else: not a refusal.
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(xodus, "warn"):
            _calls, exc = self._install(Path(tmp) / "current", [
                lambda d: (101, [
                    "ok: Custom { kind: Other, error: reqwest::Error { kind: "
                    'Status(403, None), url: "http://assets1.xboxlive.cn/5/'
                    'a.msixvc" } }',
                    "thread 'main' (100751) panicked at crates/xodus-cli/src/"
                    "commands/streaming.rs:290:10:",
                    'no err: Custom { kind: InvalidData, error: "not an XVD '
                    'file" }',
                    "note: run with `RUST_BACKTRACE=1` environment variable "
                    "to display a backtrace"])],
                "9P5786PJB9RP")
        self.assertNotIn("would not serve the package", str(exc))
        self.assertIn("not an XVD file", str(exc))

    def test_a_refusal_from_another_service_is_not_the_package_server(self):
        # A status on a request that is not the package's says nothing of
        # the download servers.
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(xodus, "warn"):
            _calls, exc = self._install(Path(tmp) / "current", [
                lambda d: (101, [
                    "panicked at crates/xodus-cli/src/license.rs:40:5:",
                    "ok: reqwest::Error { kind: Status(403, None), url: "
                    '"https://licensing.mp.microsoft.com/v7.0/licenses" }'])],
                "9P5786PJB9RP")
        self.assertNotIn("would not serve the package", str(exc))

    def test_a_proxy_that_refuses_is_named_without_its_password(self):
        found = xodus.proxy.DetectedProxy(
            http="http://player:secret@127.0.0.1:3128", source="gnome")
        with mock.patch.object(xodus.proxy, "current_status",
                               return_value=found):
            _, message = self._refused("127.0.0.1:3128")
        self.assertIn(
            "the network proxy 127.0.0.1:3128 refused the connection to "
            "assets1.xboxlive.com or assets2.xboxlive.com. This session sends "
            "its connections through that proxy", message)
        self.assertIn("Settings ▸ Network turns the proxy off.", message)
        self.assertNotIn("secret", message)
        self.assertNotIn("reqwest", message)

    def test_a_broken_package_is_not_a_network_drop(self):
        mirrors = ["http://assets1.xboxlive.com/a.msixvc",
                   "http://assets2.xboxlive.com/a.msixvc"]
        broken = lambda d: (101, ["panicked at x:1:2",  # noqa: E731
                                  "ok: Header(Io(...))"])
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(xodus, "warn"):
            dest = Path(tmp) / "1.26.70.3"
            calls, exc = self._install(dest, [broken, broken], mirrors)
        self.assertIsInstance(exc, xodus.XodusError)
        self.assertEqual(calls, mirrors)

    def test_a_licence_failure_does_not_try_the_next_mirror(self):
        # Every mirror serves the same package, and the licence comes from the
        # licensing service rather than from any of them.
        mirrors = ["http://assets1.xboxlive.com/a.msixvc",
                   "http://assets2.xboxlive.com/a.msixvc"]
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.42.1"
            calls, exc = self._install(
                dest,
                [lambda d: (101, [
                    "thread 'main' panicked at content.rs:76:64:",
                    'called `Result::unwrap()` on an `Err` value: '
                    'Custom("unknown variant `Trial`, expected one of '
                    '`Device`, `User`, `Full`, `KeyHolder`")'])],
                mirrors)
        self.assertIsInstance(exc, xodus.XodusError)
        self.assertIn("licence", str(exc))
        self.assertEqual(calls, mirrors[:1])

    def test_a_server_name_that_does_not_resolve_is_explained(self):
        # What a DNS filter blocking xboxlive.com looks like from here: the
        # raw reqwest error was all the player was shown (#252).
        mirrors = ["http://assets1.xboxlive.com/Z/a.msixvc",
                   "http://assets2.xboxlive.com/Z/a.msixvc"]

        def unresolved(host):
            return lambda d: (101, [
                "thread 'main' panicked at crates/msixvc/src/lib.rs:1:2:",
                "ok: Custom { kind: Other, error: reqwest::Error { kind: "
                f'Request, url: "http://{host}/Z/a.msixvc", source: '
                "hyper_util::client::legacy::Error(Connect, ConnectError("
                '"dns error", Custom { kind: Uncategorized, error: "failed '
                'to lookup address information: Name or service not known" '
                "})) } }",
                "note: run with `RUST_BACKTRACE=1` environment variable to "
                "display a backtrace"])

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(xodus, "warn") as warned:
            dest = Path(tmp) / "1.26.45.1"
            calls, exc = self._install(
                dest, [unresolved("assets1.xboxlive.com"),
                       unresolved("assets2.xboxlive.com")], mirrors)

        # Different names, so the second mirror is still worth asking.
        self.assertEqual(calls, mirrors)
        message = str(exc)
        self.assertIn(
            "could not look up assets1.xboxlive.com or assets2.xboxlive.com "
            "(Name or service not known)", message)
        self.assertIn("*.xboxlive.com", message)
        self.assertNotIn("reqwest", message)
        self.assertIn("could not look up assets1.xboxlive.com",
                      warned.call_args.args[0])

    def test_an_unresolved_name_without_a_url_still_reads(self):
        text = ("failed to lookup address information: Temporary failure in "
                "name resolution")
        self.assertEqual(
            xodus._unresolved_clause(text, []),
            "this computer could not look up Microsoft's download server "
            "(Temporary failure in name resolution)")
        self.assertTrue(xodus._unresolved_advice([]).startswith(
            "The lookup failed in this computer's DNS"))

    def test_an_ownership_failure_does_not_try_the_next_mirror(self):
        mirrors = ["http://assets1.xboxlive.com/a.msixvc",
                   "http://assets2.xboxlive.com/a.msixvc"]
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.42.1"
            calls, exc = self._install(
                dest,
                [lambda d: (1, ["Package was not found, is it owned by the "
                                "user?"])],
                mirrors)
        self.assertIsInstance(exc, xodus.NotOwned)
        self.assertEqual(calls, mirrors[:1])


class InstallRoomTests(unittest.TestCase):
    """A download that cannot fit has to say so, in those words.

    Everything xodus-cli needs lands in the destination -- the package it
    streams through and the build decrypted out of it -- and a disk with a few
    hundred MiB left produced two failures that named neither: the cache write
    was refused mid-parse and xodus-cli panicked on the short read it took for
    a parse error ("cache ended before cached_len"), and once that cache was
    dropped the next attempt reached xodus-cli's own space check, which prints
    its verdict and exits 0 all the same.
    """

    def setUp(self):
        # install() records what the downloader printed; nothing here is
        # allowed near the launcher's real data directory.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.object(xodus, "DOWNLOAD_LOG",
                                  Path(tmp.name) / "store-download.log")
        patch.start()
        self.addCleanup(patch.stop)

    GIB = 1 << 30

    def _install(self, dest, runs, sources="9NBLGGH2JHXJ", size=0, free=0,
                 **options):
        calls = []

        def fake(cmd, progress=None, record=None):
            calls.append(cmd[2])
            return runs[len(calls) - 1](dest)

        # A list is what the disk filling up under the download looks like:
        # room at the pre-flight check, none by the time it failed.
        room = (mock.patch.object(xodus, "_free_space", side_effect=free)
                if isinstance(free, list) else
                mock.patch.object(xodus, "_free_space", return_value=free))
        with mock.patch.object(xodus, "ensure_cli",
                               return_value=Path("/bin/true")), \
                mock.patch.object(xodus, "signed_in", return_value=True), \
                mock.patch.object(xodus, "_package_size", return_value=size), \
                room, \
                mock.patch.object(xodus, "_run_streaming", side_effect=fake):
            try:
                xodus.install(sources, dest, **options)
            except xodus.XodusError as exc:
                return calls, exc
        return calls, None

    def test_a_repair_downloads_the_whole_build_again(self):
        # #524: the build in the folder lacks files of its own. xodus-cli
        # writes what differs from the package its completed cache holds,
        # not from the files on disk: with that cache left, a file the build
        # lacks that the package did not change would never come back.
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.71.1"
            _install_build(dest)
            (dest / "mods").mkdir()
            seen = []

            def complete(d):
                seen.append((d / xodus.PACKAGE_CACHE).exists())
                _install_build(d)
                return (0, ["Complete"])

            calls, exc = self._install(dest, [complete], size=3 * self.GIB,
                                       free=9 * self.GIB, repair=True)
            self.assertTrue((dest / "mods").is_dir())
        self.assertIsNone(exc)
        self.assertEqual(seen, [False])

    def test_a_repair_is_measured_as_the_whole_download_it_is(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.71.1"
            _install_build(dest)
            calls, exc = self._install(dest, [], size=3 * self.GIB,
                                       free=300 << 20, repair=True)
        self.assertEqual(calls, [])
        self.assertIn("not enough room", str(exc))

    def test_a_cache_left_by_an_unfinished_attempt_is_dropped_first(self):
        # xodus-cli truncates its work cache at every start, so a cache with
        # no build beside it resumes nothing -- it only makes the next delta
        # look empty, which is a download that "succeeds" and installs
        # nothing.
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.44.3"
            dest.mkdir(parents=True)
            (dest / xodus.PACKAGE_CACHE).write_bytes(b"left over")
            seen = []

            def complete(d):
                seen.append((d / xodus.PACKAGE_CACHE).exists())
                _install_build(d)
                return (0, ["Complete"])

            calls, exc = self._install(dest, [complete],
                                       size=3 << 30, free=40 << 30)
        self.assertIsNone(exc)
        self.assertEqual(len(calls), 1)
        self.assertEqual(seen, [False])

    def test_a_first_install_that_cannot_fit_never_starts(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls, exc = self._install(
                Path(tmp) / "1.26.44.3", [],
                size=3 * self.GIB, free=300 << 20)
        self.assertEqual(calls, [])
        message = str(exc)
        self.assertIn("not enough room", message)
        # The package is 3 GiB; what it takes to install it is that plus the
        # cache streamed beside it.
        self.assertIn("3.4 GiB", message)
        self.assertIn("300 MiB", message)

    def test_a_first_install_that_fits_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.44.3"

            def complete(d):
                _install_build(d)
                return (0, ["Complete"])

            calls, exc = self._install(dest, [complete],
                                       size=3 * self.GIB, free=9 * self.GIB)
        self.assertIsNone(exc)
        self.assertEqual(len(calls), 1)

    def test_an_update_is_not_measured_against_the_whole_package(self):
        # A build already here makes the download a delta of unknown size, so
        # the package's own figure would refuse updates that fit perfectly.
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.44.3"
            _install_build(dest)
            with mock.patch.object(xodus, "ensure_cli",
                                   return_value=Path("/bin/true")), \
                    mock.patch.object(xodus, "signed_in", return_value=True), \
                    mock.patch.object(xodus, "_package_size") as size, \
                    mock.patch.object(xodus, "_free_space",
                                      return_value=1 << 20), \
                    mock.patch.object(xodus, "_run_streaming",
                                      return_value=(0, ["Complete"])):
                xodus.install("9NBLGGH2JHXJ", dest)
            size.assert_not_called()

    def test_a_cache_that_read_back_short_on_a_full_disk_names_the_disk(self):
        panic = [
            "thread 'main' panicked at crates/msixvc/src/streaming.rs:1:1:",
            'ok: Header(Io(Custom { kind: UnexpectedEof, error: "cache ended '
            'before cached_len" }))',
            "note: run with `RUST_BACKTRACE=1` for a backtrace",
        ]
        mirrors = ["http://assets1.xboxlive.com/a.msixvc",
                   "http://assets2.xboxlive.com/a.msixvc"]
        with tempfile.TemporaryDirectory() as tmp:
            calls, exc = self._install(
                Path(tmp) / "1.26.44.3", [lambda d: (101, panic)],
                sources=mirrors, size=3 * self.GIB,
                free=[4 * self.GIB, 12 << 20, 12 << 20])
        message = str(exc)
        self.assertIn("not enough room", message)
        self.assertNotIn("cached_len", message)
        # The second mirror is the same package on another host; it cannot
        # make room.
        self.assertEqual(calls, mirrors[:1])

    PANIC = [
        "thread 'main' panicked at crates/msixvc/src/streaming.rs:1:1:",
        'ok: Header(Io(Custom { kind: UnexpectedEof, error: "cache ended '
        'before cached_len" }))',
    ]

    def test_a_cache_race_on_a_disk_with_room_is_simply_run_again(self):
        # The downloader reads its package cache back through a second handle
        # while tokio still has the write in flight, so it can find the file
        # short and take that for a corrupt package. Nothing here can order
        # those two operations; what it can do is run the download again.
        mirrors = ["http://assets1.xboxlive.com/a.msixvc",
                   "http://assets2.xboxlive.com/a.msixvc"]

        def complete(d):
            _install_build(d)
            return (0, ["Complete"])

        with tempfile.TemporaryDirectory() as tmp:
            calls, exc = self._install(
                Path(tmp) / "1.26.44.3",
                [lambda d: (101, self.PANIC), complete],
                sources=mirrors, size=3 * self.GIB, free=40 * self.GIB)
        self.assertIsNone(exc)
        # The same package on the same host, because the mirror was never the
        # problem.
        self.assertEqual(calls, mirrors[:1] * 2)

    def test_a_cache_race_that_never_clears_gives_up_in_plain_words(self):
        mirrors = ["http://assets1.xboxlive.com/a.msixvc",
                   "http://assets2.xboxlive.com/a.msixvc"]
        with tempfile.TemporaryDirectory() as tmp:
            calls, exc = self._install(
                Path(tmp) / "1.26.44.3",
                [lambda d: (101, self.PANIC)] * 8,
                sources=mirrors, size=3 * self.GIB, free=40 * self.GIB)
        # Three extra goes at the first mirror, then the second one, and no
        # unbounded loop.
        self.assertEqual(calls, mirrors[:1] * 4 + mirrors[1:])
        message = str(exc)
        # Whatever the cause, the sentence is about the download and the disk,
        # not about a Rust enum.
        self.assertNotIn("Header(Io(", message)
        self.assertIn("before the write landed", message)
        self.assertIn("40.0 GiB is free", message)

    def test_an_account_without_the_game_is_named_even_on_a_zero_exit(self):
        # get_license() prints its refusal and returns; the process still
        # exits 0, so this used to arrive as "installed no game".
        with tempfile.TemporaryDirectory() as tmp:
            calls, exc = self._install(
                Path(tmp) / "1.26.44.3",
                [lambda d: (0, ["not entitled to this content: The user does "
                                "not have an entitlement."])],
                size=3 * self.GIB, free=40 * self.GIB)
        self.assertIsInstance(exc, xodus.NotOwned)
        self.assertEqual(len(calls), 1)

    def test_an_expired_session_is_named_even_on_a_zero_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, exc = self._install(
                Path(tmp) / "1.26.44.3",
                [lambda d: (0, ["Unspported user token"])],
                size=3 * self.GIB, free=40 * self.GIB)
        self.assertIsInstance(exc, xodus.NotSignedIn)

    def test_a_refused_download_session_is_cleared_before_the_sign_in(self):
        # #412: the download's token exchange got a Fault, the launcher said
        # "session expired, sign in again", and the sign-in kept the refused
        # device session, so the next download failed the same way.
        lines = ["Failed to get exchange MS token",
                 "thread 'main' panicked at crates/xodus/src/api/xbox/"
                 "mod.rs:35:13:", "TODO"]
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(xodus._SESSION, refused=False), \
                mock.patch.object(xodus, "logout") as logout:
            calls, exc = self._install(
                Path(tmp) / "1.26.65.1", [lambda d: (101, lines)],
                size=3 * self.GIB, free=40 * self.GIB)
            # The account menu says so, and offers the sign-in (#512).
            self.assertTrue(xodus.session_refused())
        self.assertIsInstance(exc, xodus.NotSignedIn)
        self.assertIn("cleared it", str(exc))
        logout.assert_called_once_with()
        self.assertEqual(len(calls), 1)

    def test_a_fault_without_network_keeps_the_session(self):
        lines = ["Failed to get exchange MS token",
                 "error sending request for url (https://login.live.com/)"]
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(xodus, "logout") as logout:
            _, exc = self._install(
                Path(tmp) / "1.26.65.1", [lambda d: (101, lines)],
                size=3 * self.GIB, free=40 * self.GIB)
        logout.assert_not_called()
        self.assertNotIsInstance(exc, xodus.NotSignedIn)

    def test_a_refused_store_session_is_signed_out_and_asked_for_again(self):
        # #367: what the download ended on with xodus-cli up to -p8, and what
        # a later one says when the session is refused even signed in afresh.
        # It said to sign out from the account menu, which has no Sign out
        # for this account (#512): the launcher signs it out, and the sign-in
        # every NotSignedIn is offered makes a new session.
        for line in (
                "not implemented: Exchange token supports only singular "
                "token right now Fault(Fault)",
                "this device's Microsoft session was refused again after "
                "signing it in afresh: login.live.com refused the token "
                "request with a SOAP Fault (reqstatus: none)"):
            with self.subTest(line=line), \
                    tempfile.TemporaryDirectory() as tmp, \
                    mock.patch.dict(xodus._SESSION, refused=False), \
                    mock.patch.object(xodus, "logout") as logout:
                calls, exc = self._install(
                    Path(tmp) / "1.26.44.3", [lambda d, line=line: (1, [line])],
                    size=3 * self.GIB, free=40 * self.GIB)
                self.assertIsInstance(exc, xodus.SessionRefused)
                self.assertIsInstance(exc, xodus.NotSignedIn)
                self.assertIn("signed it out", str(exc))
                self.assertNotIn("account menu", str(exc))
                logout.assert_called_once_with()
                self.assertTrue(xodus.session_refused())
                # Every mirror is signed with the same session.
                self.assertEqual(len(calls), 1)

    def test_a_second_attempt_without_network_is_not_a_refusal(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(xodus._SESSION, refused=False), \
                mock.patch.object(xodus, "logout") as logout:
            _, exc = self._install(
                Path(tmp) / "1.26.44.3",
                [lambda d: (1, ["this device's Microsoft session was refused "
                                "again after signing it in afresh: Error "
                                "making a request reqwest::Error { kind: "
                                "Request }"])] * 3,
                size=3 * self.GIB, free=40 * self.GIB)
            self.assertFalse(xodus.session_refused())
        self.assertNotIsInstance(exc, xodus.NotSignedIn)
        logout.assert_not_called()

    def test_an_http_refusal_is_a_refusal_not_the_network(self):
        # reqwest names an HTTP status the same way as a dropped connection;
        # Microsoft answering 401 is a refusal, and its fix is signing in.
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(xodus._SESSION, refused=False), \
                mock.patch.object(xodus, "logout") as logout:
            _, exc = self._install(
                Path(tmp) / "1.26.44.3",
                [lambda d: (1, ["this device's Microsoft session was refused "
                                "again after signing it in afresh: "
                                "reqwest::Error { kind: Status(401), url: "
                                "\"https://login.live.com/RST2.srf\" }"])] * 3,
                size=3 * self.GIB, free=40 * self.GIB)
        self.assertNotIn("Could not reach Microsoft", str(exc))
        self.assertIsInstance(exc, xodus.SessionRefused)
        logout.assert_called_once_with()

    def test_a_download_that_installed_nothing_repeats_what_it_printed(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, exc = self._install(
                Path(tmp) / "1.26.44.3",
                [lambda d: (0, ["unexpected number of content keys 0"])],
                size=3 * self.GIB, free=40 * self.GIB)
        self.assertIn("unexpected number of content keys 0", str(exc))


class GameRootTests(unittest.TestCase):
    def test_a_complete_build_is_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "1.26.44.3"
            _install_build(dest / "games")
            self.assertEqual(xodus.game_root(dest), dest / "games")

    def test_an_exe_without_a_manifest_is_a_truncated_install(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            (dest / "Minecraft.Windows.exe").write_bytes(b"MZ")
            self.assertIsNone(xodus.game_root(dest))

    def test_a_missing_directory_is_not_a_build(self):
        self.assertIsNone(xodus.game_root(Path("/nonexistent/build")))


class ProgressTests(unittest.TestCase):
    def test_only_the_total_bar_drives_progress(self):
        seen = []
        tail = []
        # Per-file bars would make the launcher's progress jump backwards.
        xodus._consume(
            "...raries\\Minecraft.Windows.exe    1.00 MiB/    2.00 MiB",
            tail, seen.append)
        self.assertEqual(seen, [])

        captured = []
        xodus._consume(
            "Downloading    431.00 MiB/    862.00 MiB     12.00 MiB [###] 50%",
            tail, lambda done, total: captured.append((done, total)))
        self.assertEqual(captured, [(431 << 20, 862 << 20)])

    def test_a_segment_bar_labelled_downloading_is_not_the_total_bar(self):
        # #223: a per-file/segment bar can be captioned "Downloading <name>"
        # rather than a bare filename. A prefix match on "downloading" would
        # take its own (small, near-full) total for the aggregate one, and
        # the launcher would show a percentage against the wrong package
        # entirely for a frame -- "off the rails" until the real bar, whose
        # label is exactly "Downloading", corrects it.
        seen = []
        tail = []
        xodus._consume(
            "Downloading segment_0000.msixvc    3.90 MiB/    4.00 MiB",
            tail, seen.append)
        self.assertEqual(seen, [])

        captured = []
        xodus._consume(
            "Downloading    12.00 MiB/    862.00 MiB     12.00 MiB [#] 1%",
            tail, lambda done, total: captured.append((done, total)))
        self.assertEqual(captured, [(12 << 20, 862 << 20)])

    def test_a_session_without_a_terminal_still_gets_the_bars_drawn(self):
        # A launcher started from a desktop entry, Steam or Game Mode passes
        # no TERM, and indicatif draws nothing when TERM says the terminal
        # cannot be drawn on -- the download then arrives completely silent
        # and the launcher can only sweep a busy bar for gigabytes.
        for value in (None, "", "dumb", "unknown"):
            env = {} if value is None else {"TERM": value}
            self.assertEqual(xodus._drawable_term(env)["TERM"],
                             "xterm-256color")

    def test_a_terminal_the_session_named_is_left_alone(self):
        self.assertEqual(
            xodus._drawable_term({"TERM": "screen-256color"})["TERM"],
            "screen-256color")

    def test_the_first_bar_of_a_download_reports_real_progress(self):
        # Exactly what xodus-cli prints once it is drawing (captured from a
        # live download), padding and all: the launcher has to read progress
        # out of its opening "Initializing" phase, not only out of the later
        # "Downloading" one, or the bar sits at nothing for the whole package.
        captured = []
        xodus._consume(
            "Initializing                      12.44 MiB/    2.32 GiB  "
            "20.83 MiB/s [>---------------------------------------]   1%",
            [], lambda done, total: captured.append((done, total)))
        self.assertEqual(captured, [(int(12.44 * (1 << 20)), int(2.32 * (1 << 30)))])

    def test_non_progress_output_is_kept_for_the_error_message(self):
        tail = []
        xodus._consume("could not reach the CDN", tail, None)
        self.assertEqual(tail, ["could not reach the CDN"])

    def test_the_kept_output_stays_bounded(self):
        tail = []
        for i in range(200):
            xodus._consume(f"line {i}", tail, None)
        self.assertEqual(len(tail), 40)
        self.assertEqual(tail[-1], "line 199")

    def test_a_message_that_lands_on_a_bar_is_still_read(self):
        # #242: xodus-cli panics from one thread while indicatif redraws its
        # bars from another, both onto stderr and neither ending the line, so
        # the sentence saying what went wrong arrives inside a frame. Dropping
        # the frame dropped the sentence with it, and the launcher had nothing
        # left to report but "printed no reason for it".
        tail = []
        xodus._consume(
            "Downloading ntfs...              183.79 MiB/    2.32 GiB   "
            "8.31 MiB/s [###>------------------------------------]   8%"
            "thread 'main' (8530) panicked at "
            "crates/xodus-cli/src/commands/streaming.rs:280:14:",
            tail, None)
        self.assertEqual(
            tail,
            ["thread 'main' (8530) panicked at "
             "crates/xodus-cli/src/commands/streaming.rs:280:14:"])

    def test_a_redraw_of_every_bar_at_once_is_still_only_bars(self):
        # One redraw carries a frame per bar, cursor moves between them and no
        # newline anywhere -- and a file name can hold digits ("hurt_land1"),
        # which is what stops the total bar's own pattern from matching them.
        tail = []
        xodus._consume(
            "...mob\\nautilus\\hurt_land1.fsb          0 B/    6.00 KiB"
            "        0 B/s [----------------------------------------]   0%"
            "   ...s\\blocks\\dark_oak_shelf.png          0 B/       603 B"
            "        0 B/s [----------------------------------------]   0%",
            tail, None)
        self.assertEqual(tail, [])

    def test_the_padding_around_a_redraw_is_not_output(self):
        # A pty starts out reporting no window size at all, and indicatif pads
        # every frame to the width it is given: one redraw of three bars
        # measured here was 16 MiB of NUL around 438 characters of bars.
        tail = []
        xodus._consume(
            "\x00" * 4096
            + "Downloading    12.00 MiB/    862.00 MiB     12.00 MiB "
              "[#] 1%" + "\x00" * 4096,
            tail, None)
        self.assertEqual(tail, [])

    def test_what_the_download_printed_is_written_out(self):
        # The last forty lines in memory are enough to classify a failure and
        # not enough to understand one; #242 was reported three times over
        # with nothing left anywhere to read.
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "store-download.log"
            with mock.patch.object(xodus, "DOWNLOAD_LOG", log):
                handle = xodus._open_download_log(Path(tmp) / "1.26.44.3")
                self.assertIsNotNone(handle)
                record = xodus._record_to(handle)
                tail = []
                xodus._consume("Downloading    1.00 MiB/    2.00 MiB [#] 50%",
                               tail, None, record)
                xodus._consume("not entitled to this content: 7792d9ce",
                               tail, None, record)
                handle.close()
            written = log.read_text(encoding="utf-8")
        self.assertIn("store download into", written)
        self.assertIn("not entitled to this content: 7792d9ce", written)
        # Bars are what the progress callback is for.
        self.assertNotIn("[#]", written)

    def test_a_download_log_that_cannot_be_opened_is_not_fatal(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "missing" / "store-download.log"
            with mock.patch.object(xodus, "DOWNLOAD_LOG", log), \
                    mock.patch.object(Path, "mkdir",
                                      side_effect=OSError("read-only")):
                self.assertIsNone(xodus._open_download_log(Path(tmp)))
        self.assertIsNone(xodus._record_to(None))


class EncryptedExeTests(unittest.TestCase):
    def test_plaintext_pe_is_not_encrypted(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "Minecraft.Windows.exe"
            exe.write_bytes(b"MZ\x90\x00")
            self.assertFalse(xodus.exe_is_encrypted(exe))

    def test_ciphertext_is_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "Minecraft.Windows.exe"
            exe.write_bytes(b"\x17\xc3\x00\x91")
            self.assertTrue(xodus.exe_is_encrypted(exe))

    def test_a_missing_file_is_not_reported_as_encrypted(self):
        # A missing exe is a broken install, handled elsewhere; claiming it is
        # encrypted would send the launcher down the memfd path for nothing.
        self.assertFalse(xodus.exe_is_encrypted(Path("/nonexistent/x.exe")))


def _pe32plus_header(stack_reserve=0x100000):
    """The smallest PE32+ header carrying a SizeOfStackReserve field."""
    head = bytearray(0x400)
    head[0:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x80)          # e_lfanew
    head[0x80:0x84] = b"PE\0\0"
    opt = 0x80 + 4 + 20
    struct.pack_into("<H", head, opt, 0x20B)          # PE32+ magic
    struct.pack_into("<Q", head, opt + 72, stack_reserve)
    return bytes(head)


def _stack_reserve(data):
    opt = struct.unpack_from("<I", data, 0x3C)[0] + 4 + 20
    return struct.unpack_from("<Q", data, opt + 72)[0]


class StagingDirTests(unittest.TestCase):
    FLATPAK = {"FLATPAK_ID": "io.github.wyze3306.BedrockOnLinux",
               "XDG_RUNTIME_DIR": "/run/user/1000"}

    def test_a_plain_install_stages_on_dev_shm(self):
        self.assertEqual(xodus.staging_dir(environ={},
                                           info_path="/nonexistent"),
                         Path("/dev/shm"))

    def test_flatpak_stages_where_the_container_can_look(self):
        # pressure-vessel builds the container as a new Flatpak app instance,
        # which gets its own /dev/shm ("not shared between app instances",
        # flatpak#4214): the staged image was invisible to Wine and the game
        # died on "ShellExecuteEx failed: File not found" (issue #193). The
        # per-application $XDG_RUNTIME_DIR is bound into every instance.
        self.assertEqual(
            xodus.staging_dir(environ=self.FLATPAK, info_path="/nonexistent"),
            Path("/run/user/1000/bedrock-on-linux"))

    def test_flatpak_is_recognised_without_the_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            info = Path(tmp) / ".flatpak-info"
            info.write_text("[Application]\n", encoding="utf-8")
            self.assertEqual(
                xodus.staging_dir(environ={"XDG_RUNTIME_DIR": "/run/user/9"},
                                  info_path=info),
                Path("/run/user/9/bedrock-on-linux"))

    def test_a_flatpak_without_a_runtime_dir_keeps_the_old_location(self):
        self.assertEqual(
            xodus.staging_dir(environ={"FLATPAK_ID": "io.github.x"},
                              info_path="/nonexistent"),
            Path("/dev/shm"))


class WrapEncryptedLaunchTests(unittest.TestCase):
    EXE = "/games/release/1.26.44.3/Minecraft.Windows.exe"
    NT = "\\??\\Z:\\games\\release\\1.26.44.3\\Minecraft.Windows.exe"

    def _wrap(self, tmp, argv, stage_dir=None, env=None, game_args=(),
              **kwargs):
        # xodus-cli decrypts the executable out of the package it keeps beside
        # it, so an encrypted build that can start always has one.
        game = Path(tmp) / "game"
        game.mkdir(parents=True, exist_ok=True)
        (game / xodus.PACKAGE_CACHE).write_bytes(b"package")
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(
                xodus, "ensure_cli", return_value=Path("/opt/xodus-cli")))
            # An encrypted build is licensed at every launch, so the wrapper
            # is only ever built for an account that is linked.
            stack.enter_context(mock.patch.object(
                xodus, "signed_in", return_value=True))
            stack.enter_context(mock.patch.object(
                xodus.webview, "apply", return_value={}))
            if stage_dir is not None:
                stack.enter_context(mock.patch.object(
                    xodus, "staging_dir", return_value=Path(stage_dir)))
            return xodus.wrap_encrypted_launch(argv, Path(tmp) / "game",
                                               Path(tmp) / "run", env=env,
                                               game_args=game_args, **kwargs)

    def test_running_an_encrypted_build_needs_the_store_account(self):
        # It used to get as far as xodus-cli, which died on a missing keyring
        # entry -- a Rust panic, in a launcher that has a button for exactly
        # this (issue #198).
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(xodus, "ensure_cli",
                                  return_value=Path("/opt/xodus-cli")), \
                mock.patch.object(xodus, "signed_in", return_value=False):
            with self.assertRaises(xodus.NotSignedIn):
                xodus.wrap_encrypted_launch(
                    [sys.executable, self.EXE], Path(tmp) / "game",
                    Path(tmp) / "run")

    def test_a_build_without_its_package_is_named_not_panicked_on(self):
        # xodus-cli opens the package unconditionally and unwraps the error,
        # so a game directory that lost it took the launcher down with a Rust
        # panic ("run.rs:133 ... Os { code: 2, kind: NotFound }").
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(xodus, "ensure_cli",
                                  return_value=Path("/opt/xodus-cli")), \
                mock.patch.object(xodus, "signed_in", return_value=True):
            game = Path(tmp) / "game"
            game.mkdir()
            with self.assertRaises(xodus.XodusError) as raised:
                xodus.wrap_encrypted_launch(
                    [sys.executable, self.EXE], game, Path(tmp) / "run")
        message = str(raised.exception)
        self.assertIn(xodus.PACKAGE_CACHE, message)
        self.assertIn(str(game), message)
        # And it has to send the player somewhere that exists. It used to say
        # "reinstall this Minecraft version from Install / Update" -- a CLI
        # verb with no tab in the launcher window, and no way to reinstall a
        # build from it even if there had been one (issue #216).
        self.assertIn("PLAY", message)
        self.assertNotIn("Install / Update", message)

    def test_the_wrapper_runs_on_the_launchers_own_python(self):
        # The AppImage puts no python3 on PATH: "#!/usr/bin/env python3"
        # needed one from the host.
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp):
            cmd = self._wrap(tmp, [sys.executable, self.EXE])
            first = Path(cmd[-1]).read_text().splitlines()[0]
        self.assertEqual(first, "#!" + sys.executable)

    def test_an_interpreter_path_a_shebang_cannot_hold_falls_back(self):
        self.assertEqual(xodus._wrapper_interpreter("/opt/My Apps/python3"),
                         "/usr/bin/env python3")
        self.assertEqual(xodus._wrapper_interpreter("/x" * 80),
                         "/usr/bin/env python3")
        self.assertEqual(xodus._wrapper_interpreter(""),
                         "/usr/bin/env python3")

    def test_xodus_reads_the_licence_from_the_launchers_home(self):
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp) as home:
            env = {"HOME": "/home/player"}

            self._wrap(tmp, [sys.executable, self.EXE], env=env)

            self.assertEqual(env["HOME"], str(home))

    def test_the_game_is_handed_back_the_players_own_home(self):
        # Wine, umu and the Steam runtime all keep state under $HOME; only
        # xodus-cli, one exec further out, wants the launcher's.
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp):
            recorder, argv = self._recorder(tmp, "os.environ['HOME']")
            cmd = self._wrap(tmp, argv, env={"HOME": "/home/player"})
            fd = self._memfd()

            self._run(cmd[3], self.NT, f"{fd}:{self.NT}", (fd,), check=True)

            self.assertEqual(recorder.read_text(), "/home/player")

    def test_images_left_by_a_dead_launch_are_swept(self):
        stale = Path(tempfile.mkstemp(prefix="bol-", dir="/dev/shm")[1])
        os.close(os.open(stale, os.O_RDONLY))
        os.utime(stale, (0, 0))
        fresh = Path(tempfile.mkstemp(prefix="bol-", dir="/dev/shm")[1])
        self.addCleanup(lambda: fresh.unlink(missing_ok=True))
        self.addCleanup(lambda: stale.unlink(missing_ok=True))

        with tempfile.TemporaryDirectory() as tmp:
            self._wrap(tmp, [sys.executable, "-c", "pass", self.EXE])

        # The loader unlinks its own copy in milliseconds, so anything still
        # named is from a launch that died -- and each one is the size of the
        # game executable, in RAM.
        self.assertFalse(stale.exists())
        # A copy a concurrent launch just staged must survive.
        self.assertTrue(fresh.exists())

    def test_both_staging_locations_are_swept(self):
        # An install that switches layout (Flatpak or not) must not leave the
        # other location's leftovers sitting in RAM forever.
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp) / "run-user"
            runtime.mkdir()
            stale = Path(tempfile.mkstemp(prefix="bol-", dir=runtime)[1])
            os.utime(stale, (0, 0))
            shm = Path(tempfile.mkstemp(prefix="bol-", dir="/dev/shm")[1])
            self.addCleanup(lambda: shm.unlink(missing_ok=True))
            os.utime(shm, (0, 0))

            self._wrap(tmp, [sys.executable, "-c", "pass", self.EXE],
                       stage_dir=runtime)

            self.assertFalse(stale.exists())
            self.assertFalse(shm.exists())

    def test_the_staging_directory_is_created_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "run-user" / "bedrock-on-linux"

            self._wrap(tmp, [sys.executable, "-c", "pass", self.EXE],
                       stage_dir=stage)

            # $XDG_RUNTIME_DIR/<app> does not exist until something makes it,
            # and the decrypted image must be no more readable there than the
            # 0600 copies it holds.
            self.assertTrue(stage.is_dir())
            self.assertEqual(stage.stat().st_mode & 0o777, 0o700)

    def test_an_existing_staging_directory_is_left_alone(self):
        # The default one is /dev/shm, which belongs to the system: the
        # launcher creates its staging directory, it never re-permissions one.
        before = Path("/dev/shm").stat().st_mode
        with tempfile.TemporaryDirectory() as tmp:
            existing = Path(tmp) / "already-there"
            existing.mkdir(mode=0o755)

            self._wrap(tmp, [sys.executable, "-c", "pass", self.EXE])
            self._wrap(tmp, [sys.executable, "-c", "pass", self.EXE],
                       stage_dir=existing)

            self.assertEqual(existing.stat().st_mode & 0o777, 0o755)
        self.assertEqual(Path("/dev/shm").stat().st_mode, before)

    def test_command_runs_xodus_over_the_game_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            cmd = self._wrap(tmp, ["/usr/bin/python3", "/opt/umu-run", self.EXE])

        self.assertEqual(cmd[:2], ["/opt/xodus-cli", "run"])
        self.assertEqual(cmd[2], str(Path(tmp) / "game"))
        self.assertEqual(cmd[3], str(Path(tmp) / "run"
                                     / "xodus-launch-wrapper.py"))
        # Naming the executable to xodus-cli would mean guessing how the
        # package spells its own segment keys, and a wrong guess is fatal
        # there; the wrapper picks it out of the map by name instead.
        self.assertNotIn("--exe", cmd)

    def _memfd(self, payload=None):
        fd = os.memfd_create("bol-test", 0)
        os.write(fd, payload if payload is not None else _pe32plus_header())
        os.set_inheritable(fd, True)
        self.addCleanup(lambda: os.close(fd))
        return fd

    def _run(self, wrapper, argv1, file_map, fds, **kwargs):
        return subprocess.run(
            [sys.executable, wrapper, argv1], pass_fds=tuple(fds),
            env={**os.environ, "WINE_DLL_FILE_MAP": file_map}, **kwargs)

    def _recorder(self, tmp, script):
        path = Path(tmp) / "out.txt"
        return path, [sys.executable, "-c",
                      "import os\n"
                      "import pathlib\n"
                      "import sys\n"
                      f"pathlib.Path({str(path)!r}).write_text({script})",
                      self.EXE]

    def test_the_game_gets_its_own_arguments_after_the_executable(self):
        # Bedrock Editor is the game asked for it on its command line (#286).
        editor = "minecraft://creator/?Editor=true"
        with tempfile.TemporaryDirectory() as tmp:
            recorder, argv = self._recorder(tmp, "repr(sys.argv[1:])")
            cmd = self._wrap(tmp, argv, game_args=[editor])
            fd = self._memfd()

            self._run(cmd[3], self.NT, f"{fd}:{self.NT}", (fd,), check=True)

            self.assertEqual(recorder.read_text(), repr([self.NT, editor]))

    def test_the_executable_is_chosen_by_name_not_by_position(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder, argv = self._recorder(tmp, "sys.argv[-1]")
            cmd = self._wrap(tmp, argv)
            exe_fd, other_fd = self._memfd(), self._memfd()
            other = "\\??\\Z:\\games\\release\\1.26.44.3\\other.dll"

            # The executable is deliberately not the first entry, and the
            # argument xodus passed names the wrong file.
            self._run(cmd[3], other,
                      f"{other_fd}:{other}|{exe_fd}:{self.NT}",
                      (exe_fd, other_fd), check=True)

            self.assertEqual(recorder.read_text(), self.NT)

    def test_two_executables_of_one_name_are_told_apart_by_path(self):
        # #420: Minecraft Dungeons holds two Dungeons.exe. The one at the
        # package root is Unreal's bootstrap, which exited with 45 looking
        # for a Dungeons-Win64-Shipping.exe the Store build does not ship;
        # the game is the one under Dungeons\Binaries\Win64.
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp) / "game"
            exe = game / "Dungeons" / "Binaries" / "Win64" / "Dungeons.exe"
            recorder, argv = self._recorder(tmp, "sys.argv[-1]")
            cmd = self._wrap(tmp, argv[:-1] + [str(exe)])
            root_fd, game_fd = self._memfd(), self._memfd()
            prefix = "\\??\\Z:" + str(game).replace("/", "\\")
            bootstrap = prefix + "\\Dungeons.exe"
            real = prefix + "\\DUNGEONS\\Binaries\\Win64\\Dungeons.exe"

            # The bootstrap comes first, and it is the one xodus passed.
            self._run(cmd[3], bootstrap,
                      f"{root_fd}:{bootstrap}|{game_fd}:{real}",
                      (root_fd, game_fd), check=True)

            self.assertEqual(recorder.read_text(), real)

    def test_the_path_is_read_through_the_content_link(self):
        # The launcher hands Proton the executable under DATA/content, a
        # link to the build, while xodus-cli names the map entries after
        # the build's real path. Compared as written, the two shared only
        # the file name, and of two Dungeons.exe the one listed first won:
        # the order of a Rust HashMap, a different one at every launch.
        with tempfile.TemporaryDirectory() as tmp:
            game = Path(tmp) / "game"
            game.mkdir()
            content = Path(tmp) / "content"
            content.symlink_to(game)
            exe = content / "Dungeons" / "Binaries" / "Win64" / "Dungeons.exe"
            recorder, argv = self._recorder(tmp, "sys.argv[-1]")
            cmd = self._wrap(tmp, argv[:-1] + [str(exe)])
            root_fd, game_fd = self._memfd(), self._memfd()
            prefix = "\\??\\Z:" + str(game).replace("/", "\\")
            bootstrap = prefix + "\\Dungeons.exe"
            real = prefix + "\\Dungeons\\Binaries\\Win64\\Dungeons.exe"

            self._run(cmd[3], bootstrap,
                      f"{root_fd}:{bootstrap}|{game_fd}:{real}",
                      (root_fd, game_fd), check=True)

            self.assertEqual(recorder.read_text(), real)

    def test_an_executable_outside_the_game_directory_goes_by_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder, argv = self._recorder(tmp, "sys.argv[-1]")
            cmd = self._wrap(tmp, argv)
            fd = self._memfd()
            elsewhere = "\\??\\Z:\\elsewhere\\Minecraft.Windows.exe"

            self._run(cmd[3], "\\??\\Z:\\other.dll",
                      f"{fd}:{elsewhere}", (fd,), check=True)

            self.assertEqual(recorder.read_text(), elsewhere)

    def test_the_map_hands_over_paths_not_descriptors(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder, argv = self._recorder(
                tmp, 'os.environ["WINE_DLL_FILE_MAP"]')
            cmd = self._wrap(tmp, argv)
            fd = self._memfd()

            self._run(cmd[3], self.NT, f"{fd}:{self.NT}", (fd,), check=True)
            converted = recorder.read_text()

        # A descriptor number means nothing inside the Steam Linux Runtime
        # container, which is why Wine died on "Bad file descriptor".
        path, _, mapped = converted.partition(":")
        self.addCleanup(lambda: Path(path).unlink(missing_ok=True))
        self.assertEqual(mapped, self.NT)
        self.assertTrue(path.startswith("/dev/shm/bol-"), path)
        self.assertTrue(Path(path).is_file())
        # RAM-backed and private: the decrypted image is readable by nobody
        # else while it briefly has a name.
        self.assertEqual(Path(path).stat().st_mode & 0o777, 0o600)

    def test_the_image_is_staged_where_the_launcher_asked(self):
        # Under Flatpak that is $XDG_RUNTIME_DIR, the only RAM the nested
        # container shares with the launcher (issue #193).
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "run-user" / "bedrock-on-linux"
            recorder, argv = self._recorder(
                tmp, 'os.environ["WINE_DLL_FILE_MAP"]')
            cmd = self._wrap(tmp, argv, stage_dir=stage)
            fd = self._memfd()

            self._run(cmd[3], self.NT, f"{fd}:{self.NT}", (fd,), check=True)
            path, _, mapped = recorder.read_text().partition(":")

            self.assertEqual(mapped, self.NT)
            self.assertEqual(Path(path).parent, stage)
            self.assertEqual(Path(path).stat().st_mode & 0o777, 0o600)

    def test_a_staging_directory_that_vanished_is_recreated(self):
        # $XDG_RUNTIME_DIR is cleaned out from under long-lived processes;
        # the wrapper runs one exec before the game and cannot bail there.
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "run-user" / "bedrock-on-linux"
            recorder, argv = self._recorder(
                tmp, 'os.environ["WINE_DLL_FILE_MAP"]')
            cmd = self._wrap(tmp, argv, stage_dir=stage)
            shutil.rmtree(stage)
            fd = self._memfd()

            self._run(cmd[3], self.NT, f"{fd}:{self.NT}", (fd,), check=True)
            staged = Path(recorder.read_text().partition(":")[0])

            self.assertEqual(staged.parent, stage)

    def test_the_staged_image_carries_the_raised_stack_reserve(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder, argv = self._recorder(
                tmp, 'os.environ["WINE_DLL_FILE_MAP"]')
            cmd = self._wrap(tmp, argv)
            fd = self._memfd()

            self._run(cmd[3], self.NT, f"{fd}:{self.NT}", (fd,), check=True)
            path = recorder.read_text().partition(":")[0]

        self.addCleanup(lambda: Path(path).unlink(missing_ok=True))
        # A Store package has no on-disk header to edit, so the staged copy is
        # the only place the settings/pause fix (#27) can land.
        self.assertEqual(_stack_reserve(Path(path).read_bytes()), 0x1000000)
        # The descriptor xodus handed over is left as it was.
        self.assertEqual(_stack_reserve(os.pread(fd, 0x400, 0)), 0x100000)

    def test_another_title_s_staged_image_is_left_as_the_store_made_it(self):
        # #383: Minecraft Dungeons checks its own file, and an edited header
        # read as a tampered executable: "File corrupted!". The reserve is
        # Minecraft's own fix (#27), so another title's image stays byte for
        # byte what xodus decrypted.
        with tempfile.TemporaryDirectory() as tmp:
            recorder, argv = self._recorder(
                tmp, 'os.environ["WINE_DLL_FILE_MAP"]')
            cmd = self._wrap(tmp, argv, raise_stack_reserve=False)
            fd = self._memfd()

            self._run(cmd[3], self.NT, f"{fd}:{self.NT}", (fd,), check=True)
            path = recorder.read_text().partition(":")[0]

        self.addCleanup(lambda: Path(path).unlink(missing_ok=True))
        self.assertEqual(Path(path).read_bytes(), _pe32plus_header())

    def test_a_broken_map_entry_still_launches_the_game(self):
        with tempfile.TemporaryDirectory() as tmp:
            recorder, argv = self._recorder(tmp, "'ran'")
            cmd = self._wrap(tmp, argv)

            # Nothing usable to stage: the game must still start, because one
            # that starts without the fix beats one that does not start.
            self._run(cmd[3], self.NT, f"notanfd:{self.NT}", (), check=True)

            self.assertEqual(recorder.read_text(), "ran")

    def test_nothing_to_launch_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            cmd = self._wrap(tmp, [sys.executable, "-c", "pass", self.EXE])
            result = subprocess.run([sys.executable, cmd[3]],
                                    capture_output=True, text=True,
                                    env={**os.environ,
                                         "WINE_DLL_FILE_MAP": ""})

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("NT executable name", result.stderr)


if __name__ == "__main__":
    unittest.main()


class StoreSignInTests(unittest.TestCase):
    """The sign-in that would not finish (issue #214).

    xodus-cli opens Microsoft's own page in a webview. When that page stops
    making progress it prints nothing and the process never exits, so the
    launcher used to wait on it for ever: nothing could close the window,
    nothing had been logged, and every later attempt at the sign-in was
    refused by a flag that was never going to be cleared.
    """

    def setUp(self):
        xodus._LOGIN["proc"] = None
        xodus._LOGIN["cancelled"] = False

    tearDown = setUp

    @contextlib.contextmanager
    def _login(self, tmp, script):
        """Run login() against a stand-in for xodus-cli."""
        tmp = Path(tmp)
        binary = tmp / "xodus-cli"
        binary.write_text(f"#!{SH}\n" + script, encoding="utf-8")
        binary.chmod(0o755)
        log = tmp / "logs" / "store-login.log"
        with _own_home(tmp), \
                mock.patch.object(xodus, "ensure_cli", return_value=binary), \
                mock.patch.object(xodus, "LOGIN_LOG", log), \
                mock.patch.object(xodus.webview, "apply", return_value={}):
            yield log

    def test_the_keyring_the_sign_in_writes_is_private(self):
        # Xodus writes it with a plain fs::write, so it is the umask the
        # sign-in runs under that keeps the tokens to their owner (#379).
        script = ('printf \'%s\' "$(umask)" > "$HOME/umask"\n'
                  'echo tokens > "$HOME/.xodus-keyring.ron"\n'
                  'echo done\n')
        with tempfile.TemporaryDirectory() as tmp, \
                self._login(tmp, script):
            home = Path(tmp) / "xodus-home"
            with contextlib.suppress(xodus.XodusError):
                xodus.login()
            keyring = home / ".xodus-keyring.ron"

            self.assertTrue(keyring.exists())
            self.assertEqual(keyring.stat().st_mode & 0o777, 0o600)
            self.assertEqual((home / "umask").read_text().strip(), "0077")

    def test_a_sign_in_window_can_be_closed_from_the_launcher(self):
        started = threading.Event()
        with tempfile.TemporaryDirectory() as tmp, \
                self._login(tmp, "echo opening; sleep 30\n"):
            def watch():
                started.wait(10)
                # The page is up and going nowhere: this is the button.
                if _wait_for_sign_in():
                    xodus.cancel_login()

            waiter = threading.Thread(target=watch, daemon=True)
            waiter.start()
            started.set()
            with self.assertRaises(xodus.LoginCancelled):
                xodus.login()
            waiter.join(10)

        self.assertFalse(xodus.login_running())

    def test_what_the_sign_in_printed_is_kept_for_the_bug_report(self):
        with tempfile.TemporaryDirectory() as tmp, \
                self._login(tmp, "echo 'fault without inline auth'; exit 1\n"
                            ) as log:
            with self.assertRaises(xodus.XodusError):
                xodus.login()

            self.assertIn("fault without inline auth", log.read_text())

    def test_the_sign_in_output_reaches_the_caller_as_it_arrives(self):
        seen = []
        with tempfile.TemporaryDirectory() as tmp, \
                self._login(tmp, "echo first; echo second; exit 1\n"):
            with self.assertRaises(xodus.XodusError):
                xodus.login(on_line=seen.append)

        self.assertEqual(seen, ["first", "second"])

    def test_a_closed_window_is_not_reported_as_a_failure_of_the_launcher(self):
        # xodus-cli exits 0 having linked nothing when the window is closed.
        with tempfile.TemporaryDirectory() as tmp, \
                self._login(tmp, "echo \"Didn't log in\"; exit 0\n"):
            with self.assertRaises(xodus.XodusError) as caught:
                xodus.login()

        self.assertIn("closed before the account was linked",
                      str(caught.exception))
        self.assertNotIsInstance(caught.exception, xodus.LoginCancelled)

    def test_a_refused_sign_in_is_not_called_a_closed_window(self):
        # #459: Microsoft took the password, then refused the exchange
        # without a next page; xodus-cli says "Didn't log in" and exits 0.
        script = ("echo 'User token exchange returned a fault without "
                  "inline auth'; echo \"Didn't log in\"; exit 0\n")
        with tempfile.TemporaryDirectory() as tmp, \
                self._login(tmp, script):
            with self.assertRaises(xodus.XodusError) as caught:
                xodus.login()

        self.assertEqual(str(caught.exception), xodus.LOGIN_REFUSED_MESSAGE)
        self.assertTrue(caught.exception.player_fixable)

    def test_a_sign_in_sent_back_by_the_account_site_is_closed(self):
        # #459: after the password, an account.live.com page cancelled
        # itself and the window went back to the first page, again and
        # again; the player saw a sign-in that never ended.
        script = (
            "echo 'Sign-in page loaded: https://login.live.com/ppsecure/"
            "InlineLogin.srf'\n"
            "echo 'Sign-in page loaded: https://login.live.com/ppsecure/"
            "post.srf'\n"
            "echo 'Sign-in page loaded: https://account.live.com/ar/cancel'\n"
            "echo 'Sign-in page loaded: https://login.live.com/ppsecure/"
            "InlineLogin.srf'\n"
            "sleep 30\n")
        with tempfile.TemporaryDirectory() as tmp, \
                self._login(tmp, script) as log, \
                mock.patch.object(xodus, "warn") as warned:
            started = time.monotonic()
            with self.assertRaises(xodus.XodusError) as caught:
                xodus.login()
            recorded = log.read_text()

        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(str(caught.exception), xodus.ACCOUNT_SITE_MESSAGE)
        self.assertTrue(caught.exception.player_fixable)
        self.assertIn("sent back to the start by account.live.com", recorded)
        self.assertTrue(warned.called)
        self.assertFalse(xodus.login_running())

    def test_an_account_site_page_that_goes_on_is_not_a_bounce(self):
        watch = xodus.SignInBounced()
        for line in (
                "Sign-in page loaded: https://login.live.com/ppsecure/"
                "InlineLogin.srf",
                "Sign-in page loaded: https://account.live.com/proofs/Add",
                "Sign-in page loaded: https://login.live.com/ppsecure/"
                "post.srf"):
            self.assertFalse(watch.feed(line))
        self.assertTrue(watch.feed(
            "Sign-in page loaded: https://login.live.com/ppsecure/"
            "InlineLogin.srf?id=80604"))

    def test_a_page_process_that_gives_up_on_egl_closes_the_window(self):
        # What WebKitGTK 2.52's web process printed before it aborted; the
        # window itself stayed open, blank, for as long as anyone let it.
        script = ("echo 'Could not create default EGL display: "
                  "EGL_BAD_PARAMETER. Aborting...'; sleep 30\n")
        with tempfile.TemporaryDirectory() as tmp, \
                self._login(tmp, script):
            started = time.monotonic()
            with self.assertRaises(xodus.XodusError) as caught:
                xodus.login()

        self.assertLess(time.monotonic() - started, 20)
        self.assertIn("stayed blank", str(caught.exception))
        self.assertIn("default EGL display did not open (EGL_BAD_PARAMETER)",
                      str(caught.exception))
        self.assertFalse(xodus.login_running())

    def test_a_second_sign_in_is_refused_while_one_is_open(self):
        # Two xodus-cli logins at once write the same keyring; the launcher
        # asks for the second one every time PLAY meets a window that is
        # still up.
        with tempfile.TemporaryDirectory() as tmp, \
                self._login(tmp, "sleep 30\n"):
            worker = threading.Thread(target=self._swallow, daemon=True)
            worker.start()
            try:
                self.assertTrue(_wait_for_sign_in(),
                                "the stand-in sign-in never started")
                with self.assertRaises(xodus.XodusError) as caught:
                    xodus.login()
                self.assertIn("already open", str(caught.exception))
            finally:
                xodus.cancel_login()
                worker.join(10)

    def _swallow(self):
        try:
            xodus.login()
        except xodus.XodusError:
            pass

    def test_a_sign_in_whose_window_never_opened_says_why(self):
        # #481: the error box was all; a report sent after it was closed had
        # no trace of the sign-in, in the activity log or in its own log.
        missing = xodus.XodusError(
            "The Xodus downloader 'xodus-cli-x.tar.gz' has not been "
            "published yet.")
        lines = []
        with tempfile.TemporaryDirectory() as tmp, \
                self._login(tmp, "echo never\n") as log, \
                mock.patch.object(xodus, "ensure_cli", side_effect=missing), \
                mock.patch("bol.log._LOG_SINK", lines.append):
            with self.assertRaises(xodus.XodusError) as caught:
                xodus.login()
            text = log.read_text()
        self.assertIs(caught.exception, missing)
        self.assertTrue(caught.exception.reported)
        self.assertIn("store sign-in: the window did not open", text)
        self.assertIn("has not been published yet", text)
        self.assertEqual(
            [line for line in lines if line.startswith("xx ")],
            ["xx The Microsoft sign-in window did not open: " + str(missing)])

    def test_a_sign_in_that_could_not_start_says_why(self):
        lines = []
        with tempfile.TemporaryDirectory() as tmp, \
                self._login(tmp, "echo never\n") as log, \
                mock.patch("bol.log._LOG_SINK", lines.append):
            (Path(tmp) / "xodus-cli").chmod(0o644)
            with self.assertRaises(xodus.XodusError) as caught:
                xodus.login()
            text = log.read_text()
        self.assertIn("Could not start the Microsoft sign-in",
                      str(caught.exception))
        self.assertIn("store sign-in: the window did not open", text)
        self.assertEqual(sum(line.startswith("xx ") for line in lines), 1)

    def test_a_sign_in_ends_what_a_refused_session_left(self):
        # #512: the account menu says "Sign in again" until this sign-in.
        script = ("printf '%s' '\"user-tokens\" \"user-DA\"' "
                  "> \"$HOME/.xodus-keyring.ron\"\n")
        with tempfile.TemporaryDirectory() as tmp, \
                self._login(tmp, script), \
                mock.patch.dict(xodus._SESSION, refused=True), \
                mock.patch.object(xodus, "_link_xbox_live_from_store"):
            self.assertTrue(xodus.login())
            self.assertFalse(xodus.session_refused())

    def test_a_sign_in_that_failed_leaves_it(self):
        with tempfile.TemporaryDirectory() as tmp, \
                self._login(tmp, "echo \"Didn't log in\"; exit 0\n"), \
                mock.patch.dict(xodus._SESSION, refused=True):
            with self.assertRaises(xodus.XodusError):
                xodus.login()
            self.assertTrue(xodus.session_refused())


class RefusedSessionSignOutTests(unittest.TestCase):
    """#512: a Store session Microsoft refused is signed out by the launcher,
    which remembers it until the next sign-in or sign-out, for the account
    menu to say so and offer that sign-in."""

    def setUp(self):
        patcher = mock.patch.dict(xodus._SESSION, refused=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_sign_out_is_remembered(self):
        with mock.patch.object(xodus, "logout") as logout:
            xodus._drop_refused_session()
        logout.assert_called_once_with()
        self.assertTrue(xodus.session_refused())

    def test_even_one_that_failed(self):
        # The menu then offers the sign-in, which signs out first.
        with mock.patch.object(xodus, "logout",
                               side_effect=OSError("no xodus-cli")), \
                mock.patch.object(xodus, "warn"):
            xodus._drop_refused_session()
        self.assertTrue(xodus.session_refused())

    def test_a_sign_out_asked_for_ends_it(self):
        xodus._SESSION["refused"] = True
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp), \
                mock.patch.object(xodus, "ensure_cli",
                                  return_value=Path(tmp) / "xodus-cli"), \
                mock.patch.object(xodus, "_env", return_value={}), \
                mock.patch.object(xodus.subprocess, "run"), \
                mock.patch.object(xodus, "reset_webview_state"):
            xodus.logout()
        self.assertFalse(xodus.session_refused())


class WebviewStateTests(unittest.TestCase):
    """The sign-in page's own cache, and where it is allowed to live."""

    def test_the_login_pages_state_stays_inside_the_launchers_home(self):
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp) as home, \
                mock.patch.object(xodus.webview, "apply", return_value={}):
            # A desktop session that sets these is what used to put the login
            # page's cookies in the user's real home (#198's directory).
            with mock.patch.dict(os.environ,
                                 {"XDG_DATA_HOME": "/somewhere/else",
                                  "XDG_CACHE_HOME": "/somewhere/else"}):
                env = xodus._env(Path("/opt/xodus-cli"))

        for name in ("XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"):
            self.assertTrue(env[name].startswith(str(home)), env[name])

    def test_an_abandoned_sign_in_is_not_resumed_by_the_next_one(self):
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp) as home:
            keyring = home / ".xodus-keyring.ron"
            keyring.parent.mkdir(parents=True, exist_ok=True)
            keyring.write_bytes(b'("user-tokens","live")')
            stale = home / ".local" / "share" / "xodus-cli" / "localstorage"
            stale.mkdir(parents=True)
            (stale / "https_login.live.com_0.localstorage").write_bytes(b"x")

            self.assertTrue(xodus.reset_webview_state())

            self.assertFalse(stale.exists())
            # The account is in the keyring, not in the page's storage:
            # clearing one must never sign anybody out.
            self.assertEqual(keyring.read_bytes(), b'("user-tokens","live")')

    def test_clearing_nothing_is_not_an_error(self):
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp):
            self.assertFalse(xodus.reset_webview_state())


class SignInInterruptTests(unittest.TestCase):
    """Ctrl-C at a terminal has to take the sign-in window with it.

    The webview runs in a session of its own -- that is what lets
    cancel_login() reach WebKitGTK's children -- and the same thing keeps it
    from receiving the interrupt alongside the launcher.
    """

    def setUp(self):
        xodus._LOGIN["proc"] = None
        xodus._LOGIN["cancelled"] = False

    tearDown = setUp

    def test_an_interrupted_sign_in_does_not_leave_its_window_behind(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            binary = tmp / "xodus-cli"
            binary.write_text(f"#!{SH}\necho opening; sleep 60\n",
                              encoding="utf-8")
            binary.chmod(0o755)
            with _own_home(tmp), \
                    mock.patch.object(xodus, "ensure_cli", return_value=binary), \
                    mock.patch.object(xodus, "LOGIN_LOG", tmp / "login.log"), \
                    mock.patch.object(xodus.webview, "apply", return_value={}):
                held = {}

                def interrupt(_line):
                    with xodus._LOGIN_LOCK:
                        held["proc"] = xodus._LOGIN["proc"]
                    raise KeyboardInterrupt

                with self.assertRaises(KeyboardInterrupt):
                    xodus.login(on_line=interrupt)

            # Still sleeping out its minute if the interrupt did not reach it.
            self.assertIsNotNone(held["proc"].poll())


class DeviceRegistrationNoticeTests(unittest.TestCase):
    """The password prompt the first sign-in can raise (issue #297).

    xodus-cli registers the PC as a Microsoft Store device before anything
    else, and reads the firmware's SMBIOS record for it through pkexec. The
    launcher cannot spare anyone that prompt, but it can say what it is.
    """

    def setUp(self):
        xodus._LOGIN["proc"] = None
        xodus._LOGIN["cancelled"] = False

    tearDown = setUp

    def _sign_in(self, tmp, keyring=None, pkexec=True):
        """Run a sign-in against a stand-in; return what the launcher said."""
        tmp = Path(tmp)
        binary = tmp / "xodus-cli"
        binary.write_text(f"#!{SH}\nexit 1\n", encoding="utf-8")
        binary.chmod(0o755)
        bindir = tmp / "bin"
        bindir.mkdir()
        if pkexec:
            (bindir / "pkexec").write_text(f"#!{SH}\nexit 126\n",
                                           encoding="utf-8")
            (bindir / "pkexec").chmod(0o755)
        with _own_home(tmp) as home, \
                mock.patch.object(xodus, "ensure_cli", return_value=binary), \
                mock.patch.object(xodus, "LOGIN_LOG", tmp / "login.log"), \
                mock.patch.object(xodus.webview, "apply", return_value={}), \
                mock.patch.dict(os.environ, {"PATH": str(bindir)}), \
                mock.patch.object(xodus, "info") as said:
            if keyring is not None:
                home.mkdir(parents=True)
                (home / ".xodus-keyring.ron").write_bytes(keyring)
            with self.assertRaises(xodus.XodusError):
                xodus.login()
        return [call.args[0] for call in said.call_args_list]

    def test_the_first_sign_in_says_why_a_password_may_be_asked(self):
        with tempfile.TemporaryDirectory() as tmp:
            said = self._sign_in(tmp)
        self.assertIn(xodus.DEVICE_REGISTRATION_NOTICE, said)
        self.assertIn("pkexec", xodus.DEVICE_REGISTRATION_NOTICE)
        self.assertIn("Cancelling", xodus.DEVICE_REGISTRATION_NOTICE)

    def test_a_registered_pc_is_not_warned_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            said = self._sign_in(
                tmp, keyring=b'(service: "Xodus Service", user: "dev_license")')
        self.assertNotIn(xodus.DEVICE_REGISTRATION_NOTICE, said)

    def test_nothing_is_announced_where_there_is_no_pkexec(self):
        # The Flatpak: xodus-cli cannot ask, so registers without asking.
        with tempfile.TemporaryDirectory() as tmp:
            said = self._sign_in(tmp, pkexec=False)
        self.assertNotIn(xodus.DEVICE_REGISTRATION_NOTICE, said)

    def test_only_a_registered_device_counts(self):
        with tempfile.TemporaryDirectory() as tmp, _own_home(tmp) as home:
            self.assertFalse(xodus.device_registered())
            home.mkdir(parents=True)
            keyring = home / ".xodus-keyring.ron"
            keyring.write_bytes(b'(service: "Xodus Service", user: "user-DA")')
            self.assertFalse(xodus.device_registered())
            keyring.write_bytes(
                b'(service: "Xodus Service", user: "dev_license")')
            self.assertTrue(xodus.device_registered())


class SharedDeviceTests(unittest.TestCase):
    """#553: xodus-cli registers the PC wherever it finds no device, so each
    profile, and the second of the two sign-ins, made it one more."""

    DEVICE = b'{"puid":"9","username":"02device"}'

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.said = []
        for patch in (mock.patch.object(profiles, "DATA", self.base),
                      mock.patch.object(xodus, "info", self.said.append)):
            patch.start()
            self.addCleanup(patch.stop)

    @contextlib.contextmanager
    def _running_in(self, root):
        with _own_home(root), \
                mock.patch.object(auth, "XBL_XODUS_HOME",
                                  Path(root) / "xbl-xodus-home"):
            yield

    def _registered(self, home):
        home.mkdir(parents=True)
        (home / ".xodus-keyring.ron").write_bytes(pretty_keyring(
            device_tokens=b"{}", dev_license=self.DEVICE,
            user_tokens=b"{}", user_DA=b'{"puid":"42","username":"a@b.c"}'))

    def _profile(self, name):
        path = self.base / "profiles" / name.lower()
        path.mkdir(parents=True)
        (path / "profile.json").write_text(
            json.dumps({"name": name, "slug": name.lower()}), encoding="utf-8")
        return path

    def _read(self, home):
        return (home / ".xodus-keyring.ron").read_bytes()

    def test_xbox_live_signs_in_on_the_downloads_device(self):
        self._registered(self.base / "xodus-home")
        target = self.base / "xbl-xodus-home"
        with self._running_in(self.base):
            self.assertTrue(xodus.share_device(target))
        # What `xodus-cli logout` leaves: the device, and nobody's account.
        self.assertEqual(self._read(target).split(),
                         pretty_keyring(dev_license=self.DEVICE).split())
        self.assertIsNone(xodus.keyring_account(
            target / ".xodus-keyring.ron"))
        self.assertEqual(len(self.said), 1)

    def test_the_download_signs_in_on_xbox_lives_device(self):
        self._registered(self.base / "xbl-xodus-home")
        with self._running_in(self.base):
            self.assertTrue(xodus.share_device(self.base / "xodus-home"))
            self.assertTrue(xodus.device_registered())
            self.assertFalse(xodus.signed_in())

    def test_a_profile_is_the_same_pc(self):
        self._registered(self.base / "xodus-home")
        alt = self._profile("Alt")
        with mock.patch.object(profiles, "DATA", alt), self._running_in(alt):
            self.assertTrue(xodus.share_device(alt / "xodus-home"))
            self.assertTrue(xodus.device_registered())
            self.assertFalse(xodus.signed_in())

    def test_the_main_installation_is_the_pc_of_its_profiles(self):
        alt = self._profile("Alt")
        self._registered(alt / "xodus-home")
        with self._running_in(self.base):
            self.assertTrue(xodus.share_device(self.base / "xodus-home"))

    def test_a_keyring_already_there_is_left_alone(self):
        self._registered(self.base / "xodus-home")
        target = self.base / "xbl-xodus-home"
        target.mkdir()
        (target / ".xodus-keyring.ron").write_bytes(b"{}")
        with self._running_in(self.base):
            self.assertFalse(xodus.share_device(target))
        self.assertEqual(self._read(target), b"{}")

    def test_a_pc_that_was_never_registered_registers(self):
        with self._running_in(self.base):
            self.assertFalse(xodus.share_device(self.base / "xodus-home"))
        self.assertFalse((self.base / "xodus-home").exists())
        self.assertEqual(self.said, [])

    def test_both_sign_ins_ask_for_it_before_their_window(self):
        with self._running_in(self.base), \
                mock.patch.object(xodus, "ensure_cli", return_value="x"), \
                mock.patch.object(xodus, "_env", return_value={}), \
                mock.patch.object(xodus, "reset_webview_state"), \
                mock.patch.object(xodus, "share_device") as shared:
            xodus._prepare_login_window()
            auth._prepare_xbl_window()
        self.assertEqual([call.args[0].name for call in shared.mock_calls],
                         ["xodus-home", "xbl-xodus-home"])

    def test_a_dead_guessed_proxy_is_gone_before_their_window(self):
        # The window gets its proxy once, with its environment (#584).
        steps = []
        with self._running_in(self.base), \
                mock.patch.object(xodus, "ensure_cli", return_value="x"), \
                mock.patch.object(xodus.proxy, "leave_dead_guess",
                                  lambda: steps.append("proxy")), \
                mock.patch.object(xodus, "_env",
                                  lambda *_a, **_kw: steps.append("env")), \
                mock.patch.object(xodus, "reset_webview_state"), \
                mock.patch.object(xodus, "share_device"):
            xodus._prepare_login_window()
            auth._prepare_xbl_window()
        self.assertEqual(steps, ["proxy", "env"] * 2)


class StallWatchTests(unittest.TestCase):
    """A download that stops moving says so, and is given up (#304).

    The bar used to sit on its last value -- 93% in that report -- while
    xodus-cli asked for the same range again and again without a word, or
    waited on a disk it could not write to.
    """

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        patch = mock.patch.object(xodus, "DOWNLOAD_LOG",
                                  self.tmp / "store-download.log")
        patch.start()
        self.addCleanup(patch.stop)

    def _binary(self, script):
        binary = self.tmp / "xodus-cli"
        binary.write_text(f"#!{SH}\n" + script, encoding="utf-8")
        binary.chmod(0o755)
        return binary

    @contextlib.contextmanager
    def _limits(self, notice=1, limit=2):
        with _own_home(self.tmp), \
                mock.patch.object(xodus.webview, "apply", return_value={}), \
                mock.patch.object(xodus, "_STALL_NOTICE", notice), \
                mock.patch.object(xodus, "_STALL_LIMIT", limit), \
                mock.patch.object(xodus, "warn") as warned:
            yield warned

    def _stream(self, binary):
        return xodus._run_streaming(
            [str(binary), "streaming", "http://assets1.example/p.msixvc",
             str(self.tmp / "dest")])

    _FRAME = ("printf 'Downloading                       1.00 MiB/    "
              "2.00 GiB  1.00 MiB/s [#>---] 0%%\\r'\n")

    def test_a_silent_download_is_stopped(self):
        binary = self._binary(self._FRAME + "exec sleep 30\n")
        with self._limits() as warned:
            started = time.monotonic()
            code, tail = self._stream(binary)
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, 15)
        self.assertNotEqual(code, 0)
        self.assertTrue(tail[-1].startswith("Nothing reached the download"),
                        tail)
        notices = [call.args[0] for call in warned.call_args_list]
        self.assertTrue(any("Nothing has reached the Minecraft download"
                            in notice for notice in notices), notices)

    def test_a_slow_download_is_left_to_finish(self):
        binary = self._binary(
            "i=0\nwhile [ $i -lt 8 ]; do\n  " + self._FRAME
            + "  sleep 0.4\n  i=$((i + 1))\ndone\nexit 0\n")
        with self._limits() as warned:
            code, tail = self._stream(binary)
        self.assertEqual(code, 0)
        self.assertEqual(tail, [])
        warned.assert_not_called()

    def test_a_mirror_that_has_sent_next_to_nothing_is_left_sooner(self):
        # Ten minutes on each of two mirrors that sent nothing (#542).
        binary = self._binary(self._FRAME + "exec sleep 30\n")
        with self._limits(notice=60, limit=60), \
                mock.patch.object(xodus, "_STALL_START_LIMIT", 1):
            started = time.monotonic()
            _code, tail = self._stream(binary)
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, 15)
        self.assertTrue(tail[-1].startswith(
            "Nothing reached the download for 1 seconds"), tail)

    def test_a_download_well_under_way_is_waited_for(self):
        # What it has would be lost: the next mirror starts from nothing.
        frame = self._FRAME.replace("  1.00 MiB/ ", "900.00 MiB/ ")
        self.assertNotEqual(frame, self._FRAME)
        binary = self._binary(frame + "sleep 2\nexit 0\n")
        with self._limits(notice=60, limit=60), \
                mock.patch.object(xodus, "_STALL_START_LIMIT", 1):
            code, tail = self._stream(binary)
        self.assertEqual((code, tail), (0, []))

    def test_the_unpacking_of_a_local_copy_keeps_the_long_limit(self):
        binary = self._binary("sleep 2\nexit 0\n")
        with self._limits(notice=60, limit=60), \
                mock.patch.object(xodus, "_STALL_START_LIMIT", 1):
            code, tail = xodus._run_streaming(
                [str(binary), "streaming", "file:///tmp/p.msixvc",
                 str(self.tmp / "dest")])
        self.assertEqual((code, tail), (0, []))

    def test_a_disk_that_cannot_be_written_is_reported_at_once(self):
        error = "No space left on device (os error 28)"
        binary = self._binary(
            f"echo 'Error write file {error} waiting 30s' >&2\n"
            f"echo 'Error write file {error} waiting 30s'\n"
            "exit 0\n")
        with self._limits(notice=60, limit=120) as warned:
            self._stream(binary)
        warned.assert_called_once()
        message = warned.call_args.args[0]
        self.assertIn(str(self.tmp / "dest"), message)
        self.assertIn("The disk is full", message)
        self.assertIn("waiting, not finished", message)

    def test_a_stalled_mirror_hands_over_to_the_next(self):
        dest = self.tmp / "dest"
        binary = self._binary(
            'case "$2" in\n'
            "  *assets1*) " + self._FRAME.strip() + "; exec sleep 30 ;;\n"
            '  *) mkdir -p "$3/game" && : > "$3/game/Minecraft.Windows.exe"'
            ' && : > "$3/game/appxmanifest.xml"'
            ' && : > "$3/.xodus-streaming.msixvc" ;;\n'
            "esac\n")
        with self._limits() as warned, \
                mock.patch.object(xodus, "ensure_cli", return_value=binary), \
                mock.patch.object(xodus, "signed_in", return_value=True), \
                mock.patch.object(xodus, "_package_size", return_value=0):
            installed = xodus.install(
                ["http://assets1.xboxlive.com/p.msixvc",
                 "http://assets2.xboxlive.com/p.msixvc"], dest)
        self.assertEqual(installed, dest)
        said = " ".join(call.args[0] for call in warned.call_args_list)
        self.assertIn("Retrying from another Microsoft mirror", said)
        self.assertIn("Nothing reached the download", said)


class CancelDownloadTests(unittest.TestCase):
    """KILL stops a download, not only Wine (#202).

    A build picked by mistake went on downloading while the player pressed
    KILL: the button stopped the prefix's processes, and a download is none of
    them.
    """

    setUp = StallWatchTests.setUp
    _binary = StallWatchTests._binary
    _limits = StallWatchTests._limits
    _FRAME = StallWatchTests._FRAME

    def _install_in_thread(self, binary, dest, progress=None):
        outcome = {}

        def run():
            try:
                outcome["result"] = xodus.install(
                    ["http://assets1.xboxlive.com/p.msixvc",
                     "http://assets2.xboxlive.com/p.msixvc"], dest, progress)
            except BaseException as exc:  # Cancelled is not an Exception
                outcome["error"] = exc

        thread = threading.Thread(target=run)
        thread.start()
        return thread, outcome

    def _patched(self, binary):
        stack = contextlib.ExitStack()
        stack.enter_context(self._limits(notice=60, limit=120))
        stack.enter_context(
            mock.patch.object(xodus, "ensure_cli", return_value=binary))
        stack.enter_context(
            mock.patch.object(xodus, "signed_in", return_value=True))
        stack.enter_context(
            mock.patch.object(xodus, "_package_size", return_value=0))
        return stack

    def test_nothing_to_stop_when_no_download_runs(self):
        self.assertFalse(xodus.cancel_download())
        # And a stop asked for with nothing running is not left armed for
        # the next download.
        self.assertFalse(xodus._download_cancelled())

    def test_a_stopped_download_ends_at_once_and_tries_no_other_mirror(self):
        dest = self.tmp / "1.26.63.1"
        binary = self._binary(self._FRAME + "exec sleep 30\n")
        with self._patched(binary):
            started = time.monotonic()
            thread, outcome = self._install_in_thread(binary, dest)
            deadline = time.monotonic() + 10
            while xodus._DOWNLOAD["proc"] is None \
                    and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(xodus.cancel_download())
            thread.join(15)
        self.assertFalse(thread.is_alive())
        self.assertLess(time.monotonic() - started, 10)
        self.assertIsInstance(outcome.get("error"), xodus.Cancelled)
        self.assertEqual(str(outcome["error"]),
                         xodus.DOWNLOAD_CANCELLED_MESSAGE)
        # A build that was not here before is not left half-there, where the
        # version list could take it for an installed one.
        self.assertFalse(dest.exists())
        log = (self.tmp / "store-download.log").read_text()
        self.assertIn("attempt 1", log)
        self.assertNotIn("attempt 2", log)
        self.assertFalse(xodus.cancel_download())

    def test_a_stop_from_the_progress_callback_kills_the_downloader(self):
        dest = self.tmp / "1.26.63.1"
        binary = self._binary(
            "while :; do\n  " + self._FRAME + "  sleep 0.1\ndone\n")

        def progress(got, total):
            raise xodus.Cancelled(xodus.DOWNLOAD_CANCELLED_MESSAGE)

        with self._patched(binary):
            started = time.monotonic()
            thread, outcome = self._install_in_thread(binary, dest, progress)
            thread.join(15)
        self.assertFalse(thread.is_alive())
        self.assertLess(time.monotonic() - started, 10)
        self.assertIsInstance(outcome.get("error"), xodus.Cancelled)
        self.assertFalse(dest.exists())

    def test_stopping_an_update_keeps_the_build_already_there(self):
        dest = self.tmp / "1.26.65.1"
        _install_build(dest)
        binary = self._binary(self._FRAME + "exec sleep 30\n")
        with self._patched(binary):
            thread, outcome = self._install_in_thread(binary, dest)
            deadline = time.monotonic() + 10
            while xodus._DOWNLOAD["proc"] is None \
                    and time.monotonic() < deadline:
                time.sleep(0.05)
            xodus.cancel_download()
            thread.join(15)
        self.assertIsInstance(outcome.get("error"), xodus.Cancelled)
        self.assertIsNotNone(xodus.game_root(dest))
