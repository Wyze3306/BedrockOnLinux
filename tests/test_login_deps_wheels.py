"""Xbox Live's cryptography, fetched without pip (#507).

A portable .pyz on SteamOS whose Python moved to 3.14 had no cryptography
any more, and no pip to get one: every Xbox Live check said "a required
Python dependency is missing" and sent the player to Repair, which installs
no Python package. The launcher now fetches pinned wheels itself, as it does
the GUI toolkit, and the pre-auth asks for them when its import fails.
"""
# SPDX-License-Identifier: MIT

import hashlib
import io
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from bol import auth, deps


def _wheel(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o644 << 16
            archive.writestr(info, data)
    return buffer.getvalue()


class LoginWheelSetTests(unittest.TestCase):
    def test_each_python_line_gets_its_own_cffi(self):
        for line in ((3, 10), (3, 12), (3, 13), (3, 14), (3, 15)):
            tag, glibc, wheels = deps.login_wheel_set(
                line, machine="x86_64", free_threaded=False)
            names = [url.rsplit("/", 1)[-1] for url, _sha in wheels]
            cp = f"cp{line[0]}{line[1]}"
            self.assertEqual(tag, f"cryptography-43.0.3-{cp}")
            self.assertEqual(glibc, (2, 28))
            self.assertIn(
                "cryptography-43.0.3-cp39-abi3-manylinux_2_28_x86_64.whl",
                names)
            self.assertIn(f"cffi-2.1.1-{cp}-{cp}-manylinux2014_x86_64."
                          "manylinux_2_17_x86_64.whl", names)
            self.assertIn("pycparser-3.0-py3-none-any.whl", names)
            for _url, sha256 in wheels:
                self.assertRegex(sha256, r"^[0-9a-f]{64}$")

    def test_no_pinned_wheel_means_pip_alone(self):
        self.assertIsNone(deps.login_wheel_set(
            (3, 14), machine="aarch64", free_threaded=False))
        self.assertIsNone(deps.login_wheel_set(
            (3, 14), machine="x86_64", free_threaded=True))
        self.assertIsNone(deps.login_wheel_set(
            (3, 16), machine="x86_64", free_threaded=False))

    def test_the_bytes_are_the_appimages(self):
        pinned = (Path(__file__).resolve().parent.parent
                  / "third_party/requirements-appimage.txt").read_text()
        self.assertIn(deps.CRYPTOGRAPHY_WHEEL[1], pinned)
        self.assertIn(deps.PYCPARSER_WHEEL[1], pinned)


class LoginDepsWithoutPipTests(unittest.TestCase):
    """A Python with no cryptography and no pip, as on the Steam Deck."""

    module = "bol_toy_crypto_507"

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        root = Path(self.td.name)
        self.base, self.cache = root / "python-gui", root / "cache"
        self.cache.mkdir()
        self.payload = _wheel({
            f"{self.module}/__init__.py": "",
            f"{self.module}/ec.py": "READY = True\n",
        })
        url = "https://files.example/toy_crypto-1.0-py3-none-any.whl"
        self.sets = {"cryptography": ("toy-crypto-1.0", None, (
            (url, hashlib.sha256(self.payload).hexdigest()),))}
        self.downloads = []
        self.pip = []

        def download(url, dest, *_args, **_kwargs):
            self.downloads.append(url)
            Path(dest).write_bytes(self.payload)
            return dest

        for patcher in (
                mock.patch.object(deps, "PRIVATE_WHEELS", self.sets),
                mock.patch.object(deps, "_LOGIN_IMPORTS",
                                  (f"{self.module}.ec",)),
                mock.patch.object(deps, "_LOGIN_MODULE_ROOTS",
                                  (self.module,)),
                mock.patch.object(deps, "private_toolkit_dir",
                                  return_value=self.base),
                mock.patch.object(deps, "_pip_install",
                                  side_effect=lambda pkgs: self.pip.append(
                                      list(pkgs)) or False),
                mock.patch("bol.config.CACHE", self.cache),
                mock.patch("bol.util.download", side_effect=download),
                mock.patch.object(deps, "info"),
                mock.patch.object(deps, "ok"),
                mock.patch.object(deps, "warn"),
                mock.patch.object(sys, "path", list(sys.path)),
                mock.patch.dict(os.environ, {}, clear=False)):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop("BOL_NO_PIP", None)
        for name in (self.module, f"{self.module}.ec"):
            self.addCleanup(sys.modules.pop, name, None)

    def test_fetched_from_the_pinned_wheels_without_pip(self):
        self.assertEqual(deps.ensure_login_deps(), [])
        self.assertEqual(len(self.downloads), 1)
        self.assertEqual(self.pip, [], "pip is not needed for it")
        self.assertTrue((self.base / "toy-crypto-1.0" / deps._COMPLETE)
                        .is_file())
        self.assertEqual(deps.missing_login_deps(), [])

    def test_the_next_start_finds_it_without_the_network(self):
        deps.ensure_login_deps()
        sys.path.remove(str(self.base / "toy-crypto-1.0"))
        sys.modules.pop(f"{self.module}.ec", None)
        sys.modules.pop(self.module, None)
        self.assertEqual(deps.missing_login_deps(), [])
        self.assertEqual(len(self.downloads), 1)

    def test_neither_way_says_what_to_install(self):
        self.payload = b"not the pinned bytes"
        self.assertEqual(deps.ensure_login_deps(), ["cryptography"])
        message = deps.warn.call_args[0][0]
        self.assertIn("cryptography", message)
        self.assertIn("SHA-256", message)
        self.assertIn("pip is not available", message)
        self.assertIn("AppImage", message)
        self.assertNotIn("Repair", message)


class PreauthFetchesItsDependencyTests(unittest.TestCase):
    """xbl_preauth mends a missing cryptography rather than give up."""

    def _preauth(self, ensure):
        hidden = {"cryptography.hazmat.primitives": None,
                  "cryptography.hazmat.primitives.asymmetric": None}
        lifted = []

        def fetch():
            lifted.append(True)
            if ensure == "fixed":
                for name in hidden:
                    sys.modules.pop(name, None)
                return []
            return ["cryptography"]

        unreachable = OSError("no network in this test")
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(auth, "DATA", Path(td)), \
                mock.patch.dict(sys.modules, hidden), \
                mock.patch("bol.deps.ensure_login_deps", side_effect=fetch), \
                mock.patch("urllib.request.urlopen",
                           side_effect=unreachable), \
                mock.patch.object(auth, "warn"), \
                mock.patch.object(auth, "info"), \
                mock.patch.object(auth, "ok"):
            self.assertFalse(auth.xbl_preauth("access-token"))
        self.assertEqual(lifted, [True])
        return auth.xbl_preauth_diagnostic()

    def test_a_fetched_package_lets_it_go_on(self):
        diagnostic = self._preauth("fixed")
        # It reached Xbox Live, which this test does not answer.
        self.assertEqual(diagnostic["category"], "network")

    def test_one_that_cannot_be_had_is_not_sent_to_repair(self):
        diagnostic = self._preauth("missing")
        self.assertEqual(diagnostic["category"], "dependency")
        self.assertNotIn("Repair", diagnostic["message"])
        self.assertIn("python3-cryptography", diagnostic["message"])


if __name__ == "__main__":
    unittest.main()
