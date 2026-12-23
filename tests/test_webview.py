"""Regression tests for the bundled WebKitGTK runtime (issue #184).

xodus-cli cannot start at all on a host without WebKitGTK -- not the sign-in,
not the download, and not an installed game, whose executable stays encrypted.
These cover the bundle that stands in for the missing library on the immutable
images that cannot install one.
"""
# SPDX-License-Identifier: MIT

import ast
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import tarfile
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

from bol import launch, webview, xodus

_EXEC_DIR = webview.XODUS_WEBVIEW_EXEC_DIR

# The stand-ins for xodus-cli are shell scripts. A build sandbox such as
# Guix's has no /bin/sh, and a stand-in that cannot start reads as a host
# without WebKitGTK to the code under test, which then looks for the bundle
# on the network (#303). PATH has the shell wherever these tests can run.
SH = shutil.which("sh") or "/bin/sh"

# The TLS probe loads the machine's own WebKitGTK; every test below that does
# not ask about TLS gets a host whose WebKitGTK has it, whatever runs them.
_REAL_TLS_PROBE = webview.host_tls_available
_TLS_PATCH = mock.patch.object(webview, "host_tls_available",
                               lambda env=None: True)
# Likewise the EGL question, which is asked of an old host WebKitGTK.
_REAL_EGL_CHECK = webview.host_egl_failure
_EGL_PATCH = mock.patch.object(webview, "host_egl_failure",
                               lambda env=None: None)
# And the proxy resolver its GIO would pick, which the same probe asks about.
_REAL_PROXY_CHECK = webview.host_proxy_aborts
_PROXY_PATCH = mock.patch.object(webview, "host_proxy_aborts",
                                 lambda env=None: False)


def setUpModule():
    _TLS_PATCH.start()
    _EGL_PATCH.start()
    _PROXY_PATCH.start()


def tearDownModule():
    _TLS_PATCH.stop()
    _EGL_PATCH.stop()
    _PROXY_PATCH.stop()


def _encrypted_build(game_dir):
    """A game directory xodus-cli run has something to decrypt from."""
    game_dir.mkdir(parents=True, exist_ok=True)
    (game_dir / xodus.PACKAGE_CACHE).write_bytes(b"package")
    return game_dir


def _restore_map(wrapper):
    """The environment the generated wrapper puts back before the game runs."""
    line = next(text for text in wrapper.splitlines()
                if text.startswith("WEBVIEW_ENV = "))
    return json.loads(ast.literal_eval(
        line.split("json.loads(", 1)[1].rsplit(")", 1)[0]))


def _library(extra=b"", exec_dir=_EXEC_DIR):
    """Bytes shaped like the bundled library: one helper-directory literal."""
    return (b"\x7fELF" + b"filler\x00" * 4 + exec_dir.encode() + b"\x00"
            + b"more filler\x00" + extra)


def _bundle_archive(path, rev="testrev", exec_dir=_EXEC_DIR):
    """A tarball shaped like the published xodus-webview asset."""
    path.parent.mkdir(parents=True, exist_ok=True)
    members = {
        "lib/libwebkit2gtk-4.1.so.0": _library(exec_dir=exec_dir),
        "libexec/webkit2gtk-4.1/WebKitWebProcess": b"\x7fELFhelper",
        "libexec/webkit2gtk-4.1/WebKitNetworkProcess": b"\x7fELFhelper",
        "libexec/webkit2gtk-4.1/injected-bundle/"
        "libwebkit2gtkinjectedbundle.so": b"\x7fELFbundle",
        "pixbuf-loaders/loaders.cache":
            f'"{webview._PLACEHOLDER}/pixbuf-loaders/libpixbufloader-png.so"\n'
            .encode(),
        "PACKAGES": b"libwebkit2gtk-4.1-0 2.52.5-1\n",
    }
    with tarfile.open(path, "w:xz") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755 if "libexec" in name else 0o644
            archive.addfile(info, io.BytesIO(data))
    return hashlib.sha256(path.read_bytes()).hexdigest()


class HostLibraryTests(unittest.TestCase):
    def test_the_package_name_follows_the_package_manager(self):
        for manager, package in (("apt-get", "libwebkit2gtk-4.1-0"),
                                 ("dnf", "webkit2gtk4.1"),
                                 ("pacman", "webkit2gtk-4.1"),
                                 ("zypper", "libwebkit2gtk-4_1-0")):
            with mock.patch.object(webview.shutil, "which",
                                   lambda name, want=manager:
                                   "/usr/bin/x" if name == want else None):
                self.assertEqual(webview.host_package_name(), package)

    def test_an_unknown_host_still_names_a_package(self):
        with mock.patch.object(webview.shutil, "which", lambda name: None):
            self.assertEqual(webview.host_package_name(),
                             "libwebkit2gtk-4.1-0")

    def test_loadability_is_measured_not_guessed(self):
        """The library can be listed by ldconfig and still not load."""
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "xodus-cli"
            binary.write_text(f"#!{SH}\nexit 0\n")
            binary.chmod(0o755)
            self.assertIsNone(webview.load_failure(binary))

            broken = Path(tmp) / "broken"
            broken.write_text(f"#!{SH}\nexit 127\n")
            broken.chmod(0o755)
            self.assertIsNotNone(webview.load_failure(broken))
            self.assertIsNotNone(
                webview.load_failure(Path(tmp) / "absent"))


