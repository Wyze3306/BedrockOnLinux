"""An install whose downloads run dry: which way it tries next (#542)."""
# SPDX-License-Identifier: MIT

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import fastdl, xodus

_CDN = ("http://assets{}.xboxlive.com/14/abc/"
        "7792d9ce-355a-493c-afbd-768f4a77c3b0/1.26.71.1/pkg.msixvc")
_MIRRORS = [_CDN.format(1), _CDN.format(2)]
_SPARES = [url.replace("assets1", host) for url in _MIRRORS[:1]
           for host in ("d1", "xvcf1")]
_SILENCE = (-9, ["Nothing reached the download for 2 minutes, so this "
                 "attempt was stopped."])


class InstallRecoveryTests(unittest.TestCase):
    """An install whose fast download runs dry (#542): the streaming
    download was tried once on each mirror, and that was the end of it."""

    SIZE = 1000

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name) / "1.26.71.1"
        self.log = Path(tmp.name) / "store-download.log"
        self.steps, self.said, self.options = [], [], []

    @staticmethod
    def _installed(dest):
        (dest / "Minecraft.Windows.exe").write_bytes(b"MZ")
        (dest / "appxmanifest.xml").write_text("<Package/>")
        (dest / xodus.PACKAGE_CACHE).write_bytes(b"cache")
        return 0, ["Complete"]

    def _install(self, held=(), mirrors=_SILENCE, size=SIZE, sources=None,
                 starved=True, proxied=(None, False)):
        """Install a build whose fast download runs dry with each of
        ``held`` bytes in its part file in turn, then completes, and whose
        streaming download answers ``mirrors``; the exception, or None."""
        held = list(held)

        def fast(urls, dest, **options):
            self.steps.append("fast")
            self.options.append((list(urls), options))
            part = Path(str(dest) + ".part")
            if not held:
                part.unlink(missing_ok=True)
                fastdl._meta_path(part).unlink(missing_ok=True)
                Path(dest).write_bytes(b"package")
                return Path(dest)
            part.write_bytes(bytes(self.SIZE))
            fastdl._save_meta(fastdl._meta_path(part), self.SIZE,
                              [(held.pop(0), self.SIZE)])
            stalled = fastdl.DownloadStalled(
                "Nothing arrived for 75 seconds (timed out).")
            stalled.starved = starved
            raise stalled

        def stream(cmd, progress=None, record=None, **_kw):
            if cmd[2].startswith("file://"):
                self.steps.append("unpack")
                return self._installed(Path(cmd[3]))
            self.steps.append(cmd[2])
            return mirrors

        with mock.patch.object(xodus, "DOWNLOAD_LOG", self.log), \
                mock.patch.object(xodus, "ensure_cli",
                                  return_value=Path("/bin/true")), \
                mock.patch.object(xodus, "signed_in", return_value=True), \
                mock.patch.object(xodus, "_package_size",
                                  return_value=size), \
                mock.patch.object(xodus, "_free_space",
                                  return_value=20 << 30), \
                mock.patch.object(xodus, "require_licence") as licence, \
                mock.patch.object(xodus, "_pause_download"), \
                mock.patch.object(xodus, "_download_proxy",
                                  return_value=proxied), \
                mock.patch.object(xodus, "warn", self.said.append), \
                mock.patch.object(fastdl, "download_segmented", fast), \
                mock.patch.object(xodus, "_run_streaming", stream):
            try:
                xodus.install(sources or _MIRRORS, self.dest)
            except xodus.XodusError as exc:
                return exc
            finally:
                self.licences = licence.call_count
        return None

    def _staged(self):
        return sorted(path.name for path in self.dest.iterdir()
                      if path.name.startswith(xodus._DOWNLOAD_STAGE))

    def test_a_silent_fallback_goes_back_to_what_was_downloaded(self):
        self.assertIsNone(self._install(held=[400]))
        self.assertEqual(self.steps,
                         ["fast", *_MIRRORS, "fast", "unpack"])
        self.assertEqual(self.licences, 1)
        self.assertEqual(self._staged(), [])
        said = " ".join(self.said)
        self.assertIn("The 400 B it has is kept.", said)
        self.assertIn("goes on from 400 B", said)

    def test_it_goes_on_for_as_long_as_it_gets_further(self):
        self.assertIsNone(self._install(held=[0, 200, 400, 900]))
        self.assertEqual(self.steps.count("fast"), 5)

    def test_it_ends_once_neither_way_gets_further(self):
        raised = self._install(held=[400, 400, 400])
        self.assertEqual(self.steps, ["fast", *_MIRRORS, "fast"])
        self.assertIn("Nothing came from any of Microsoft's download servers",
                      str(raised))
        self.assertIn("400 B of 1000 B is already here", str(raised))
        self.assertEqual(self._staged(), [
            xodus._DOWNLOAD_STAGE + ".part",
            xodus._DOWNLOAD_STAGE + ".part.meta"])

    def test_most_of_a_package_is_never_streamed_from_the_first_byte(self):
        # 1.9 GiB of 1.9 GiB was here, and the streaming download spent
        # twenty minutes on fetching all of it again (#569).
        self.assertIsNone(self._install(held=[950, 990]))
        self.assertEqual(self.steps, ["fast", "fast", "fast", "unpack"])
        self.assertEqual(self.licences, 1)
        self.assertIn("stopped with 50 B still to come", self.said[0])

    def test_a_last_piece_that_never_comes_ends_with_what_is_missing(self):
        raised = self._install(held=[990, 990])
        self.assertEqual(self.steps, ["fast", "fast"])
        said = str(raised)
        self.assertIn("Nothing arrived for 75 seconds", said)
        self.assertIn("Nothing came from any of Microsoft's download servers",
                      said)
        self.assertIn("All but 10 B of the 1000 B is already here", said)
        self.assertNotIn("network proxy", said)
        self.assertEqual(self._staged(), [
            xodus._DOWNLOAD_STAGE + ".part",
            xodus._DOWNLOAD_STAGE + ".part.meta"])

    def test_a_proxy_the_download_goes_through_is_named(self):
        said = str(self._install(held=[990, 990],
                                 proxied=("127.0.0.1:2080", False)))
        self.assertIn("through the network proxy 127.0.0.1:2080", said)
        self.assertNotIn("Settings", said)
        said = str(self._install(held=[990, 990],
                                 proxied=("127.0.0.1:2080", True)))
        self.assertIn("Settings ▸ Network turns it off", said)

    def test_servers_that_cannot_be_reached_are_named_by_the_streaming_one(
            self):
        # It is over at once then, and says what is in the way: a name that
        # does not resolve, a route that is not there, a busy server.
        raised = self._install(held=[990, 990, 990], starved=False)
        self.assertEqual(self.steps, ["fast", "fast", *_MIRRORS, "fast"])
        self.assertIn("All but 10 B of the 1000 B is already here",
                      str(raised))

    def test_a_refusal_of_the_streaming_download_is_final(self):
        raised = self._install(held=[400], mirrors=(1, ["error: no such "
                                                        "package"]))
        self.assertEqual(self.steps, ["fast", *_MIRRORS])
        self.assertIsInstance(raised, xodus.XodusError)

    def test_the_part_stands_in_for_a_size_no_mirror_gives(self):
        # The next click, with the servers still slow to answer: without a
        # size the streaming download took over and the part was deleted.
        self._install(held=[600, 600])
        self.steps.clear()
        self.assertIsNone(self._install(size=0))
        self.assertEqual(self.steps, ["fast", "unpack"])
        self.assertEqual(self.options[-1][1]["expected_size"], self.SIZE)

    def test_the_fast_download_is_given_the_spare_mirrors(self):
        self._install()
        urls, options = self.options[0]
        self.assertEqual(urls, _MIRRORS)
        self.assertEqual(options["spares"], _SPARES)

    def test_a_streaming_download_gone_silent_asks_the_spares(self):
        # No room for a copy of the package, or an update: no fast download.
        with mock.patch.dict(os.environ, {"BOL_NO_FAST_DOWNLOAD": "1"}):
            raised = self._install()
        self.assertEqual(self.steps, [*_MIRRORS, *_SPARES])
        self.assertIn("Nothing came from any of Microsoft's download servers",
                      str(raised))

    def test_only_microsoft_s_asset_hosts_have_spares(self):
        self.assertEqual(xodus._spare_mirrors(_MIRRORS), _SPARES)
        self.assertEqual(xodus._spare_mirrors([*_MIRRORS, _SPARES[0]]),
                         _SPARES[1:])
        for other in ("9NBLGGH2JHXJ", "http://assets1.xboxlive.cn/p.msixvc",
                      "http://assets1.xboxlive.com/p.xvc",
                      "http://assets1.xboxlive.com:81/p.msixvc"):
            self.assertEqual(xodus._spare_mirrors([other]), [], other)


if __name__ == "__main__":
    unittest.main()
