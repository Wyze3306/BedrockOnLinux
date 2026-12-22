"""Settings ▸ Advanced ▸ Game engine: Automatic, or a published revision the
player chooses instead of the pinned one (bol.engine_arch.chosen_rev)."""
# SPDX-License-Identifier: MIT

import contextlib
import io
import json
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from bol import cli, config, engine_arch, prefix, winegdk

PINNED = config.WINEGDK_BUILD_REV


class ChosenRevisionTests(unittest.TestCase):
    def test_automatic_is_the_default(self):
        self.assertIsNone(engine_arch.chosen_rev({}, environ={}))

    def test_the_setting_names_the_revision(self):
        self.assertEqual(
            engine_arch.chosen_rev({"engine_rev": "wow64-archs-native99"},
                                   environ={}),
            "wow64-archs-native99")

    def test_the_environment_overrides_the_setting_for_one_run(self):
        self.assertEqual(
            engine_arch.chosen_rev(
                {"engine_rev": "wow64-archs-native99"},
                environ={"BOL_ENGINE_REV": "wow64-archs-native98"}),
            "wow64-archs-native98")

    def test_choosing_the_pinned_revision_is_automatic(self):
        self.assertIsNone(engine_arch.chosen_rev({"engine_rev": PINNED},
                                                 environ={}))

    def test_a_revision_that_could_leave_its_url_or_folder_is_ignored(self):
        for bad in ("../native5", "a/b", "native 5", "", "-x", None, 5,
                    "x" * 81):
            with self.subTest(value=bad):
                self.assertIsNone(engine_arch.valid_rev(bad))
                self.assertIsNone(engine_arch.chosen_rev(
                    {"engine_rev": bad}, environ={}))

    def test_a_chosen_engine_is_not_reviewed(self):
        out = Path("/nowhere/GDK-Proton-xuser")
        chosen = engine_arch.x86_engine(
            PINNED, "a" * 64, out,
            settings={"engine_rev": "wow64-archs-native99"}, environ={})
        self.assertEqual(chosen.build_rev, "wow64-archs-native99")
        self.assertFalse(chosen.reviewed)
        self.assertEqual(chosen.archive_sha256, "")
        self.assertEqual(chosen.out, out)
        self.assertEqual(chosen.asset,
                         "GDK-Proton-xuser-wow64-archs-native99.tar.gz")
        pinned = engine_arch.x86_engine(PINNED, "a" * 64, out, settings={},
                                        environ={})
        self.assertTrue(pinned.reviewed)
        self.assertEqual(pinned.archive_sha256, "a" * 64)

    def test_doctor_says_which_one_was_chosen(self):
        text = engine_arch.summary({"engine_rev": "wow64-archs-native99"},
                                   environ={})
        self.assertIn("wow64-archs-native99", text)
        self.assertIn(PINNED, text)


class OlderThanXboxSigninTests(unittest.TestCase):
    """#447: an engine chosen before native28 starts the game signed out.

    The Xbox Live session is Xodus's since 3.0.0, and only native28's XUser
    (patch 0021) signs the game in with it. A player who went back to
    native27 got the game to start and could not sign in, with nothing at
    launch saying why.
    """

    def test_which_engines_predate_the_sign_in(self):
        for rev, older in (("wow64-archs-native27", True),
                           ("wow64-archs-native9", True),
                           ("wow64-archs-native28", False),
                           ("wow64-archs-native31", False),
                           (PINNED, False),
                           ("arm64ec-native1", False),
                           ("", False), (None, False)):
            with self.subTest(rev=rev):
                self.assertEqual(engine_arch.predates_xbox_signin(rev),
                                 older)

    def _ensure(self, rev):
        engine = engine_arch.Engine(engine_arch.X86_64, rev, "",
                                    Path("/nowhere/GDK-Proton-xuser"),
                                    reviewed=False)
        with mock.patch.object(winegdk, "load_settings", return_value={}), \
                mock.patch.object(winegdk, "active_engine",
                                  return_value=engine), \
                mock.patch.object(winegdk, "_ensure_engine",
                                  return_value=Path("/nowhere")), \
                mock.patch.object(winegdk, "info"), \
                mock.patch.object(winegdk, "warn") as warned:
            winegdk.ensure_winegdk()
        return " ".join(str(call) for call in warned.call_args_list)

    def test_playing_on_an_older_one_says_the_game_stays_signed_out(self):
        said = self._ensure("wow64-archs-native27")
        self.assertIn("signed out", said)
        self.assertIn("wow64-archs-native28", said)
        self.assertIn("Automatic", said)

    def test_a_newer_chosen_one_says_nothing_of_it(self):
        self.assertNotIn("signed out", self._ensure("wow64-archs-native30"))