class InstallTests(unittest.TestCase):
    def _install(self, base, digest, rev="testrev"):
        target = base / "xodus-webview"
        return mock.patch.multiple(
            webview,
            XODUS_WEBVIEW_REV=rev,
            XODUS_WEBVIEW_SHA256=digest,
            XODUS_WEBVIEW_DIR=target,
            ASSET=f"xodus-webview-{rev}.tar.xz",
        ), target

    def test_a_matching_digest_installs_the_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            asset = base / "sibling" / "xodus-webview-testrev.tar.xz"
            digest = _bundle_archive(asset)
            patched, target = self._install(base, digest)

            with patched, mock.patch.object(webview.sys, "argv",
                                            [str(asset.parent / "launcher")]):
                root = webview.ensure_runtime()
                self.assertTrue(webview.installed())

            self.assertEqual(root, target)
            self.assertTrue((target / webview._WEBKIT_LIB).is_file())
            self.assertEqual((target / ".rev").read_text().strip(), "testrev")

    def test_the_loader_cache_is_pointed_at_the_install(self):
        """It stores absolute paths, which only exist after unpacking."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            asset = base / "sibling" / "xodus-webview-testrev.tar.xz"
            digest = _bundle_archive(asset)
            patched, target = self._install(base, digest)

            with patched, mock.patch.object(webview.sys, "argv",
                                            [str(asset.parent / "launcher")]):
                webview.ensure_runtime()

            cache = (target / "pixbuf-loaders" / "loaders.cache").read_text()
            self.assertNotIn(webview._PLACEHOLDER, cache)
            self.assertIn(str(target / "pixbuf-loaders"), cache)

    def test_a_wrong_digest_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            asset = base / "sibling" / "xodus-webview-testrev.tar.xz"
            _bundle_archive(asset)
            patched, target = self._install(base, "00" * 32)

            with patched, mock.patch.object(webview.sys, "argv",
                                            [str(asset.parent / "launcher")]), \
                    self.assertRaises(webview.BolError) as raised:
                webview.ensure_runtime()

            self.assertIn("SHA-256 mismatch", str(raised.exception))
            self.assertFalse(target.exists())

    def test_an_unpublished_runtime_installs_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            asset = base / "sibling" / "xodus-webview-testrev.tar.xz"
            _bundle_archive(asset)
            patched, target = self._install(base, "")

            with patched, mock.patch.object(webview.sys, "argv",
                                            [str(asset.parent / "launcher")]), \
                    self.assertRaises(webview.BolError) as raised:
                webview.ensure_runtime()

            self.assertIn("not been published", str(raised.exception))
            self.assertFalse(target.exists())

    def test_two_first_installs_download_once_and_both_succeed(self):
        # Two sign-ins, or a sign-in and PLAY, on a first start: two
        # downloads into one .part file and one folder renamed twice (#481).
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            published = base / "published" / "xodus-webview-testrev.tar.xz"
            digest = _bundle_archive(published)
            patched, target = self._install(base, digest)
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
                    results.append(webview.ensure_runtime())
                except BaseException as exc:  # noqa: BLE001 - examined below
                    errors.append(exc)

            with patched, \
                    mock.patch.object(webview, "CACHE", base / "cache"), \
                    mock.patch.object(webview, "download", slow_download), \
                    mock.patch.object(webview.sys, "argv",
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
            self.assertEqual(results, [target] * 2)

    def test_a_download_that_fails_says_what_it_was_and_why(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            patched, _target = self._install(base, "ab" * 32)
            with patched, \
                    mock.patch.object(webview, "CACHE", base / "cache"), \
                    mock.patch.object(webview.sys, "argv",
                                      [str(base / "none" / "launcher")]), \
                    mock.patch.dict(os.environ, {"APPIMAGE": "",
                                                 "https_proxy": "",
                                                 "HTTPS_PROXY": ""}), \
                    mock.patch.object(webview, "download", side_effect=(
                        webview.BolError("Download failed after 5 attempts: "
                                         "https://x/y\n<urlopen error timed "
                                         "out>"))), \
                    self.assertRaises(webview.BolError) as raised:
                webview.ensure_runtime()
        self.assertEqual(
            str(raised.exception),
            "The WebKitGTK runtime the Microsoft sign-in window needs could "
            "not be downloaded: the connection to github.com timed out. It is "
            "downloaded once, from github.com (about 80 MB).")

    def test_an_archive_without_webkitgtk_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            asset = base / "sibling" / "xodus-webview-testrev.tar.xz"
            asset.parent.mkdir(parents=True)
            with tarfile.open(asset, "w:xz") as archive:
                info = tarfile.TarInfo("PACKAGES")
                info.size = 3
                archive.addfile(info, io.BytesIO(b"nil"))
            digest = hashlib.sha256(asset.read_bytes()).hexdigest()
            patched, target = self._install(base, digest)

            with patched, mock.patch.object(webview.sys, "argv",
                                            [str(asset.parent / "launcher")]):
                with self.assertRaises(webview.BolError):
                    webview.ensure_runtime()
                # Asked of the test's runtime directory, not the machine's.
                self.assertFalse(webview.installed())


class HelperRelocationTests(unittest.TestCase):
    """WebKitGTK spawns its helpers from a path compiled into the library."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "bundle"
        (self.root / "lib").mkdir(parents=True)
        self.library = self.root / webview._WEBKIT_LIB
        self.library.write_bytes(_library())
        self.addCleanup(self.tmp.cleanup)

    def test_the_literal_is_replaced_in_place(self):
        target = Path("/run/user/1000/bol-webkit")
        webview._point_helpers_at(self.root, target)

        data = self.library.read_bytes()
        self.assertEqual(len(data), len(_library()))
        self.assertIn(b"/run/user/1000/bol-webkit\x00", data)
        self.assertNotIn(_EXEC_DIR.encode() + b"\x00", data)

    def test_repeating_it_is_harmless(self):
        target = Path("/run/user/1000/bol-webkit")
        webview._point_helpers_at(self.root, target)
        first = self.library.read_bytes()
        webview._point_helpers_at(self.root, target)
        self.assertEqual(self.library.read_bytes(), first)

    def test_a_later_session_can_move_it_again(self):
        """XDG_RUNTIME_DIR set in one session and not in the next (#273)."""
        webview._point_helpers_at(self.root, Path("/run/user/1000/bol-webkit"))
        webview._point_helpers_at(self.root, Path("/tmp/bol-webkit-1000"))

        data = self.library.read_bytes()
        self.assertEqual(len(data), len(_library()))
        self.assertIn(b"\x00/tmp/bol-webkit-1000\x00", data)
        self.assertNotIn(b"/run/user/1000/bol-webkit", data)

        webview._point_helpers_at(self.root, Path("/run/user/1000/bol-webkit"))
        self.assertIn(b"\x00/run/user/1000/bol-webkit\x00", self.library.read_bytes())
        self.assertNotIn(b"/tmp/bol-webkit-1000", self.library.read_bytes())

    def test_a_path_that_does_not_fit_is_refused(self):
        with self.assertRaises(webview.BolError) as raised:
            webview._point_helpers_at(self.root, Path("/run/user/" + "x" * 80))
        self.assertIn("too long", str(raised.exception))
        self.assertIn(_EXEC_DIR.encode(), self.library.read_bytes())

    def test_a_library_without_the_literal_is_reported(self):
        self.library.write_bytes(b"\x7fELF nothing to relocate here")
        with self.assertRaises(webview.BolError) as raised:
            webview._point_helpers_at(self.root, Path("/run/user/1000/bol-wk"))
        self.assertIn("helper path", str(raised.exception))

    def test_helpers_are_linked_rather_than_copied(self):
        """A copy would lose the RUNPATH that finds the bundled libraries."""
        source = self.root / "libexec" / "webkit2gtk-4.1"
        source.mkdir(parents=True)
        (source / "WebKitWebProcess").write_bytes(b"\x7fELF")
        target = Path(self.tmp.name) / "runtime"
        target.mkdir()

        webview._link_helpers(self.root, target)
        link = target / "WebKitWebProcess"
        self.assertTrue(link.is_symlink())
        self.assertEqual(os.readlink(link), str(source / "WebKitWebProcess"))

        webview._link_helpers(self.root, target)      # idempotent
        self.assertEqual(os.readlink(link), str(source / "WebKitWebProcess"))

    def test_the_helper_directory_prefers_the_runtime_dir(self):
        with mock.patch.dict(os.environ,
                             {"XDG_RUNTIME_DIR": self.tmp.name}):
            self.assertEqual(webview.helper_dir(),
                             Path(self.tmp.name) / "bol-webkit")
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}):
            self.assertEqual(webview.helper_dir(),
                             Path(f"/tmp/bol-webkit-{os.getuid()}"))

    def test_a_shared_helper_directory_is_refused(self):
        """/tmp is everyone's, so a directory there has to be ours alone."""
        shared = Path(self.tmp.name) / "shared"
        shared.mkdir(mode=0o777)
        os.chmod(shared, 0o777)
        with self.assertRaises(webview.BolError) as raised:
            webview._own_private_dir(shared)
        self.assertIn("not private", str(raised.exception))

        private = Path(self.tmp.name) / "private"
        self.assertEqual(webview._own_private_dir(private), private)
        self.assertEqual(stat.S_IMODE(private.stat().st_mode), 0o700)


