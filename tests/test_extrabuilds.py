"""Builds the GdkLinks index does not list yet (#427): bol.extrabuilds."""
# SPDX-License-Identifier: MIT

import contextlib
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bol import cli, extrabuilds, xodus

RELEASE_ID = "7792d9ce-355a-493c-afbd-768f4a77c3b0"
PREVIEW_ID = "98bd2335-9b01-4e4c-bd05-ccc01614078b"
_PATH = (f"/8/19ef2a46-d048-420e-93f1-1d386d81c65d/{RELEASE_ID}/"
         "1.26.6601.0.2e8f9d04-0703-4a00-a3fd-2af9560248db/"
         "Microsoft.MinecraftUWP_1.26.6601.0_x64__8wekyb3d8bbwe.msixvc")
LINK = "http://assets1.xboxlive.com" + _PATH
MIRROR = "http://assets2.xboxlive.com" + _PATH
PREVIEW_LINK = (f"http://assets1.xboxlive.com/9/x/{PREVIEW_ID}/1.27.21.0.y/"
                "Microsoft.MinecraftWindowsBeta_1.27.21.0_x64__"
                "8wekyb3d8bbwe.msixvc")
GIB = 1 << 30

# The shape of a GetBasePackage answer -- the fields of xodus's
# PackageResponse model (crates/xodus/src/models/packagespc.rs) -- with the
# CDN location, package name and size of 1.26.65.1 as GdkLinks lists it and
# as assets1.xboxlive.com answers a HEAD for it. Not a captured response: the
# service answers only with an owning account's token, and none was used.
FIXTURE = Path(__file__).parent / "fixtures" / "getbasepackage-release.json"