class InstalledTreeTests(unittest.TestCase):
    """The prefix is refreshed for the engine the tree is, whatever the
    setting says at that moment (a profile already playing, a chosen engine
    that gave way to the pinned one)."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.out = Path(self._td.name) / "GDK-Proton-xuser"
        self.out.mkdir()

    def _tree(self, rev):
        (self.out / "engine-manifest.json").write_text(
            json.dumps({"schema": 1, "build_rev": rev}), encoding="utf-8")

    def test_the_tree_names_its_revision(self):
        self._tree("wow64-archs-native99")
        eng = engine_arch.x86_engine_at(self.out, PINNED)
        self.assertEqual(eng.build_rev, "wow64-archs-native99")
        self.assertFalse(eng.reviewed)

    def test_the_pinned_tree_is_reviewed(self):
        self._tree(PINNED)
        with mock.patch.object(engine_arch, "chosen_rev",
                               return_value="wow64-archs-native99"):
            eng = engine_arch.x86_engine_at(self.out, PINNED)
        self.assertEqual(eng.build_rev, PINNED)
        self.assertTrue(eng.reviewed)

    def test_without_a_tree_the_setting_decides(self):
        with mock.patch("bol.util.load_settings",
                        return_value={"engine_rev": "wow64-archs-native99"}), \
                mock.patch.dict("os.environ", {"BOL_ENGINE_REV": ""}):
            eng = engine_arch.x86_engine_at(self.out, PINNED)
        self.assertEqual(eng.build_rev, "wow64-archs-native99")

    def test_prefix_refresh_follows_the_tree(self):
        self._tree("wow64-archs-native99")
        with mock.patch.object(prefix, "WINEGDK_OUT", self.out):
            eng = prefix.managed_engine(self.out)
        self.assertEqual(eng.build_rev, "wow64-archs-native99")
        self.assertFalse(eng.reviewed)


def _asset(name, date="2026-12-01T10:00:00Z"):
    return {"name": name, "created_at": date}


class PublishedEnginesTests(unittest.TestCase):
    def _list(self, releases):
        with mock.patch.object(winegdk, "gh_releases",
                               return_value=releases), \
                mock.patch.object(winegdk, "WINEGDK_BUILD_REV",
                                  "wow64-archs-native28"):
            return winegdk.published_engines()

    def test_store_and_old_releases_newest_first(self):
        releases = [
            {"tag_name": "files", "assets": [
                _asset("GDK-Proton-xuser-wow64-archs-native29.tar.gz"),
                _asset("GDK-Proton-xuser-wow64-archs-native29.tar.gz.sha256"),
                _asset("GDK-Proton-xuser-wow64-archs-native28.tar.gz"),
                _asset("GDK-Proton-xuser-wow64-archs-native28.tar.gz.sha256"),
                _asset("xodus-cli-p15.tar.gz"),
            ]},
            {"tag_name": "engine-wow64-archs-native9",
             "published_at": "2026-07-01T00:00:00Z", "assets": [
                 _asset("GDK-Proton-xuser-wow64-archs-native9.tar.gz",
                        "2026-07-01T00:00:00Z"),
                 _asset("GDK-Proton-xuser-wow64-archs-native9.tar.gz.sha256",
                        "2026-07-01T00:00:00Z"),
             ]},
            {"tag_name": "v3.0.0", "assets": [
                _asset("bedrock-on-linux-3.0.0.pyz")]},
        ]
        engines = self._list(releases)
        self.assertEqual([e["rev"] for e in engines],
                         ["wow64-archs-native29", "wow64-archs-native28",
                          "wow64-archs-native9"])
        self.assertEqual([e["newer"] for e in engines], [True, False, False])
        self.assertEqual([e["pinned"] for e in engines], [False, True, False])
        self.assertEqual(engines[2]["date"], "2026-07-01")

    def test_an_engine_without_its_checksum_is_not_offered(self):
        releases = [{"tag_name": "files", "assets": [
            _asset("GDK-Proton-xuser-wow64-archs-native30.tar.gz")]}]
        self.assertEqual(self._list(releases), [])

    def test_the_arm_engine_and_foreign_names_are_not_offered(self):
        releases = [
            {"tag_name": "files", "assets": [
                _asset("GDK-Proton-xuser-arm64ec-native1.tar.gz"),
                _asset("GDK-Proton-xuser-arm64ec-native1.tar.gz.sha256"),
                _asset("GDK-Proton-xuser-../evil.tar.gz"),
                _asset("GDK-Proton-xuser-../evil.tar.gz.sha256"),
            ]},
            # An engine archive attached to another engine's release.
            {"tag_name": "engine-wow64-archs-native5", "assets": [
                _asset("GDK-Proton-xuser-wow64-archs-native6.tar.gz"),
                _asset("GDK-Proton-xuser-wow64-archs-native6.tar.gz.sha256"),
            ]},
            {"tag_name": "engine-wow64-archs-native7", "draft": True,
             "assets": [
                 _asset("GDK-Proton-xuser-wow64-archs-native7.tar.gz"),
                 _asset("GDK-Proton-xuser-wow64-archs-native7.tar.gz.sha256"),
             ]},
        ]
        self.assertEqual(self._list(releases), [])


def _run(*argv):
    output = io.StringIO()
    with mock.patch.object(sys, "argv", ["bedrock-on-linux", *argv]), \
            contextlib.redirect_stdout(output):
        try:
            cli.main()
        except SystemExit as exited:
            return output.getvalue(), exited.code
    return output.getvalue(), None


class EngineCommandTests(unittest.TestCase):
    def setUp(self):
        self.settings = {}
        patches = [
            mock.patch("bol.util.load_settings",
                       side_effect=lambda: dict(self.settings)),
            mock.patch("bol.util.save_settings",
                       side_effect=self._save),
            mock.patch.dict("os.environ", {"BOL_ENGINE_REV": ""}),
            # The community engine's releases are tests/test_cachyos.py's.
            mock.patch("bol.cachyos.lookup", return_value=None),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def _save(self, settings):
        self.settings = dict(settings)

    def _published(self, *revs):
        engines = [{"rev": rev, "date": "2026-12-02", "pinned": rev == PINNED,
                    "newer": rev != PINNED} for rev in revs]
        patch = mock.patch.object(winegdk, "published_engines",
                                  return_value=engines)
        patch.start()
        self.addCleanup(patch.stop)

    def test_use_saves_the_choice_and_auto_removes_it(self):
        self._published("wow64-archs-native99", PINNED)
        _run("engine", "use", "wow64-archs-native99")
        self.assertEqual(self.settings.get("engine_rev"),
                         "wow64-archs-native99")
        said, _ = _run("engine")
        self.assertIn("wow64-archs-native99 (chosen", said)
        _run("engine", "use", "auto")
        self.assertNotIn("engine_rev", self.settings)
        said, _ = _run("engine")
        self.assertIn(f"Automatic ({PINNED})", said)

    def test_use_refuses_what_cannot_be_a_revision(self):
        with contextlib.redirect_stderr(io.StringIO()):
            _said, code = _run("engine", "use", "../native5")
        self.assertNotEqual(code, None)
        self.assertNotIn("engine_rev", self.settings)

    def test_use_refuses_an_engine_that_was_never_published(self):
        """A typo was saved all the same, and the next PLAY failed to
        download it, saying to check the network."""
        self._published("wow64-archs-native99", PINNED)
        with contextlib.redirect_stderr(io.StringIO()):
            said, code = _run("engine", "use", "wow64-archs-native98")
        self.assertNotEqual(code, None)
        self.assertNotIn("engine_rev", self.settings)
        self.assertIn("No published game engine is called "
                      "wow64-archs-native98", said)

    def test_use_offline_keeps_the_choice_and_says_it_was_not_checked(self):
        unreachable = urllib.error.URLError(
            OSError(101, "Network is unreachable"))
        with mock.patch.object(winegdk, "published_engines",
                               side_effect=unreachable):
            said, _code = _run("engine", "use", "wow64-archs-native99")
        self.assertEqual(self.settings.get("engine_rev"),
                         "wow64-archs-native99")
        self.assertIn("Could not check that wow64-archs-native99 is a "
                      "published game engine", said)

    def test_list_marks_the_recommended_and_the_chosen(self):
        self.settings = {"engine_rev": "wow64-archs-native99"}
        engines = [
            {"rev": "wow64-archs-native99", "date": "2026-12-02",
             "pinned": False, "newer": True},
            {"rev": PINNED, "date": "2026-11-19", "pinned": True,
             "newer": False},
        ]
        with mock.patch.object(winegdk, "published_engines",
                               return_value=engines):
            said, _ = _run("engine", "list")
        self.assertIn("wow64-archs-native99", said)
        self.assertIn("newer, not tested with this launcher, chosen", said)
        self.assertIn("recommended, what Automatic uses", said)

    def test_list_offline_says_so_rather_than_a_traceback(self):
        unreachable = urllib.error.URLError(
            OSError(101, "Network is unreachable"))
        with mock.patch.object(winegdk, "published_engines",
                               side_effect=unreachable):
            said, code = _run("engine", "list")
        self.assertEqual(code, 1)
        self.assertIn("Could not list the game engines", said)
        self.assertIn("Network is unreachable", said)


if __name__ == "__main__":
    unittest.main()