class EnvironmentTests(unittest.TestCase):
    def test_the_runtime_is_added_and_can_be_taken_back_out(self):
        env = {"LD_LIBRARY_PATH": "/opt/lib", "GTK_IM_MODULE": "ibus",
               "PATH": "/usr/bin"}
        root = Path("/data/xodus-webview")

        updated, previous = webview.runtime_env(dict(env), root)
        self.assertEqual(updated["LD_LIBRARY_PATH"],
                         f"{root / 'lib'}{os.pathsep}/opt/lib")
        self.assertEqual(updated["GSETTINGS_SCHEMA_DIR"], str(root / "schemas"))
        self.assertEqual(updated["GTK_IM_MODULE"], "gtk-im-context-simple")
        self.assertEqual(updated["PATH"], "/usr/bin")

        webview.restore_env(updated, previous)
        self.assertEqual(updated, env)

    def test_the_dmabuf_renderer_is_turned_off(self):
        """Issue #186: with it on, the sign-in window dies on Wayland."""
        env = {"PATH": "/usr/bin"}
        previous = webview.portable_renderer(env)
        self.assertEqual(env[webview._RENDERER], "1")

        webview.restore_env(env, previous)
        self.assertEqual(env, {"PATH": "/usr/bin"})

    def test_an_explicit_renderer_setting_wins(self):
        """Someone whose desktop is fine can ask for the accelerated path."""
        env = {webview._RENDERER: "0", webview._PAINT: "0"}
        self.assertEqual(webview.portable_renderer(env),
                         {webview._RENDERER: "0", webview._PAINT: "0"})
        self.assertEqual(env, {webview._RENDERER: "0", webview._PAINT: "0"})

    def test_the_processor_paints_the_page(self):
        """Issue #550: RDNA4 cards show none of what Skia paints on them."""
        env = {webview._RENDERER: "0"}
        previous = webview.portable_renderer(env)
        self.assertEqual(env[webview._PAINT], "1")

        webview.restore_env(env, previous)
        self.assertEqual(env, {webview._RENDERER: "0"})

    def test_the_accessibility_bridge_is_turned_off(self):
        """Issue #236: WebKit's AT-SPI text interface aborts the web process.

        Nothing about the window changes -- it just stops being something an
        accessibility client can walk into that code through.
        """
        env = {"PATH": "/usr/bin"}
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(webview._A11Y_OPT_IN, None)
            previous = webview.quiet_accessibility(env)
        self.assertEqual(env[webview._A11Y], "")

        webview.restore_env(env, previous)
        self.assertEqual(env, {"PATH": "/usr/bin"})

    def test_an_accessibility_bus_the_session_set_wins(self):
        """Set is what counts, not set to something: empty already means off."""
        for address in ("unix:path=/run/user/1000/at-spi/bus_0", ""):
            env = {webview._A11Y: address}
            self.assertEqual(webview.quiet_accessibility(env),
                             {webview._A11Y: address})
            self.assertEqual(env, {webview._A11Y: address})

    def test_the_accessibility_bridge_can_be_asked_back(self):
        """BOL_WEBVIEW_A11Y=1, for whoever needs that page read out to them."""
        env = {"PATH": "/usr/bin"}
        with mock.patch.dict(os.environ, {webview._A11Y_OPT_IN: "1"}):
            self.assertEqual(webview.quiet_accessibility(env),
                             {webview._A11Y: None})
        self.assertEqual(env, {"PATH": "/usr/bin"})

    def test_every_xodus_command_gets_the_renderer_setting(self):
        """Not the sign-in alone: the download draws the same window."""
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "xodus-cli"
            binary.write_text(f"#!{SH}\nexit 0\n")
            binary.chmod(0o755)

            with mock.patch.dict(os.environ, {}, clear=False), \
                    mock.patch.object(xodus, "home",
                                      return_value=Path(tmp) / "xodus-home"):
                os.environ.pop(webview._RENDERER, None)
                os.environ.pop(webview._A11Y, None)
                os.environ.pop(webview._A11Y_OPT_IN, None)
                environment = xodus._env(binary)
                self.assertEqual(environment[webview._RENDERER], "1")
                self.assertEqual(environment[webview._A11Y], "")
            # The launcher's own environment is never touched by that.
            self.assertNotIn(webview._RENDERER, os.environ)
            self.assertNotIn(webview._A11Y, os.environ)

    def test_a_host_that_can_run_the_binary_keeps_its_own_library(self):
        """Nothing of the bundle is added -- but the renderer setting is."""
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "xodus-cli"
            binary.write_text(f"#!{SH}\nexit 0\n")
            binary.chmod(0o755)
            env = {"PATH": "/usr/bin"}

            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop(webview._A11Y_OPT_IN, None)
                previous = webview.apply(binary, env)
            self.assertEqual(previous, {webview._RENDERER: None,
                                        webview._PAINT: None,
                                        webview._A11Y: None})
            self.assertEqual(env, {"PATH": "/usr/bin", webview._RENDERER: "1",
                                   webview._PAINT: "1", webview._A11Y: ""})
            webview.restore_env(env, previous)
            self.assertEqual(env, {"PATH": "/usr/bin"})

    def test_a_host_without_webkitgtk_gets_the_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            binary = base / "xodus-cli"
            # Stands in for the loader failure: it only starts when the
            # bundle's library directory is on LD_LIBRARY_PATH.
            binary.write_text(
                f"#!{SH}\ncase \"$LD_LIBRARY_PATH\" in *xodus-webview*) "
                "exit 0;; *) exit 127;; esac\n")
            binary.chmod(0o755)
            asset = base / "sibling" / "xodus-webview-testrev.tar.xz"
            # The helper directory has to fit in the literal it replaces, and
            # a build sandbox's TMPDIR alone can be longer than the real one
            # (#303). That limit has tests of its own above; this bundle
            # carries a literal with room for wherever TMPDIR is.
            exec_dir = "/" + "x" * len(str(base / "run" / "bol-webkit"))
            digest = _bundle_archive(asset, exec_dir=exec_dir)
            env = {"PATH": "/usr/bin"}

            with mock.patch.multiple(webview,
                                     XODUS_WEBVIEW_REV="testrev",
                                     XODUS_WEBVIEW_SHA256=digest,
                                     XODUS_WEBVIEW_DIR=base / "xodus-webview",
                                     XODUS_WEBVIEW_EXEC_DIR=exec_dir,
                                     ASSET="xodus-webview-testrev.tar.xz"), \
                    mock.patch.object(webview.sys, "argv",
                                      [str(asset.parent / "launcher")]), \
                    mock.patch.dict(os.environ,
                                    {"XDG_RUNTIME_DIR": str(base / "run")}):
                (base / "run").mkdir()
                previous = webview.apply(binary, env)

            self.assertIsNotNone(previous)
            self.assertIn("xodus-webview", env["LD_LIBRARY_PATH"])
            self.assertEqual(previous["LD_LIBRARY_PATH"], None)
            self.assertTrue((base / "run" / "bol-webkit" /
                             "WebKitWebProcess").is_symlink())

    def test_an_unavailable_runtime_names_the_host_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "xodus-cli"
            binary.write_text(f"#!{SH}\nexit 127\n")
            binary.chmod(0o755)
            env = {"PATH": "/usr/bin"}

            with mock.patch.multiple(webview,
                                     XODUS_WEBVIEW_SHA256="",
                                     XODUS_WEBVIEW_DIR=Path(tmp) / "absent"), \
                    self.assertRaises(webview.BolError) as raised:
                webview.apply(binary, env)

            message = str(raised.exception)
            self.assertIn(webview.host_package_name(), message)
            self.assertIn("Flatpak", message)
            self.assertEqual(env, {"PATH": "/usr/bin"})

    def test_a_bundle_that_does_not_load_says_what_the_loader_said(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            binary = base / "xodus-cli"
            binary.write_text(
                f"#!{SH}\necho 'xodus-cli: error while loading shared "
                "libraries: libicuuc.so.76: cannot open shared object file' "
                ">&2\nexit 127\n")
            binary.chmod(0o755)
            env = {"PATH": "/usr/bin"}

            with mock.patch.object(webview, "prepare",
                                   return_value=base / "bundle"), \
                    self.assertRaises(webview.BolError) as raised:
                webview.apply(binary, env)

            self.assertIn("libicuuc.so.76", str(raised.exception))
            self.assertEqual(env, {"PATH": "/usr/bin"})


class FontCacheTests(unittest.TestCase):
    """Issue #550: a Flatpak hands WebKitGTK the font caches of the host's
    programs, and one written by a newer fontconfig hangs it on a white
    window."""

    MAIN = ('<?xml version="1.0"?>\n'
            '<!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">\n'
            "<fontconfig>\n\t<dir>/usr/share/fonts</dir>\n"
            '\t<include ignore_missing="yes">conf.d</include>\n'
            '\t<cachedir prefix="xdg">fontconfig</cachedir>\n'
            "</fontconfig>\n")
    # The runtime's own file (freedesktop-sdk 26.08), shortened.
    FLATPAK = ('<?xml version="1.0"?>\n'
               '<!DOCTYPE fontconfig SYSTEM "fonts.dtd">\n'
               "<fontconfig>\n"
               "        <cachedir>/usr/lib/fontconfig/cache</cachedir>\n"
               "        <dir>/run/host/fonts</dir>\n"
               "        <dir>/run/host/user-fonts</dir>\n"
               '        <cachedir prefix="xdg">fontconfig</cachedir>\n'
               "        <cachedir>/run/host/fonts-cache</cachedir>\n"
               "        <cachedir>/run/host/user-fonts-cache</cachedir>\n"
               "        <include>/run/host/font-dirs.xml</include>\n"
               "</fontconfig>\n")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.conf = self.root / "etc" / "fonts.conf"
        self.folder = self.root / "etc" / "conf.d"
        self.target = self.root / "cache" / "sign-in-fonts.conf"
        self.folder.mkdir(parents=True)
        self.conf.write_text(self.MAIN, encoding="utf-8")
        rule = "<fontconfig></fontconfig>"
        for name in ("60-latin.conf", "10-hinting.conf", "README"):
            (self.folder / name).write_text(rule, encoding="utf-8")

    def flatpak(self):
        (self.folder / "50-flatpak.conf").write_text(self.FLATPAK,
                                                     encoding="utf-8")

    def apply(self, env):
        return webview.own_font_cache(env, self.conf, self.target)

    def test_a_flatpak_keeps_the_fonts_and_drops_the_hosts_caches(self):
        self.flatpak()
        env = {"PATH": "/usr/bin"}
        previous = self.apply(env)
        self.assertEqual(env[webview._FONTS], str(self.target))

        def read(path, tag):
            return [node.text for node in ElementTree.parse(path).iter(tag)]

        copy = self.target.with_name("sign-in-fonts-flatpak.conf")
        self.assertEqual(read(self.target, "cachedir"), ["fontconfig"])
        self.assertEqual(read(copy, "cachedir"),
                         ["/usr/lib/fontconfig/cache", "fontconfig"])
        self.assertEqual(read(self.target, "dir"), ["/usr/share/fonts"])
        self.assertEqual(read(copy, "dir"),
                         ["/run/host/fonts", "/run/host/user-fonts"])
        self.assertEqual(read(copy, "include"), ["/run/host/font-dirs.xml"])
        # What conf.d held, in fontconfig's order and nothing else.
        self.assertEqual(read(self.target, "include"),
                         [str(self.folder / "10-hinting.conf"), str(copy),
                          str(self.folder / "60-latin.conf")])

        webview.restore_env(env, previous)
        self.assertEqual(env, {"PATH": "/usr/bin"})

    def test_nothing_changes_outside_a_flatpak(self):
        env = {}
        self.assertEqual(self.apply(env), {})
        self.assertEqual(env, {})
        self.assertFalse(self.target.exists())

    def test_nothing_changes_without_a_font_configuration(self):
        env = {}
        self.assertEqual(webview.own_font_cache(
            env, self.root / "missing" / "fonts.conf", self.target), {})
        self.assertEqual(env, {})

    def test_a_configuration_the_session_named_wins(self):
        self.flatpak()
        env = {webview._FONTS: "/my/fonts.conf"}
        self.assertEqual(self.apply(env), {})
        self.assertEqual(env, {webview._FONTS: "/my/fonts.conf"})

    def test_a_disk_that_refuses_the_file_does_not_stop_the_sign_in(self):
        self.flatpak()
        self.target.parent.write_text("a file, not a folder")
        env = {}
        with mock.patch.object(webview, "warn") as said:
            self.assertEqual(self.apply(env), {})
        self.assertEqual(env, {})
        said.assert_called_once()

    @unittest.skipUnless(shutil.which("fc-match"), "needs fontconfig's tools")
    def test_fontconfig_reads_what_is_written(self):
        self.flatpak()
        env = dict(os.environ, XDG_CACHE_HOME=str(self.root / "own"))
        env.pop(webview._FONTS, None)
        self.apply(env)
        said = subprocess.run(["fc-match", "sans-serif"], env=env,
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(said.returncode, 0, said.stderr)
        # The one file only a real Flatpak has may be missed, but it must not
        # take the configuration that leads to it down with it.
        self.assertEqual([line for line in said.stderr.splitlines()
                          if "/run/host/" not in line], [])


class CertificateTests(unittest.TestCase):
    """#394: a CA setting that names nothing stops xodus-cli at start."""

    _PANIC = (
        "\nthread 'main' (6431) panicked at crates/xodus-cli/src/main.rs:154:"
        "10:\ncalled `Result::unwrap()` on an `Err` value: reqwest::Error { "
        "kind: Builder, source: General(\"No CA certificates were loaded "
        "from the system\") }\nnote: run with `RUST_BACKTRACE=1`\n")

    def test_a_ca_setting_with_no_certificate_is_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = Path(tmp) / "bundle.pem"
            good.write_text("-----BEGIN CERTIFICATE-----\nMII\n")
            env = {"SSL_CERT_FILE": "/etc/pki/tls/certs/ca-bundle.crt",
                   "SSL_CERT_DIR": str(Path(tmp) / "absent")}
            previous = webview.usable_ca_env(env)
            self.assertEqual(env, {})
            self.assertEqual(set(previous), {"SSL_CERT_FILE", "SSL_CERT_DIR"})

            env = {"SSL_CERT_FILE": str(good), "SSL_CERT_DIR": tmp}
            self.assertEqual(webview.usable_ca_env(env), {})
            self.assertEqual(env["SSL_CERT_FILE"], str(good))

    def test_a_panic_is_reported_as_one_not_as_a_missing_webkitgtk(self):
        self.assertEqual(webview.panic_reason(self._PANIC),
                         "No CA certificates were loaded from the system")
        self.assertIsNone(webview.panic_reason(
            "xodus-cli: error while loading shared libraries: libX11.so.6"))
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "xodus-cli"
            binary.write_text(f"#!{SH}\nprintf '%s' \"$PANIC\" >&2\n"
                              "exit 101\n")
            binary.chmod(0o755)
            env = {"PATH": "/usr/bin", "PANIC": self._PANIC}
            with mock.patch.object(webview, "prepare") as prepare, \
                    self.assertRaises(webview.BolError) as raised:
                webview.apply(binary, env)
            message = str(raised.exception)
            self.assertIn("No CA certificates", message)
            self.assertIn("ca-certificates", message)
            self.assertNotIn("WebKitGTK", message)
            prepare.assert_not_called()
            self.assertEqual(env, {"PATH": "/usr/bin", "PANIC": self._PANIC})


class HostLibraryDirsTests(unittest.TestCase):
    """#249: a WebKitGTK put on LD_LIBRARY_PATH alone, as Guix wraps it."""

    def test_the_host_webkitgtk_s_own_directories_are_added(self):
        missing = ("xodus-cli: error while loading shared libraries: "
                   "libgtk-3.so.0: cannot open shared object file: No such "
                   "file or directory")

        def load(binary, env=None):
            path = (env or os.environ).get("LD_LIBRARY_PATH", "")
            return None if "/gnu/store/gtk/lib" in path else missing

        env = {"PATH": "/usr/bin", "LD_LIBRARY_PATH": "/gnu/store/webkit/lib"}
        with mock.patch.object(webview, "load_failure", side_effect=load), \
                mock.patch.object(webview, "host_webkit_dirs",
                                  return_value=["/gnu/store/webkit/lib",
                                                "/gnu/store/gtk/lib"]), \
                mock.patch.object(webview, "host_tls_available",
                                  return_value=True), \
                mock.patch.object(webview, "host_egl_failure",
                                  return_value=None), \
                mock.patch.object(webview, "prepare") as prepare:
            webview._HOST_PROBE.clear()
            previous = webview.apply(Path("/x/xodus-cli"), env)
        prepare.assert_not_called()
        self.assertEqual(env["LD_LIBRARY_PATH"],
                         "/gnu/store/webkit/lib:/gnu/store/gtk/lib")
        # The game gets the variable back as it was.
        webview.restore_env(env, previous)
        self.assertEqual(env["LD_LIBRARY_PATH"], "/gnu/store/webkit/lib")

    def test_other_failures_are_left_to_the_bundle(self):
        env = {"PATH": "/usr/bin"}
        with mock.patch.object(webview, "host_webkit_dirs") as dirs:
            failure, previous = webview._with_host_webkit_dirs(
                Path("/x"), env, "version `GLIBC_2.38' not found")
        dirs.assert_not_called()
        self.assertEqual((failure is None, previous), (False, {}))


# What xodus-cli printed on Ubuntu 22.04 (glibc 2.35), as issue #264 quotes it.
_OLD_GLIBC = (
    "xodus-cli: /lib/x86_64-linux-gnu/libc.so.6: version `GLIBC_2.38' not "
    "found (required by /home/u/.local/share/bedrock-on-linux/xodus/"
    "xodus-cli)\n"
    "xodus-cli: /lib/x86_64-linux-gnu/libc.so.6: version `GLIBC_2.39' not "
    "found (required by /home/u/.local/share/bedrock-on-linux/xodus/"
    "xodus-cli)\n")


class OldGlibcTests(unittest.TestCase):
    """A C library older than xodus-cli is not a missing WebKitGTK (#264)."""

    def test_the_newest_version_asked_for_is_named(self):
        with mock.patch.object(webview, "_host_glibc", return_value="2.35"):
            message = webview.glibc_too_old_message(_OLD_GLIBC)
        self.assertIn("glibc 2.39 or newer", message)
        self.assertIn("this system has glibc 2.35", message)
        self.assertIn("Flatpak", message)
        self.assertNotIn(webview.host_package_name(), message)

    def test_versions_compare_as_numbers(self):
        message = webview.glibc_too_old_message(
            "version `GLIBC_2.9' not found\nversion `GLIBC_2.10' not found")
        self.assertIn("glibc 2.10 or newer", message)

    def test_other_loader_failures_are_not_about_glibc(self):
        self.assertIsNone(webview.glibc_too_old_message(
            "xodus-cli: error while loading shared libraries: "
            "libwebkit2gtk-4.1.so.0: cannot open shared object file"))
        self.assertIsNone(webview.glibc_too_old_message(""))
        self.assertIsNone(webview.glibc_too_old_message(None))

    def test_the_bundle_is_not_downloaded_for_an_old_glibc(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "xodus-cli"
            # Shell builtins only: PATH is /usr/bin, which a build sandbox
            # such as Guix's does not have (#404).
            binary.write_text(
                f"#!{SH}\nwhile IFS= read -r line; do printf '%s\\n' "
                "\"$line\"; done >&2 <<'EOF'\n" + _OLD_GLIBC + "EOF\nexit 1\n")
            binary.chmod(0o755)
            env = {"PATH": "/usr/bin"}

            with mock.patch.object(
                    webview, "prepare",
                    side_effect=AssertionError(
                        "the bundle is built against the same glibc")), \
                    self.assertRaises(webview.BolError) as raised:
                webview.apply(binary, env)

            self.assertIn("glibc 2.39 or newer", str(raised.exception))
            self.assertEqual(env, {"PATH": "/usr/bin"})

    @staticmethod
    def _bundle_too_new(base, host_has_webkit):
        """A stand-in xodus-cli that the bundle under ``base`` cannot load.

        Linked against glibc 2.31 like the -p14 build, it starts on the host
        when the host has WebKitGTK; through the bundle it gets as far as the
        bundle's own libraries, which ask for a newer glibc than the host's.
        """
        lib = base / "bundle" / "lib" / "libwebkit2gtk-4.1.so.0"
        binary = base / "xodus-cli"
        host = ("exit 0" if host_has_webkit else
                "echo 'xodus-cli: error while loading shared libraries: "
                "libwebkit2gtk-4.1.so.0: cannot open shared object file: "
                "No such file or directory' >&2; exit 127")
        binary.write_text(
            f"#!{SH}\n"
            f'case "$LD_LIBRARY_PATH" in *"{base}/bundle/lib"*)\n'
            "  echo \"xodus-cli: /lib/x86_64-linux-gnu/libc.so.6: version "
            f"\\`GLIBC_2.38' not found (required by {lib})\" >&2\n"
            "  exit 1;;\n"
            f"esac\n{host}\n")
        binary.chmod(0o755)
        return binary

    def test_a_bundle_too_new_for_this_glibc_names_the_host_package(self):
        bundle = Path("/data/xodus-webview")
        text = ("xodus-cli: /lib/x86_64-linux-gnu/libc.so.6: version "
                "`GLIBC_2.38' not found (required by "
                f"{bundle}/lib/libwebkit2gtk-4.1.so.0)\n"
                "xodus-cli: /lib/x86_64-linux-gnu/libc.so.6: version "
                "`GLIBC_2.36' not found (required by "
                f"{bundle}/lib/libsoup-3.0.so.0)\n")
        with mock.patch.object(webview, "_host_glibc", return_value="2.35"):
            message = webview.glibc_too_old_message(text, bundle)
        self.assertIn("glibc 2.38 or newer", message)
        self.assertIn("this system has glibc 2.35", message)
        self.assertIn(webview.host_package_name(), message)
        # The binary asking for it too is the old answer: no package helps.
        with mock.patch.object(webview, "_host_glibc", return_value="2.35"):
            message = webview.glibc_too_old_message(text + _OLD_GLIBC, bundle)
        self.assertNotIn(webview.host_package_name(), message)

    def test_a_host_webkitgtk_is_kept_when_the_bundle_cannot_load(self):
        # The bundle stands in for a host WebKitGTK without TLS; on a glibc
        # too old for the bundle, the host's is still what runs the game.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            binary = self._bundle_too_new(base, host_has_webkit=True)
            env = {"PATH": "/usr/bin"}
            with mock.patch.object(webview, "host_tls_available",
                                   return_value=False), \
                    mock.patch.object(webview, "prepare",
                                      return_value=base / "bundle"), \
                    mock.patch.object(webview, "info") as said:
                previous = webview.apply(binary, env)
            self.assertNotIn("LD_LIBRARY_PATH", env)
            self.assertNotIn("GIO_EXTRA_MODULES", env)
            self.assertIn("glibc", said.call_args.args[0])
            webview.restore_env(env, previous)
            self.assertEqual(env, {"PATH": "/usr/bin"})

    def test_a_host_webkitgtk_is_kept_whatever_stops_the_bundle(self):
        # Guix and NixOS: the host's library loads (wrapped by the package),
        # a probe still sends the sign-in to the bundle, and the bundle has
        # no FHS loader to start with (#249). xodus-cli must keep running.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            binary = base / "xodus-cli"
            binary.write_text(
                f"#!{SH}\n"
                f'case "$LD_LIBRARY_PATH" in *"{base}/bundle/lib"*)\n'
                "  echo 'cannot execute: required file not found' >&2\n"
                "  exit 127;;\n"
                "esac\nexit 0\n")
            binary.chmod(0o755)
            env = {"PATH": "/usr/bin"}
            with mock.patch.object(webview, "host_tls_available",
                                   return_value=False), \
                    mock.patch.object(webview, "prepare",
                                      return_value=base / "bundle"), \
                    mock.patch.object(webview, "info") as said:
                previous = webview.apply(binary, env)
            self.assertNotIn("LD_LIBRARY_PATH", env)
            self.assertIn("keeping the system's WebKitGTK",
                          said.call_args.args[0])
            webview.restore_env(env, previous)
            self.assertEqual(env, {"PATH": "/usr/bin"})

    def test_a_host_webkitgtk_is_kept_when_the_bundle_cannot_be_fetched(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "xodus-cli"
            binary.write_text(f"#!{SH}\nexit 0\n")
            binary.chmod(0o755)
            env = {"PATH": "/usr/bin"}
            with mock.patch.object(webview, "host_tls_available",
                                   return_value=False), \
                    mock.patch.object(webview, "prepare",
                                      side_effect=webview.BolError("offline")), \
                    mock.patch.object(webview, "info") as said:
                previous = webview.apply(binary, env)
            self.assertIn("offline", said.call_args.args[0])
            webview.restore_env(env, previous)
            self.assertEqual(env, {"PATH": "/usr/bin"})

    def test_no_host_webkitgtk_and_a_bundle_too_new_names_the_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            binary = self._bundle_too_new(base, host_has_webkit=False)
            env = {"PATH": "/usr/bin"}
            with mock.patch.object(webview, "prepare",
                                   return_value=base / "bundle"), \
                    mock.patch.object(webview, "_host_glibc",
                                      return_value="2.35"), \
                    self.assertRaises(webview.BolError) as raised:
                webview.apply(binary, env)
            self.assertIn("glibc 2.38 or newer", str(raised.exception))
            self.assertIn(webview.host_package_name(), str(raised.exception))
            self.assertEqual(env, {"PATH": "/usr/bin"})

    def test_a_failed_xodus_command_reports_the_glibc_floor(self):
        message = xodus._loader_failure(_OLD_GLIBC)
        self.assertIn("glibc 2.39 or newer", message)
        self.assertNotIn(webview.host_package_name(), message)


class DoctorStatusTests(unittest.TestCase):
    def test_the_host_library_needs_no_package(self):
        with mock.patch.object(webview, "host_has_webkitgtk", lambda: True):
            self.assertEqual(webview.status(), ("OK (store sign-in)", None))

    def test_an_installed_bundle_needs_no_package(self):
        with mock.patch.object(webview, "host_has_webkitgtk", lambda: False), \
                mock.patch.object(webview, "installed", lambda: True):
            self.assertEqual(webview.status(), ("OK (bundled runtime)", None))

    def test_a_published_bundle_is_reported_as_pending(self):
        with mock.patch.object(webview, "host_has_webkitgtk", lambda: False), \
                mock.patch.object(webview, "installed", lambda: False), \
                mock.patch.object(webview, "XODUS_WEBVIEW_SHA256", "ab" * 32):
            summary, package = webview.status()
            self.assertIn("first use", summary)
            self.assertIsNone(package)

    def test_nothing_to_use_asks_for_the_host_package(self):
        with mock.patch.object(webview, "host_has_webkitgtk", lambda: False), \
                mock.patch.object(webview, "installed", lambda: False), \
                mock.patch.object(webview, "XODUS_WEBVIEW_SHA256", ""):
            summary, package = webview.status()
            self.assertIn("MISSING", summary)
            self.assertEqual(package, webview.host_package_name())


class LauncherIntegrationTests(unittest.TestCase):
    def test_the_loader_error_is_translated(self):
        """"No such file or directory" is what issue #184 was reported as."""
        message = xodus._loader_failure(
            "/home/deck/.local/share/bedrock-on-linux/xodus/xodus-cli: error "
            "while loading shared libraries: libwebkit2gtk-4.1.so.0: cannot "
            "open shared object file: No such file or directory")
        self.assertIn("libwebkit2gtk-4.1.so.0", message)
        self.assertIn(webview.host_package_name(), message)
        self.assertIsNone(xodus._loader_failure("Package was not found"))

    def test_the_game_is_not_started_with_the_bundle(self):
        """The runtime is for xodus-cli; Wine brings its own libraries."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            binary = base / "xodus" / "xodus-cli"
            binary.parent.mkdir()
            binary.write_text(f"#!{SH}\nexit 0\n")
            binary.chmod(0o755)
            _encrypted_build(base / "game")
            env = {"LD_LIBRARY_PATH": "/game/lib", "PATH": "/usr/bin"}

            with mock.patch.object(xodus, "ensure_cli", lambda: binary), \
                    mock.patch.object(xodus, "signed_in", return_value=True), \
                    mock.patch.object(xodus, "home",
                                      return_value=base / "xodus-home"), \
                    mock.patch.object(
                        xodus.webview, "apply",
                        lambda _binary, environment: (
                            environment.update(LD_LIBRARY_PATH="/bundle/lib"),
                            {"LD_LIBRARY_PATH": "/game/lib"})[1]):
                command = xodus.wrap_encrypted_launch(
                    ["/bin/wine", "Minecraft.Windows.exe"], base / "game",
                    base / "run", env=env)

            self.assertEqual(command[:2], [str(binary), "run"])
            self.assertEqual(env["LD_LIBRARY_PATH"], "/bundle/lib")
            wrapper = (base / "run" / "xodus-launch-wrapper.py").read_text()
            # HOME rides along the same way: xodus-cli reads the licence out
            # of the launcher's Xodus home, the game must not (issue #198).
            self.assertEqual(_restore_map(wrapper),
                             {"LD_LIBRARY_PATH": "/game/lib", "HOME": None})

    def test_a_host_with_webkitgtk_restores_only_the_webview_settings(self):
        """No bundle to take back out, but the game still loses #186 and #236.

        Neither belongs to Minecraft: it draws nothing through WebKitGTK, and
        its own accessibility is Wine's business.
        """
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            binary = base / "xodus" / "xodus-cli"
            binary.parent.mkdir()
            binary.write_text(f"#!{SH}\nexit 0\n")
            binary.chmod(0o755)
            _encrypted_build(base / "game")
            env = {"PATH": "/usr/bin"}

            with mock.patch.object(xodus, "ensure_cli", lambda: binary), \
                    mock.patch.object(xodus, "signed_in", return_value=True), \
                    mock.patch.object(xodus, "home",
                                      return_value=base / "xodus-home"):
                xodus.wrap_encrypted_launch(
                    ["/bin/wine", "Minecraft.Windows.exe"], base / "game",
                    base / "run", env=env)

            self.assertEqual(env[webview._RENDERER], "1")
            wrapper = (base / "run" / "xodus-launch-wrapper.py").read_text()
            self.assertEqual(_restore_map(wrapper),
                             {webview._RENDERER: None, webview._PAINT: None,
                              webview._A11Y: None, "HOME": None})

    def test_the_game_launch_hands_over_its_environment(self):
        """env= is what carries both the bundle and #186 into xodus-cli run.

        It was dropped once already, by an unrelated indentation fix, which
        left every encrypted launch running against the session's environment
        instead -- with no library on the hosts that need the bundle.
        """
        tree = ast.parse(Path(launch.__file__).read_text(encoding="utf-8"))
        calls = [node for node in ast.walk(tree)
                 if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Attribute)
                 and node.func.attr == "wrap_encrypted_launch"]
        self.assertTrue(calls, "bol.launch no longer wraps encrypted launches")
        for call in calls:
            self.assertIn("env", [word.arg for word in call.keywords],
                          "wrap_encrypted_launch() was called without env=")



class TlsBackendTests(unittest.TestCase):
    """A WebKitGTK whose GIO has no TLS module cannot sign anyone in (#249)."""

    def setUp(self):
        webview._TLS_CACHE.clear()
        self.addCleanup(webview._TLS_CACHE.clear)

    def _probe(self, returncode=None, raises=None, stdout=""):
        def run(argv, **kwargs):
            self.argv, self.kwargs = argv, kwargs
            if raises is not None:
                raise raises
            return mock.Mock(returncode=returncode, stdout=stdout)
        with mock.patch.object(webview.subprocess, "run", side_effect=run):
            return _REAL_TLS_PROBE({"GIO_MODULE_DIR": "/nowhere"})

    def test_gio_without_a_tls_backend_is_reported(self):
        self.assertFalse(self._probe(returncode=webview._TLS_MISSING))
        # Asked of the GIO WebKitGTK loads, in the environment xodus-cli gets.
        self.assertIn("libwebkit2gtk-4.1.so.0", self.argv[-1])
        self.assertIn("g_tls_backend_supports_tls", self.argv[-1])
        self.assertEqual(self.kwargs["env"], {"GIO_MODULE_DIR": "/nowhere"})

    def test_a_tls_backend_is_reported(self):
        self.assertTrue(self._probe(returncode=0))

    def test_a_probe_that_cannot_tell_changes_nothing(self):
        self.assertTrue(self._probe(returncode=1))
        webview._TLS_CACHE.clear()
        self.assertTrue(self._probe(raises=OSError("no python")))

    def test_the_answer_is_kept_for_the_same_environment(self):
        self._probe(returncode=webview._TLS_MISSING)
        with mock.patch.object(webview.subprocess, "run",
                               side_effect=AssertionError("probed twice")):
            self.assertFalse(_REAL_TLS_PROBE({"GIO_MODULE_DIR": "/nowhere"}))

    def test_a_host_library_without_tls_gives_way_to_the_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            binary = base / "xodus-cli"
            binary.write_text(f"#!{SH}\nexit 0\n")
            binary.chmod(0o755)
            env = {"PATH": "/usr/bin"}
            with mock.patch.object(webview, "host_tls_available",
                                   return_value=False), \
                    mock.patch.object(webview, "prepare",
                                      return_value=base / "bundle") as prepared, \
                    mock.patch.object(webview, "info") as said:
                previous = webview.apply(binary, env)
            prepared.assert_called_once()
            self.assertTrue(env["LD_LIBRARY_PATH"].startswith(
                str(base / "bundle" / "lib")))
            self.assertEqual(env["GIO_EXTRA_MODULES"],
                             str(base / "bundle" / "gio-modules"))
            self.assertIn("TLS", said.call_args.args[0])
            webview.restore_env(env, previous)
            self.assertEqual(env, {"PATH": "/usr/bin"})

    def test_doctor_names_a_host_library_without_tls(self):
        with mock.patch.object(webview, "host_has_webkitgtk", lambda: True), \
                mock.patch.object(webview, "host_tls_available",
                                  lambda env=None: False):
            summary, package = webview.status()
        self.assertIn("no TLS support", summary)
        self.assertIsNone(package)


class ProxyResolverTests(unittest.TestCase):
    """#249 on a real Guix: GIO's GNOME proxy resolver, built without its
    settings schema, kills WebKitGTK's network process as it starts."""

    _KILLED = -5  # SIGTRAP, what g_error() ends a process with

    def setUp(self):
        webview._TLS_CACHE.clear()
        self.addCleanup(webview._TLS_CACHE.clear)

    def _probe(self, returncode, stdout=""):
        def run(argv, **kwargs):
            self.argv = argv
            return mock.Mock(returncode=returncode, stdout=stdout)
        with mock.patch.object(webview.subprocess, "run", side_effect=run):
            return (_REAL_TLS_PROBE({"GIO_MODULE_DIR": "/x"}),
                    _REAL_PROXY_CHECK({"GIO_MODULE_DIR": "/x"}))

    def test_a_probe_killed_after_tls_is_the_proxy_resolver(self):
        self.assertEqual(self._probe(self._KILLED, "tls\n"), (True, True))
        # The question comes after the TLS answer, in the same process.
        source = self.argv[-1]
        self.assertLess(source.index("g_tls_backend_supports_tls"),
                        source.index("tls\\n"))
        self.assertLess(source.index("tls\\n"),
                        source.index("g_proxy_resolver_get_default"))

    def test_a_probe_killed_before_tls_cannot_tell(self):
        self.assertEqual(self._probe(self._KILLED), (True, False))

    def test_no_tls_asks_nothing_of_the_proxy(self):
        self.assertEqual(self._probe(webview._TLS_MISSING), (False, False))

    def test_a_working_resolver_is_reported(self):
        self.assertEqual(self._probe(0, "tls\n"), (True, False))

    def test_both_questions_share_one_probe(self):
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            return mock.Mock(returncode=0, stdout="tls\n")
        with mock.patch.object(webview.subprocess, "run", side_effect=run):
            _REAL_TLS_PROBE({"GIO_MODULE_DIR": "/x"})
            _REAL_PROXY_CHECK({"GIO_MODULE_DIR": "/x"})
        self.assertEqual(len(calls), 1)

    @staticmethod
    def _aborts_unless(*working):
        return lambda env=None: (env or {}).get(
            "GIO_USE_PROXY_RESOLVER") not in working

    def test_libproxy_stands_in_for_a_fatal_default(self):
        env = {"PATH": "/usr/bin"}
        with mock.patch.object(webview, "host_proxy_aborts",
                               self._aborts_unless("libproxy", "dummy")), \
                mock.patch.object(webview, "info") as said:
            previous = webview.portable_proxy_resolver(env)
        self.assertEqual(env["GIO_USE_PROXY_RESOLVER"], "libproxy")
        self.assertIn("org.gnome.system.proxy", said.call_args.args[0])
        webview.restore_env(env, previous)
        self.assertEqual(env, {"PATH": "/usr/bin"})

    def test_the_first_resolver_that_survives_is_taken(self):
        env = {}
        with mock.patch.object(webview, "host_proxy_aborts",
                               self._aborts_unless("dummy")), \
                mock.patch.object(webview, "info"):
            webview.portable_proxy_resolver(env)
        self.assertEqual(env["GIO_USE_PROXY_RESOLVER"], "dummy")

    def test_nothing_changes_where_the_default_survives(self):
        env = {"PATH": "/usr/bin"}
        with mock.patch.object(webview, "host_proxy_aborts",
                               lambda env=None: False):
            self.assertEqual(webview.portable_proxy_resolver(env), {})
        self.assertEqual(env, {"PATH": "/usr/bin"})

    def test_a_resolver_the_session_chose_is_kept(self):
        env = {"GIO_USE_PROXY_RESOLVER": "gnome"}
        with mock.patch.object(webview, "host_proxy_aborts",
                               side_effect=AssertionError("probed")):
            self.assertEqual(webview.portable_proxy_resolver(env), {})
        self.assertEqual(env, {"GIO_USE_PROXY_RESOLVER": "gnome"})

    def test_nothing_is_set_when_no_resolver_survives(self):
        env = {}
        with mock.patch.object(webview, "host_proxy_aborts",
                               lambda env=None: True):
            self.assertEqual(webview.portable_proxy_resolver(env), {})
        self.assertEqual(env, {})

    def test_the_sign_in_gets_it_and_the_game_does_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "xodus-cli"
            binary.write_text(f"#!{SH}\nexit 0\n")
            binary.chmod(0o755)
            env = {"PATH": "/usr/bin"}
            with mock.patch.object(webview, "host_proxy_aborts",
                                   self._aborts_unless("libproxy")), \
                    mock.patch.object(webview, "prepare") as prepare, \
                    mock.patch.object(webview, "info"):
                webview._HOST_PROBE.clear()
                previous = webview.apply(binary, env)
            prepare.assert_not_called()
            self.assertEqual(env["GIO_USE_PROXY_RESOLVER"], "libproxy")
            webview.restore_env(env, previous)
            self.assertNotIn("GIO_USE_PROXY_RESOLVER", env)

    def test_a_host_kept_over_a_bundle_that_does_not_load_gets_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            binary = base / "xodus-cli"
            bundle = str(base / "bundle" / "lib")
            binary.write_text(
                f"#!{SH}\ncase \"$LD_LIBRARY_PATH\" in *{bundle}*)\n"
                "  echo 'xodus-cli: error while loading shared libraries: "
                "libxkbcommon.so.0: cannot open shared object file' >&2\n"
                "  exit 127;;\nesac\nexit 0\n")
            binary.chmod(0o755)
            env = {"PATH": "/usr/bin"}
            with mock.patch.object(webview, "host_egl_failure",
                                   lambda env=None: "no EGL"), \
                    mock.patch.object(webview, "host_proxy_aborts",
                                      self._aborts_unless("libproxy")), \
                    mock.patch.object(webview, "prepare",
                                      return_value=base / "bundle"), \
                    mock.patch.object(webview, "info"):
                webview._HOST_PROBE.clear()
                webview.apply(binary, env)
            self.assertNotIn(bundle, env.get("LD_LIBRARY_PATH", ""))
            self.assertEqual(env["GIO_USE_PROXY_RESOLVER"], "libproxy")

    def test_doctor_says_another_resolver_is_used(self):
        with mock.patch.object(webview, "host_has_webkitgtk", lambda: True), \
                mock.patch.object(webview, "host_proxy_aborts",
                                  lambda env=None: True), \
                mock.patch.dict(os.environ):
            os.environ.pop("GIO_USE_PROXY_RESOLVER", None)
            summary, package = webview.status()
        self.assertTrue(summary.startswith("OK"))
        self.assertIn("org.gnome.system.proxy", summary)
        self.assertIsNone(package)


class EglDisplayTests(unittest.TestCase):
    """WebKitGTK cannot draw a page without an EGL display (#273)."""

    def setUp(self):
        webview._EGL_CACHE.clear()
        self.addCleanup(webview._EGL_CACHE.clear)

    def _probe(self, returncode=None, stdout="", raises=None):
        def run(argv, **kwargs):
            self.argv, self.kwargs = argv, kwargs
            if raises is not None:
                raise raises
            return mock.Mock(returncode=returncode, stdout=stdout)
        with mock.patch.object(webview.subprocess, "run", side_effect=run):
            return webview.egl_failure({"DISPLAY": ":0"})

    def test_a_display_that_does_not_open_is_reported_with_its_error(self):
        # 0x300C, what libglvnd answers when no EGL vendor is installed.
        failure = self._probe(returncode=webview._EGL_NO_DISPLAY,
                              stdout="default 12300\n")
        self.assertEqual(failure, "the default EGL display did not open "
                                  "(EGL_BAD_PARAMETER)")
        # The same two questions as WebKitGTK's web process, in its order.
        self.assertIn("EGL_MESA_platform_surfaceless", self.argv[-1])
        self.assertIn("eglGetDisplay", self.argv[-1])
        self.assertEqual(self.kwargs["env"], {"DISPLAY": ":0"})

    def test_libegl_is_looked_for_where_webkitgtk_finds_it(self):
        # Guix and Nix give no libEGL.so.1 to the loader's search: WebKitGTK
        # links libepoxy, which opens mesa's by its full path (#249).
        self._probe(returncode=0)
        source = self.argv[-1]
        self.assertLess(source.index("libwebkit2gtk-4.1.so.0"),
                        source.index("epoxy_has_egl"))
        self.assertLess(source.index("epoxy_has_egl"),
                        source.index("CDLL('libEGL.so.1')"))

    def test_a_missing_library_is_reported(self):
        failure = self._probe(returncode=webview._EGL_NO_LIBRARY,
                              stdout="libEGL.so.1: cannot open shared object "
                                     "file: No such file or directory\n")
        self.assertIn("libEGL.so.1 could not be loaded", failure)

    def test_a_working_display_is_no_failure(self):
        self.assertIsNone(self._probe(returncode=0))

    def test_a_probe_that_cannot_tell_refuses_nothing(self):
        self.assertIsNone(self._probe(returncode=1, stdout="Traceback"))
        webview._EGL_CACHE.clear()
        self.assertIsNone(self._probe(raises=OSError("no python")))

    def test_the_answer_is_kept_for_the_same_environment(self):
        self._probe(returncode=webview._EGL_NO_DISPLAY, stdout="default 12288")
        with mock.patch.object(webview.subprocess, "run",
                               side_effect=AssertionError("probed twice")):
            self.assertIn("default EGL display",
                          webview.egl_failure({"DISPLAY": ":0"}))

    def test_what_the_page_process_prints_when_it_gives_up_is_recognised(self):
        for line, platform in (
                ("Could not create default EGL display: EGL_BAD_PARAMETER. "
                 "Aborting...", "default"),
                ("Could not create surfaceless EGL display: EGL_NOT_INITIALIZED."
                 " Aborting...", "surfaceless")):
            match = webview.EGL_ABORT.search(line)
            self.assertIsNotNone(match, line)
            self.assertEqual(match.group(1), platform)

    def _host_check(self, version, failure="no display"):
        with mock.patch.object(webview, "host_webkit_version",
                               return_value=version), \
                mock.patch.object(webview, "egl_failure",
                                  return_value=failure) as probed:
            return _REAL_EGL_CHECK({"DISPLAY": ":0"}), probed

    def test_a_host_webkitgtk_from_2_54_on_is_never_asked(self):
        # It draws the page with no EGL display at all.
        for version in ((2, 54), (2, 56), (3, 0), None):
            answer, probed = self._host_check(version)
            self.assertIsNone(answer, version)
            probed.assert_not_called()

    def test_an_older_host_webkitgtk_without_a_display_cannot_draw(self):
        answer, probed = self._host_check((2, 52))
        self.assertEqual(answer, "its WebKitGTK 2.52 needs an EGL display, "
                                 "and no display")
        probed.assert_called_once_with({"DISPLAY": ":0"})
        answer, _ = self._host_check((2, 52), failure=None)
        self.assertIsNone(answer)

    def test_an_old_host_library_that_cannot_draw_gives_way_to_the_bundle(
            self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            binary = base / "xodus-cli"
            binary.write_text(f"#!{SH}\nexit 0\n")
            binary.chmod(0o755)
            env = {"PATH": "/usr/bin"}
            with mock.patch.object(webview, "host_egl_failure",
                                   return_value="its WebKitGTK 2.52 needs an "
                                                "EGL display, and none"), \
                    mock.patch.object(webview, "prepare",
                                      return_value=base / "bundle") as prepared, \
                    mock.patch.object(webview, "info") as said:
                previous = webview.apply(binary, env)
            prepared.assert_called_once()
            self.assertTrue(env["LD_LIBRARY_PATH"].startswith(
                str(base / "bundle" / "lib")))
            self.assertIn("draws without one", said.call_args.args[0])
            webview.restore_env(env, previous)
            self.assertEqual(env, {"PATH": "/usr/bin"})

    def test_doctor_names_a_host_library_that_cannot_draw(self):
        with mock.patch.object(webview, "host_has_webkitgtk", lambda: True), \
                mock.patch.object(webview, "host_egl_failure",
                                  lambda env=None: "its WebKitGTK 2.52 needs "
                                                   "an EGL display, and none"):
            summary, package = webview.status()
        self.assertIn("bundled runtime is used instead", summary)
        self.assertIn("2.52", summary)
        self.assertIsNone(package)

    def test_the_message_says_what_to_install(self):
        message = webview.egl_message("the default EGL display did not open "
                                      "(EGL_BAD_PARAMETER)")
        self.assertIn("blank", message)
        self.assertIn("Mesa", message)
        self.assertIn("EGL_BAD_PARAMETER", message)


if __name__ == "__main__":
    unittest.main()