class _Isolated(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.file = root / "extra-builds.json"
        for patch in (mock.patch.object(extrabuilds, "FILE", self.file),
                      mock.patch.object(extrabuilds, "PREAUTH_DIR",
                                        root / "preauth")):
            patch.start()
            self.addCleanup(patch.stop)

    def saved(self):
        return json.loads(self.file.read_text())


class VersionNumberTests(unittest.TestCase):
    def test_the_index_numbering_is_gdklinks_own(self):
        cases = {
            "Microsoft.MinecraftUWP_1.26.6501.0_x64__8wekyb3d8bbwe.msixvc":
                "1.26.65.1",
            "Microsoft.MinecraftWindowsBeta_1.27.20.0_x64__8wekyb3d8bbwe"
            ".msixvc": "1.27.0.20",
            "MICROSOFT.MINECRAFTUWP_1.26.2.0_x64__8wekyb3d8bbwe.msixvc":
                "1.26.0.2",
            "Microsoft.MinecraftUWP_1.21.12004.0_x64__8wekyb3d8bbwe.msixvc":
                "1.21.120.4",
        }
        for name, version in cases.items():
            self.assertEqual(extrabuilds.version_from_package_name(name),
                             version, name)

    def test_anything_else_has_no_number(self):
        for name in ("", "Minecraft.msixvc",
                     "Microsoft.MinecraftUWP_1.26.6501.0_arm64__8wekyb3d8bbwe"
                     ".msixvc",
                     "Microsoft.MinecraftUWP_1.26.6501.0_x64__8wekyb3d8bbwe"
                     ".appx"):
            self.assertIsNone(extrabuilds.version_from_package_name(name))


class LinkTests(unittest.TestCase):
    def test_a_cdn_link_names_its_edition_and_version(self):
        self.assertEqual(extrabuilds.check_link(LINK),
                         ("release", "1.26.66.1", LINK))
        self.assertEqual(extrabuilds.check_link(PREVIEW_LINK)[:2],
                         ("preview", "1.27.0.21"))

    def test_https_is_kept_as_the_plain_http_the_cdn_serves(self):
        self.assertEqual(
            extrabuilds.check_link(LINK.replace("http:", "https:", 1))[2],
            LINK)

    def test_only_a_bare_microsoft_package_location_is_accepted(self):
        refused = [
            "ftp://assets1.xboxlive.com" + _PATH,
            "file://" + _PATH,
            "http://example.com" + _PATH,
            "http://assets1.xboxlive.com.example.com" + _PATH,
            "http://evilxboxlive.com" + _PATH,
            "http://user:pw@assets1.xboxlive.com" + _PATH,
            "http://assets1.xboxlive.com:8080" + _PATH,
            LINK + "?redirect=http://example.com",
            LINK + "#x",
            LINK.replace(".msixvc", ".exe"),
            LINK.replace(RELEASE_ID, "00000000-0000-0000-0000-000000000000"),
            # a Preview package under Minecraft for Windows' content id
            LINK.replace("Microsoft.MinecraftUWP",
                         "Microsoft.MinecraftWindowsBeta"),
            LINK + " " + MIRROR,
            "",
        ]
        for link in refused:
            with self.assertRaises(extrabuilds.ExtraBuildError, msg=link):
                extrabuilds.check_link(link)

    def test_a_link_of_another_edition_is_refused_when_one_is_named(self):
        with self.assertRaises(extrabuilds.ExtraBuildError):
            extrabuilds.check_link(PREVIEW_LINK, "release")
        with self.assertRaises(extrabuilds.ExtraBuildError):
            extrabuilds.check_link(LINK, "dungeons")

    def test_every_link_the_index_holds_passes_with_its_own_number(self):
        # Entries copied from GdkLinks' urls.json on 2026-12-08.
        index = {
            "1.26.65.1": "http://assets2.xboxlive.com/8/19ef2a46-d048-420e-"
            "93f1-1d386d81c65d/7792d9ce-355a-493c-afbd-768f4a77c3b0/"
            "1.26.6501.0.2e8f9d04-0703-4a00-a3fd-2af9560248db/"
            "Microsoft.MinecraftUWP_1.26.6501.0_x64__8wekyb3d8bbwe.msixvc",
            "1.27.0.20": "http://assets1.xboxlive.com/9/cfa29851-e28a-47d2-"
            "a208-8faeee7bf583/98bd2335-9b01-4e4c-bd05-ccc01614078b/"
            "1.27.20.0.8b4108bb-d509-4581-bc76-dc5b348af82a/"
            "Microsoft.MinecraftWindowsBeta_1.27.20.0_x64__8wekyb3d8bbwe"
            ".msixvc",
            "1.21.120.4": "http://assets1.xboxlive.com/1/7d219e7c-a46e-4afc-"
            "8176-cec808fc1e1b/7792d9ce-355a-493c-afbd-768f4a77c3b0/"
            "1.21.12004.0.0ed99274-787a-4d02-8344-7c6bd1ef77c8/"
            "MICROSOFT.MINECRAFTUWP_1.21.12004.0_x64__8wekyb3d8bbwe.msixvc",
        }
        for version, link in index.items():
            _edition, found, url = extrabuilds.check_link(link)
            self.assertEqual((found, url), (version, link))

    def test_mirrors_of_one_build_go_together(self):
        build = extrabuilds.check_links(f"{LINK}\n{MIRROR}\n{LINK}\n")
        self.assertEqual(build, {"edition": "release",
                                 "version": "1.26.66.1",
                                 "urls": [LINK, MIRROR]})

    def test_links_of_different_builds_are_refused(self):
        with self.assertRaises(extrabuilds.ExtraBuildError):
            extrabuilds.check_links([LINK, PREVIEW_LINK])

    def test_nothing_or_too_much_is_refused(self):
        with self.assertRaises(extrabuilds.ExtraBuildError):
            extrabuilds.check_links("   ")
        many = [f"http://assets{n}.xboxlive.com{_PATH}" for n in range(9)]
        with self.assertRaises(extrabuilds.ExtraBuildError):
            extrabuilds.check_links(many)


class PackageCheckTests(unittest.TestCase):
    def test_mirrors_that_answer_with_the_same_package_are_kept(self):
        sizes = {LINK: 2 * GIB, MIRROR: 2 * GIB}
        self.assertEqual(extrabuilds.check_package([LINK, MIRROR],
                                                   head=sizes.__getitem__),
                         ([LINK, MIRROR], 2 * GIB))

    def test_a_mirror_that_does_not_answer_is_left_out(self):
        def head(url):
            if url == MIRROR:
                raise OSError("timed out")
            return 2 * GIB
        self.assertEqual(extrabuilds.check_package([LINK, MIRROR], head=head),
                         ([LINK], 2 * GIB))

    def test_no_answer_too_small_or_different_sizes_are_refused(self):
        def nothing(_url):
            raise OSError("HTTP 404")
        for head in (nothing, lambda _u: 4096,
                     {LINK: 2 * GIB, MIRROR: GIB}.__getitem__):
            with self.assertRaises(extrabuilds.ExtraBuildError):
                extrabuilds.check_package([LINK, MIRROR], head=head)


    def test_an_offline_computer_is_told_so_in_plain_words(self):
        """Offline, Add said "Microsoft's package server did not answer
        that link (<urlopen error [Errno -3] Temporary failure in name
        resolution>). Check the link and the connection."."""
        import socket  # noqa: PLC0415
        import urllib.error  # noqa: PLC0415

        def offline(_url):
            raise urllib.error.URLError(socket.gaierror(
                -3, "Temporary failure in name resolution"))

        with self.assertRaises(extrabuilds.ExtraBuildError) as caught:
            extrabuilds.check_package([LINK], head=offline)
        self.assertEqual(str(caught.exception),
                         "Microsoft's package server did not answer that "
                         "link. assets1.xboxlive.com could not be found, so "
                         "this computer looks offline.")


class LocalCatalogueTests(_Isolated):
    def test_an_added_build_is_kept_and_listed_until_the_index_has_it(self):
        build = extrabuilds.add_build(LINK, index_versions={"1.26.65.1"},
                                      head=lambda _u: 2 * GIB)
        self.assertEqual((build["edition"], build["version"]),
                         ("release", "1.26.66.1"))
        index = [{"version": "1.26.65.1", "urls": ["x"]}]
        merged = extrabuilds.merge("release", index, lookup=False)
        self.assertEqual(merged[-1], {"version": "1.26.66.1",
                                      "urls": [LINK], "source": "added"})
        # GdkLinks catches up: its own entry is the one, the local one goes.
        index.append({"version": "1.26.66.1", "urls": [MIRROR]})
        merged = extrabuilds.merge("release", index, lookup=False)
        self.assertEqual([b.get("source") for b in merged], [None, None])
        self.assertEqual(merged[1]["urls"], [MIRROR])
        self.assertEqual(self.saved()["builds"]["release"], {})

    def test_an_index_that_failed_to_load_drops_nothing(self):
        extrabuilds.add_build(LINK, index_versions=(), head=lambda _u: 2 * GIB)
        merged = extrabuilds.merge("release", [], index_ok=False,
                                   lookup=False)
        self.assertEqual([b["version"] for b in merged], ["1.26.66.1"])
        self.assertIn("1.26.66.1", self.saved()["builds"]["release"])

    def test_a_build_the_index_already_lists_is_not_added(self):
        with self.assertRaises(extrabuilds.ExtraBuildError):
            extrabuilds.add_build(LINK, index_versions={"1.26.66.1"},
                                  head=lambda _u: 2 * GIB)
        self.assertFalse(self.file.exists())

    def test_each_edition_keeps_its_own_builds(self):
        extrabuilds.add_build(PREVIEW_LINK, index_versions=(),
                              head=lambda _u: 2 * GIB)
        self.assertEqual(extrabuilds.merge("release", [], lookup=False), [])
        self.assertEqual(
            [b["version"] for b in extrabuilds.merge("preview", [],
                                                     lookup=False)],
            ["1.27.0.21"])

    def test_a_forgotten_build_leaves_the_list(self):
        extrabuilds.add_build(LINK, index_versions=(), head=lambda _u: 2 * GIB)
        self.assertTrue(extrabuilds.forget_build("release", "1.26.66.1"))
        self.assertFalse(extrabuilds.forget_build("release", "1.26.66.1"))
        self.assertEqual(extrabuilds.merge("release", [], lookup=False), [])

    def test_a_damaged_file_is_an_empty_one(self):
        self.file.write_text('{"builds": {"release": {"1.2.3.4": '
                             '{"urls": "not a list", "source": "added"}, '
                             '"1.2.3.5": {"urls": ["http://x"], '
                             '"source": "elsewhere"}}, "dungeons": {}}}')
        self.assertEqual(extrabuilds.load()["builds"], {"release": {}})
        self.file.write_text(json.dumps({"builds": {"release": {
            "1.26.66.1": {"urls": ["http://example.com" + _PATH, LINK],
                          "source": "added"},
            "1.26.99.1": {"urls": [LINK], "source": "added"},
            "1.27.0.21": {"urls": [PREVIEW_LINK], "source": "added"}}}}))
        self.assertEqual(extrabuilds.load()["builds"], {"release": {
            "1.26.66.1": {"urls": [LINK], "source": "added"}}})
        self.file.write_text("not json")
        self.assertEqual(extrabuilds.merge("release", [], lookup=False), [])


class StoreLookupTests(_Isolated):
    TOKEN = {"token": "t", "uhs": "u", "expiry_epoch": None}

    def answer(self):
        return json.loads(FIXTURE.read_text())

    def test_the_store_answer_is_read_as_gdklinks_reads_it(self):
        build = extrabuilds.parse_base_package(xodus.edition("release"),
                                               self.answer())
        self.assertEqual(build["version"], "1.26.65.1")
        # The .phf beside the package and the root off xboxlive.com are
        # not taken.
        self.assertEqual(build["urls"], [
            "http://assets1.xboxlive.com" + self.answer()["PackageFiles"][1]
            ["RelativeUrl"],
            "http://assets2.xboxlive.com" + self.answer()["PackageFiles"][1]
            ["RelativeUrl"]])
        self.assertEqual(build["size"], 2087256064)

    def test_another_edition_or_no_package_is_no_build(self):
        self.assertIsNone(extrabuilds.parse_base_package(
            xodus.edition("preview"), self.answer()))
        self.assertIsNone(extrabuilds.parse_base_package(
            xodus.edition("release"), {"PackageFound": False}))
        self.assertIsNone(extrabuilds.parse_base_package(
            xodus.edition("release"), "nope"))

    def test_the_request_is_the_one_gdklinks_makes(self):
        seen = {}

        class Response(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

        def urlopen(request, timeout):
            seen.update(url=request.full_url,
                        headers=dict(request.header_items()))
            return Response(b"{}")
        with mock.patch.object(extrabuilds.urllib.request, "urlopen",
                               urlopen):
            extrabuilds._get_base_package(RELEASE_ID, self.TOKEN, 5)
        self.assertEqual(seen["url"], "https://packagespc.xboxlive.com/"
                         f"GetBasePackage/{RELEASE_ID}")
        self.assertEqual(seen["headers"]["Authorization"], "XBL3.0 x=u;t")

    def test_the_build_the_store_serves_is_listed_beside_the_index(self):
        fetch = mock.Mock(return_value=self.answer())
        build = extrabuilds.store_lookup(
            "release", mint=lambda _t: self.TOKEN, fetch=fetch)
        self.assertEqual(build["version"], "1.26.65.1")
        fetch.assert_called_once_with(RELEASE_ID, self.TOKEN, 10)
        merged = extrabuilds.merge(
            "release", [{"version": "1.26.63.1", "urls": ["x"]}],
            lookup=False)
        self.assertEqual(merged[-1]["source"], "store")
        self.assertEqual(merged[-1]["version"], "1.26.65.1")

    def test_the_store_is_asked_at_most_every_few_hours(self):
        fetch = mock.Mock(return_value=self.answer())
        mint = mock.Mock(return_value=self.TOKEN)
        extrabuilds.store_lookup("release", mint=mint, fetch=fetch)
        self.assertIsNone(extrabuilds.store_lookup("release", mint=mint,
                                                   fetch=fetch))
        self.assertEqual(fetch.call_count, 1)
        extrabuilds.store_lookup("release", mint=mint, fetch=fetch,
                                 force=True)
        self.assertEqual(fetch.call_count, 2)
        data = self.saved()
        data["store_checked"]["release"] = time.time() - \
            extrabuilds.STORE_TTL - 1
        self.file.write_text(json.dumps(data))
        extrabuilds.store_lookup("release", mint=mint, fetch=fetch)
        self.assertEqual(fetch.call_count, 3)

    def test_no_token_or_no_answer_is_no_build_and_no_error(self):
        fetch = mock.Mock(side_effect=OSError("HTTP 401"))
        self.assertIsNone(extrabuilds.store_lookup(
            "release", mint=lambda _t: None, fetch=fetch, force=True))
        fetch.assert_not_called()
        self.assertIsNone(extrabuilds.store_lookup(
            "release", mint=lambda _t: self.TOKEN, fetch=fetch, force=True))
        self.assertEqual(self.saved()["builds"], {})

    def test_without_an_xbox_live_sign_in_nothing_is_asked(self):
        with mock.patch.object(extrabuilds, "_mint_token") as mint:
            self.assertIsNone(extrabuilds.store_lookup("release",
                                                       force=True))
        mint.assert_not_called()
        self.assertFalse(self.file.exists())

    def test_a_title_only_the_store_serves_is_not_looked_up(self):
        mint = mock.Mock()
        self.assertIsNone(extrabuilds.store_lookup("dungeons", mint=mint))
        mint.assert_not_called()


class CatalogueTests(_Isolated):
    INDEX = {"release": {"1.26.63.1": [
        f"http://assets1.xboxlive.com/1/a/{RELEASE_ID}/1.26.6301.0.b/"
        "Microsoft.MinecraftUWP_1.26.6301.0_x64__8wekyb3d8bbwe.msixvc"]},
        "preview": {}}

    def test_the_version_list_has_the_store_build_on_top(self):
        def lookup(edition_id, force=False):
            if edition_id == "release":
                extrabuilds._store("release", "1.26.66.1", [LINK], "store")
        with mock.patch.object(xodus, "_fetch_with_fallback",
                               return_value=self.INDEX), \
                mock.patch.object(extrabuilds, "store_lookup",
                                  side_effect=lookup) as asked:
            builds = xodus.version_catalogue("release", ignore_cache=True)
        asked.assert_called_once_with("release", force=True)
        self.assertEqual([(b["version"], b.get("source")) for b in builds],
                         [("1.26.66.1", "store"), ("1.26.63.1", None)])

    def test_an_unreachable_index_still_lists_the_builds_kept_here(self):
        extrabuilds._store("release", "1.26.66.1", [LINK], "added")
        with mock.patch.object(xodus, "_fetch_with_fallback",
                               side_effect=OSError("reset by peer")), \
                mock.patch.object(extrabuilds, "store_lookup"):
            builds = xodus.version_catalogue("release")
            self.assertEqual([b["version"] for b in builds], ["1.26.66.1"])
            with self.assertRaises(xodus.XodusError):
                xodus.version_catalogue("preview")


class CliTests(_Isolated):
    def run_cli(self, *args):
        output = io.StringIO()
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", *args]), \
                contextlib.redirect_stdout(output), \
                contextlib.redirect_stderr(output):
            try:
                cli.main()
                code = 0
            except SystemExit as exited:
                code = exited.code
        return code, output.getvalue()

    def test_versions_add_keeps_the_build(self):
        with mock.patch.object(extrabuilds, "_head_size",
                               return_value=2 * GIB), \
                mock.patch.object(extrabuilds, "_index_versions",
                                  return_value=set()):
            code, out = self.run_cli("versions", "--add", LINK, MIRROR)
        self.assertEqual(code, 0, out)
        self.assertIn("1.26.66.1", out)
        self.assertEqual(self.saved()["builds"]["release"]["1.26.66.1"]
                         ["urls"], [LINK, MIRROR])

    def test_versions_add_refuses_a_link_off_microsoft(self):
        code, out = self.run_cli("versions", "--add",
                                 "http://example.com" + _PATH)
        self.assertEqual(code, 1)
        self.assertIn("xboxlive.com", out)
        self.assertFalse(self.file.exists())

    def test_versions_forget(self):
        extrabuilds._store("release", "1.26.66.1", [LINK], "added")
        code, out = self.run_cli("versions", "--forget", "1.26.66.1")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.saved()["builds"]["release"], {})
        code, _out = self.run_cli("versions", "--forget", "1.26.66.1")
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
