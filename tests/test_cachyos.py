"""GDK-Proton-CachyOS as the game engine (bol.cachyos, #532)."""
# SPDX-License-Identifier: MIT

import contextlib
import hashlib
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from bol import (
    cachyos,
    cli,
    config,
    engine_arch,
    games,
    gamesetup,
    hostarch,
    inject,
    launch,
    netpolicy,
    prefix,
    proton,
    report,
    winegdk,
    winehelper,
)
from bol.log import BolError
from tests.test_launch import ReadyLaunchHarness

PINNED = config.WINEGDK_BUILD_REV
OLD = "GDK-Proton-cachyos-11.0-20261204-slr-22"
NEW = "GDK-Proton-cachyos-11.0-20261204-slr-23"
# Both releases carry assets of these names, over different bytes.
ASSET = "GDK-Proton-cachyos-11.0-20261204-slr-x86_64.tar.gz"
ASSET_V3 = "GDK-Proton-cachyos-11.0-20261204-slr-x86_64_v3.tar.gz"
ROOT = "GDK-Proton-cachyos-11.0-20261204-slr"
OFFLINE = urllib.error.URLError(OSError(101, "Network is unreachable"))

V3_CPU = ("processor\t: 0\nvendor_id\t: AuthenticAMD\n"
          "flags\t\t: fpu sse sse2 pni ssse3 fma cx16 sse4_1 sse4_2 movbe "
          "popcnt xsave avx f16c lahf_lm abm bmi1 avx2 bmi2\n\n")
V2_CPU = V3_CPU.replace(" avx2", "")

TOOLMANIFEST = ('"manifest"\n{\n  "version" "2"\n'
                '  "commandline" "/proton %verb%"\n'
                '  "require_tool_appid" "4183110"\n}\n')


def asset(name, payload=b"", **fields):
    return {"name": name, "state": "uploaded",
            "digest": "sha256:" + hashlib.sha256(payload).hexdigest(),
            **fields}


def release(tag, *assets, date="2026-12-21T16:12:00Z", **fields):
    return {"tag_name": tag, "published_at": date, "draft": False,
            "prerelease": False, "assets": list(assets), **fields}


def engine_archive(marker="one", root=ROOT, manifest=TOOLMANIFEST, drop=(),
                   extra=(), loader=b"\x7fELF GLIBC_2.17\0"):
    """The bytes of a release's archive, with only what the launcher looks
    at: ``marker`` makes two of them differ."""
    files = {
        "proton": f"#!/usr/bin/env python3\n# {marker}\n".encode(),
        "toolmanifest.vdf": manifest.encode(),
        "version": b"1797453517 cachyos-11.0-20261204-slr\n",
        "files/bin/wine": b"\x7fELF GLIBC_2.34\0",
        "files/bin/wineserver": b"\x7fELF GLIBC_2.2.5\0GLIBC_2.38\0",
        "files/lib/wine/x86_64-unix/ntdll.so": loader,
        "files/lib/wine/x86_64-windows/ntdll.dll": b"MZ ntdll",
        "files/lib/wine/x86_64-windows/user32.dll": b"MZ user32",
        "files/lib/wine/x86_64-windows/xgameruntime.dll": b"MZ xgameruntime",
        "files/lib/wine/dxvk/version":
            b" 882df4655e72 dxvk (v3.2.1-9-g882df46)\n",
        "files/lib/wine/vkd3d-proton/version":
            b" 91320c71a02f vkd3d-proton (vkd3d-1.1-5800-g91320c7)\n",
    }
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        for name, payload in files.items():
            if name in drop:
                continue
            member = tarfile.TarInfo(f"{root}/{name}")
            member.size = len(payload)
            member.mode = 0o755
            archive.addfile(member, io.BytesIO(payload))
        link = tarfile.TarInfo(f"{root}/files/share/default_pfx/user32.dll")
        link.type = tarfile.SYMTYPE
        link.linkname = "../../lib/wine/x86_64-windows/user32.dll"
        archive.addfile(link)
        for member in extra:
            archive.addfile(member)
    return stream.getvalue()


class CpuTests(unittest.TestCase):
    def _v3(self, text):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "cpuinfo"
            path.write_text(text)
            return cachyos.cpu_is_v3(path)

    def test_a_processor_with_every_v3_instruction(self):
        self.assertTrue(self._v3(V3_CPU * 2))

    def test_one_missing_instruction_is_enough_to_refuse_it(self):
        self.assertFalse(self._v3(V2_CPU))
        self.assertFalse(self._v3(V3_CPU + V2_CPU))

    def test_a_system_that_does_not_say(self):
        self.assertFalse(self._v3("processor\t: 0\n"))
        self.assertFalse(cachyos.cpu_is_v3("/nowhere/cpuinfo"))


class ReleaseTests(unittest.TestCase):
    def test_the_newest_stable_release_and_the_processors_archive(self):
        releases = [release(OLD, asset(ASSET), asset(ASSET_V3),
                            date="2026-12-16T21:00:00Z"),
                    release(NEW, asset(ASSET, b"n"), asset(ASSET_V3, b"3"))]
        found = cachyos.newest(releases, v3=False)
        self.assertEqual((found.tag, found.arch, found.date),
                         (NEW, "x86_64", "2026-12-21"))
        self.assertEqual(found.digest, hashlib.sha256(b"n").hexdigest())
        self.assertEqual(
            found.url, "https://github.com/AsakiYuki/GDK-Proton-CachyOS/"
                       f"releases/download/{NEW}/{ASSET}")
        self.assertEqual(cachyos.newest(releases, v3=True).asset, ASSET_V3)

    def test_the_plain_archive_when_a_release_has_no_v3_one(self):
        found = cachyos.newest([release(NEW, asset(ASSET))], v3=True)
        self.assertEqual(found.arch, "x86_64")

    def test_what_is_not_a_release_to_play_with_is_passed_over(self):
        good = release(OLD, asset(ASSET), date="2026-10-20T10:00:00Z")
        unchecked = asset(ASSET, digest=None)
        for name, other in {
                "draft": release(NEW, asset(ASSET), draft=True),
                "prerelease": release(NEW, asset(ASSET), prerelease=True),
                "no checksum": release(NEW, unchecked),
                "still uploading": release(
                    NEW, asset(ASSET, state="starter")),
                "another tag": release("winegdk-dlls-1", asset(ASSET)),
                "a tag that leaves its url": release(
                    "GDK-Proton-cachyos-1/../../x", asset(ASSET)),
                "a name that leaves its folder": release(
                    NEW, asset("GDK-Proton-cachyos-../x-x86_64.tar.gz")),
                "not a release": "nothing"}.items():
            with self.subTest(name):
                self.assertEqual(
                    cachyos.newest([other, good], v3=False).tag, OLD)
        self.assertIsNone(cachyos.newest([], v3=False))

    def test_two_releases_of_one_version_are_two_engines(self):
        # -22 and -23 carry the same asset names over different bytes: an
        # archive of one in the cache must never pass for the other's.
        old, new = (cachyos.newest([release(tag, asset(ASSET))], v3=False)
                    for tag in (OLD, NEW))
        self.assertEqual(old.asset, new.asset)
        self.assertNotEqual(old.rev, new.rev)
        self.assertNotEqual(old.archive, new.archive)


class InstallHarness(unittest.TestCase):
    """A data folder of its own, GitHub played by a dictionary."""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.base = Path(td.name)
        self.proton_dir = self.base / "proton"
        self.cache = self.base / "cache"
        self.out = self.proton_dir / "GDK-Proton-cachyos"
        self.pinned_out = self.proton_dir / "GDK-Proton-xuser"
        self.proton_dir.mkdir()
        self.cache.mkdir()
        self.settings = {"engine_rev": "cachyos", "proton_source": "winegdk",
                         "proton": str(self.pinned_out)}
        self.releases = []
        self.served = {}        # url -> bytes, or what fetching it raises
        self.fetched = []
        self.asked = []
        self.v3 = False
        self.updates = True
        for target, name, value in (
                (cachyos, "PROTON_DIR", self.proton_dir),
                (cachyos, "CACHE", self.cache),
                (cachyos, "OUT", self.out),
                (winegdk, "PROTON_DIR", self.proton_dir),
                (winegdk, "CACHE", self.cache),
                (winegdk, "WINEGDK_OUT", self.pinned_out),
                (prefix, "WINEGDK_OUT", self.pinned_out),
                (config, "WINEGDK_OUT", self.pinned_out),
                (cachyos, "gh_releases", self._gh_releases),
                (cachyos, "cached_releases", lambda *_a: self.releases),
                (cachyos, "download", self._download),
                (cachyos, "cpu_is_v3", lambda: self.v3),
                (cachyos, "load_settings", lambda: dict(self.settings)),
                (winegdk, "load_settings", lambda: dict(self.settings)),
                (winegdk, "save_settings", self._save),
                (winegdk, "patch_proton", mock.Mock()),
                (hostarch, "machine", lambda: "x86_64"),
                (netpolicy, "background_allowed", lambda *_a: self.updates)):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.said = []
        for target, name in ((cachyos, "warn"), (winegdk, "warn"),
                             (cachyos, "info"), (winegdk, "info"),
                             (cachyos, "ok"), (gamesetup, "warn")):
            patch = mock.patch.object(target, name, self.said.append)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.dict(os.environ, {"BOL_ENGINE_REV": ""})
        patch.start()
        self.addCleanup(patch.stop)

    def _save(self, settings):
        self.settings = dict(settings)

    def _gh_releases(self, repo, per_page=100, ignore_cache=False):
        self.asked.append(ignore_cache)
        if isinstance(self.releases, Exception):
            raise self.releases
        return self.releases

    def _download(self, url, dest, label=None, progress=None, **_kwargs):
        self.fetched.append(url)
        payload = self.served.get(url, OFFLINE)
        if isinstance(payload, Exception):
            raise payload
        Path(dest).write_bytes(payload)

    def _publish(self, tag, payload, name=ASSET, digest=None, sidecar=None,
                 date="2026-12-21T16:12:00Z"):
        found = asset(name, payload)
        if digest is not None:
            found["digest"] = digest
        assets = [found]
        url = (f"https://github.com/{cachyos.REPO}/releases/download/{tag}/"
               f"{name}")
        self.served[url] = payload
        if sidecar is not None:
            assets.append(asset(name + ".sha256"))
            self.served[url + ".sha256"] = sidecar
        self.releases = [release(tag, *assets, date=date)] + (
            self.releases if isinstance(self.releases, list) else [])
        return url

    def _install(self, tag=NEW, marker="one", **publish):
        url = self._publish(tag, engine_archive(marker), **publish)
        path, why = cachyos.ensure()
        self.assertEqual((path, why), (self.out, None))
        self.fetched.clear()
        self.asked.clear()
        self.said.clear()
        return url

    def _marker(self):
        return (self.out / "proton").read_text().splitlines()[1][2:]

    def _everything_said(self):
        return "\n".join(map(str, self.said))


class InstallTests(InstallHarness):
    def test_it_is_downloaded_checked_and_wired(self):
        url = self._publish(NEW, engine_archive())
        self.assertEqual(cachyos.ensure(), (self.out, None))
        self.assertEqual(self.fetched, [url])
        have = cachyos.validate(self.out)
        self.assertEqual(have.rev, NEW + "-x86_64")
        self.assertEqual(have.glibc, (2, 38))
        self.assertEqual(self.settings["proton"], str(self.out))
        self.assertEqual(self.settings["proton_source"], "winegdk")
        winegdk.patch_proton.assert_called_once_with(self.out, strict=False)
        self.assertEqual(cachyos.components(self.out), {
            "dxvk": "v3.2.1-9-g882df46",
            "vkd3d-proton": "vkd3d-1.1-5800-g91320c7"})
        # Unpacked, the archive would only take 600 MB more.
        self.assertEqual(list(self.cache.iterdir()), [])
        self.assertIn("community build", self._everything_said())

    def test_the_next_launch_downloads_nothing(self):
        self._install()
        self.assertEqual(cachyos.ensure(), (self.out, None))
        self.assertEqual(self.fetched, [])

    def test_the_v3_archive_only_where_the_processor_runs_it(self):
        self._publish(NEW, engine_archive("v3"), name=ASSET_V3)
        plain = asset(ASSET, engine_archive("plain"))
        self.releases[0]["assets"].append(plain)
        self.served[f"https://github.com/{cachyos.REPO}/releases/download/"
                    f"{NEW}/{ASSET}"] = engine_archive("plain")
        self.v3 = True
        cachyos.ensure()
        self.assertEqual(self._marker(), "v3")
        # The data folder is taken to an older computer: with no network, its
        # Wine would only crash there.
        self.v3 = False
        releases, self.releases = self.releases, OFFLINE
        self.assertIsNone(cachyos.ensure()[0])
        self.releases = releases
        cachyos.ensure()
        self.assertEqual(self._marker(), "plain")
        self.assertEqual(cachyos.installed().arch, "x86_64")

    def test_a_file_that_is_not_the_published_one_is_refused(self):
        self._install(OLD, date="2026-12-16T21:00:00Z")
        url = self._publish(NEW, engine_archive("new"))
        self.served[url] = engine_archive("tampered")
        self.assertEqual(cachyos.ensure(), (self.out, None))
        self.assertEqual(self._marker(), "one")
        self.assertEqual(list(self.cache.glob("*.tar.gz*")), [])
        said = self._everything_said()
        self.assertIn("SHA-256 mismatch", said)
        self.assertIn(f"Playing with {OLD}-x86_64", said)

    def test_the_releases_checksum_file_and_github_have_to_agree(self):
        payload = engine_archive()
        good = hashlib.sha256(payload).hexdigest()
        url = self._publish(NEW, payload,
                            sidecar=f"{'0' * 64}  {ASSET}\n".encode())
        path, why = cachyos.ensure()
        self.assertIsNone(path)
        self.assertIn("do not agree", why)
        self.assertNotIn(url, self.fetched)
        self.served[url + ".sha256"] = f"{good}  {ASSET}\n".encode()
        self.assertEqual(cachyos.ensure(), (self.out, None))

    def test_either_of_the_two_checksums_is_enough(self):
        payload = engine_archive()
        good = hashlib.sha256(payload).hexdigest()
        url = self._publish(NEW, payload, digest="",
                            sidecar=f"{good}  {ASSET}\n".encode())
        self.assertEqual(cachyos.ensure(), (self.out, None))
        # The file cannot be fetched, and GitHub gives the digest.
        self.releases[0]["assets"][0] = asset(ASSET, payload)
        self.served[url + ".sha256"] = OFFLINE
        self.assertEqual(cachyos.ensure(force=True), (self.out, None))
        # It cannot be fetched, and there is no other: nothing is unpacked.
        self.releases[0]["assets"][0]["digest"] = None
        self.fetched.clear()
        self.assertEqual(cachyos.ensure(force=True), (self.out, None))
        self.assertNotIn(url, self.fetched)
        self.assertIn("could not be installed", self._everything_said())

    def test_nothing_an_archive_holds_lands_outside_its_folder(self):
        link = tarfile.TarInfo(f"{ROOT}/files/out")
        link.type = tarfile.SYMTYPE
        link.linkname = "../../../../outside"
        above = tarfile.TarInfo("../outside")
        for member in (link, above):
            with self.subTest(member.name):
                self.releases = []
                cachyos._refusal_path().unlink(missing_ok=True)
                self._publish(NEW, engine_archive(extra=[member]))
                path, why = cachyos.ensure()
                self.assertIsNone(path)
                self.assertIn("unsafe", why)
                self.assertFalse(self.out.exists())
                self.assertEqual(sorted(p.name for p in self.base.iterdir()),
                                 ["cache", "proton"])
                self.assertEqual([p for p in self.proton_dir.iterdir()
                                  if p.is_dir()], [])

    def test_a_release_it_cannot_play_with_is_not_downloaded_twice(self):
        for name, payload in {
                "another container": engine_archive(
                    manifest=TOOLMANIFEST.replace("4183110", "9999999")),
                "no runtime for the game": engine_archive(
                    drop=("files/lib/wine/x86_64-windows/"
                          "xgameruntime.dll",))}.items():
            with self.subTest(name):
                self.releases = []
                url = self._publish(NEW, payload)
                self.assertIsNone(cachyos.ensure()[0])
                self.assertEqual(self.fetched, [url])
                path, why = cachyos.ensure()
                self.assertIsNone(path)
                self.assertIn("cannot play with that release", why)
                self.assertEqual(self.fetched, [url])
                # A launcher made since then tries it again.
                with mock.patch.object(cachyos, "VERSION", "99.0.0"):
                    cachyos.ensure()
                self.assertEqual(self.fetched, [url, url])
                self.fetched.clear()

    def test_a_damaged_copy_is_installed_again(self):
        self._install()
        damaged = self.out / "files/lib/wine/x86_64-windows/ntdll.dll"
        damaged.write_bytes(b"")
        self.assertEqual(cachyos.ensure(), (self.out, None))
        self.assertEqual(damaged.read_bytes(), b"MZ ntdll")
        self.assertIn("ntdll.dll is damaged", self._everything_said())

    def test_what_the_launcher_and_proton_add_is_no_damage(self):
        self._install()
        ntdll = self.out / "files/lib/wine/x86_64-windows/ntdll.dll"
        ntdll.with_name("ntdll.dll.bol-orig").write_bytes(ntdll.read_bytes())
        ntdll.write_bytes(b"MZ patch")
        cachyos.ensure()
        self.assertEqual(ntdll.read_bytes(), b"MZ patch")
        self.assertEqual(self.fetched, [])

    def test_a_launcher_killed_between_two_renames_keeps_the_old_copy(self):
        self._install()
        self.out.rename(self.proton_dir / ".GDK-Proton-cachyos.rollback")
        self.releases = OFFLINE
        self.assertEqual(cachyos.ensure(), (self.out, None))
        self.assertEqual(self._marker(), "one")


class UpdateTests(InstallHarness):
    def test_a_new_release_replaces_the_old_one(self):
        self._install(OLD, date="2026-12-16T21:00:00Z")
        # Same asset name, same version file, other bytes.
        self._publish(NEW, engine_archive("two"))
        self.assertEqual(cachyos.ensure(), (self.out, None))
        self.assertEqual(self._marker(), "two")
        self.assertEqual(cachyos.installed().release, NEW)

    def test_offline_it_plays_with_the_copy_it_has(self):
        self._install()
        self.releases = OFFLINE
        self.assertEqual(cachyos.ensure(), (self.out, None))
        self.assertEqual(self.fetched, [])

    def test_an_update_that_cannot_be_downloaded_keeps_the_copy(self):
        self._install(OLD, date="2026-12-16T21:00:00Z")
        url = self._publish(NEW, engine_archive("two"))
        self.served[url] = BolError("the connection was cut")
        self.assertEqual(cachyos.ensure(), (self.out, None))
        self.assertEqual(self._marker(), "one")
        said = self._everything_said()
        self.assertIn(f"{NEW}-x86_64 could not be installed. the connection "
                      f"was cut. Playing with {OLD}-x86_64", said)

    def test_github_is_not_asked_when_update_checks_are_off(self):
        self._install()
        self.updates = False
        cachyos.ensure()
        self.assertEqual(self.asked, [])
        # The engine itself is what the player asked for.
        proton.remove_path(self.out)
        self.assertEqual(cachyos.ensure(), (self.out, None))
        self.assertEqual(self.asked, [False])

    def test_the_answer_kept_is_read_without_a_request(self):
        from bol import util
        saved = [release(NEW, asset(ASSET))]
        with mock.patch.object(util, "CACHE", self.cache), \
                mock.patch("urllib.request.urlopen",
                           side_effect=AssertionError("asked")):
            self.assertEqual(util.cached_releases("a/b", 30), [])
            util._releases_cache("a/b", 30).write_text(json.dumps(saved))
            os.utime(util._releases_cache("a/b", 30), (0, 0))   # very old
            self.assertEqual(util.cached_releases("a/b", 30), saved)
            util._releases_cache("a/b", 30).write_text("{half")
            self.assertEqual(util.cached_releases("a/b", 30), [])

    def test_an_interrupted_download_is_dropped_once_another_is_chosen(self):
        part = self.cache / f"{NEW}-x86_64.tar.gz.part"
        part.write_bytes(b"half")
        del self.settings["engine_rev"]
        with mock.patch.object(winegdk, "_ensure_engine",
                               return_value=self.pinned_out):
            winegdk.ensure_winegdk()
            self.assertTrue(part.exists())      # it may be going on
            os.utime(part, (0, 0))
            winegdk.ensure_winegdk()
        self.assertFalse(part.exists())


class ChoiceTests(InstallHarness):
    def _ensure_winegdk(self):
        with mock.patch.object(winegdk, "_ensure_engine",
                               return_value=self.pinned_out) as ensured:
            path = winegdk.ensure_winegdk()
        return path, [call.args[0] for call in ensured.call_args_list]

    def test_automatic_never_looks_at_it(self):
        del self.settings["engine_rev"]
        self._publish(NEW, engine_archive())
        path, (eng,) = self._ensure_winegdk()
        self.assertEqual(path, self.pinned_out)
        self.assertEqual((eng.build_rev, eng.reviewed), (PINNED, True))
        self.assertEqual((self.asked, self.fetched), ([], []))

    def test_chosen_it_is_the_engine_of_the_launch(self):
        self._publish(NEW, engine_archive())
        self.assertEqual(self._ensure_winegdk(), (self.out, []))

    def test_going_back_leaves_each_engine_in_its_own_folder(self):
        self.pinned_out.mkdir()
        (self.pinned_out / "proton").write_text("ours")
        self._install()
        self.assertEqual((self.pinned_out / "proton").read_text(), "ours")
        del self.settings["engine_rev"]
        self.assertEqual(self._ensure_winegdk()[0], self.pinned_out)
        self.assertEqual(self._marker(), "one")

    def test_when_it_cannot_be_had_the_recommended_engine_plays(self):
        self.releases = OFFLINE
        path, (eng,) = self._ensure_winegdk()
        self.assertEqual(path, self.pinned_out)
        self.assertEqual((eng.build_rev, eng.reviewed), (PINNED, True))
        said = self._everything_said()
        self.assertIn("GDK-Proton-CachyOS, the game engine chosen in "
                      "Settings, is not used: ", said)
        self.assertIn(f"Playing with the recommended one ({PINNED}) this "
                      "time", said)
        # The choice stays, for the next launch.
        self.assertEqual(self.settings["engine_rev"], "cachyos")

    def _play_store_game(self, exe=b"\x9c\x1f ciphertext"):
        """Choose a Dungeons build whose executable starts with ``exe``."""
        game = self.base / "games/dungeons/1.17.0.0"
        target = game / "Dungeons/Binaries/Win64/Dungeons.exe"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(exe)
        self.settings["game_dir"] = str(game)
        for name, value in (
                ("selected_edition", {"name": "Minecraft Dungeons"}),
                ("game_executable", target)):
            patch = mock.patch.object(games, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_game_the_store_keeps_encrypted_starts_on_ours(self):
        # #565: "ShellExecuteEx failed: File not found", at every PLAY.
        self._publish(NEW, engine_archive())
        self._play_store_game()
        path, (eng,) = self._ensure_winegdk()
        self.assertEqual(path, self.pinned_out)
        self.assertEqual((eng.build_rev, eng.reviewed), (PINNED, True))
        said = [line for line in self.said if "is not used" in str(line)]
        self.assertEqual(len(said), 1)
        self.assertIn("it cannot start Minecraft Dungeons, whose executable "
                      "the Microsoft Store keeps encrypted. Playing with the "
                      f"recommended one ({PINNED}) this time", said[0])
        # Neither the choice nor the engine is lost to the other games.
        self.assertEqual(self.settings["engine_rev"], "cachyos")
        self.assertEqual(self._marker(), "one")

    def test_a_game_that_is_not_encrypted_starts_on_it(self):
        self._publish(NEW, engine_archive())
        self._play_store_game(exe=b"MZ")
        self.assertEqual(self._ensure_winegdk(), (self.out, []))

    def test_a_release_whose_loader_reads_the_map_starts_both(self):
        self._publish(NEW, engine_archive(
            loader=b"\x7fELF GLIBC_2.17\0WINE_DLL_FILE_MAP\0"))
        self._play_store_game()
        self.assertEqual(self._ensure_winegdk(), (self.out, []))

    def test_a_player_who_stops_the_download_starts_nothing_else(self):
        from bol.log import Cancelled
        url = self._publish(NEW, engine_archive())
        self.served[url] = None
        with mock.patch.object(cachyos, "download", side_effect=Cancelled()), \
                mock.patch.object(winegdk, "_ensure_engine") as pinned, \
                self.assertRaises(Cancelled):
            winegdk.ensure_winegdk()
        pinned.assert_not_called()

    def test_an_arm_computer_keeps_the_engine_it_can_run(self):
        self._publish(NEW, engine_archive())
        with mock.patch.object(hostarch, "machine", lambda: "aarch64"), \
                mock.patch.object(engine_arch, "active",
                                  return_value=engine_arch.X86_64):
            path, _engines = self._ensure_winegdk()
            said = engine_arch.summary(self.settings, environ={})
        self.assertEqual(path, self.pinned_out)
        self.assertEqual(self.fetched, [])
        self.assertIn("this one is aarch64", self._everything_said())
        self.assertIn(PINNED, said)
        self.assertIn("is for x86-64 computers", said)

    def test_the_setting_is_read_in_any_case_and_is_no_revision(self):
        self.assertEqual(engine_arch.chosen_rev(
            {"engine_rev": " CachyOS "}, environ={}), "cachyos")
        self.assertEqual(engine_arch.chosen_rev(
            {}, environ={"BOL_ENGINE_REV": "cachyos"}), "cachyos")
        ours = engine_arch.x86_engine(PINNED, "a" * 64, self.pinned_out,
                                      settings=self.settings, environ={})
        self.assertEqual((ours.build_rev, ours.reviewed), (PINNED, True))

    def test_the_tree_in_place_is_known_by_its_folder(self):
        self._install()
        for eng in (engine_arch.engine_for_path(self.out),
                    prefix.managed_engine(self.out)):
            self.assertTrue(eng.community)
            self.assertFalse(eng.reviewed)
            self.assertEqual(eng.build_rev, NEW + "-x86_64")
        self.assertIsNone(cachyos.engine_at(self.pinned_out))
        self.assertFalse(prefix.managed_engine(self.pinned_out).community)


class PrefixTests(InstallHarness):
    def setUp(self):
        super().setUp()
        self._install()
        self.pfx = self.base / "pfx"
        self.sys32 = self.pfx / "drive_c/windows/system32"
        self.sys32.mkdir(parents=True)
        self.worlds = self.pfx / "drive_c/users/steamuser/world"
        self.worlds.parent.mkdir(parents=True)
        self.worlds.write_text("level.dat")
        for hive in ("system.reg", "user.reg"):
            (self.pfx / hive).write_text("WINE REGISTRY Version 2\n")
        (self.sys32 / "user32.dll").write_bytes(b"MZ user32 of ours")
        dlls = self.pinned_out / "files/lib/wine/x86_64-windows"
        dlls.mkdir(parents=True)
        (dlls / "user32.dll").write_bytes(b"MZ user32 of ours")
        (self.pinned_out / "engine-manifest.json").write_text(
            json.dumps({"build_rev": PINNED}))
        prefix._write_managed_engine_rev(self.pfx, PINNED)
        self.umu = self.base / "umu"
        self.on = self.out
        for name, value in (("PFX", self.pfx), ("UMU_DIR", self.umu),
                            ("LOGS", self.base / "logs"),
                            ("proton_path", lambda: self.on),
                            ("ensure_umu", lambda *_a: Path("/umu-run")),
                            ("info", self.said.append),
                            ("ok", self.said.append),
                            ("warn", self.said.append)):
            patch = mock.patch.object(prefix, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        for target, name in (("bol.gpu_safety", "require_safe_graphics_session"),
                             ("bol.prefix", "seed_managed_bootstrap_cryptbase"),
                             ("bol.prefix", "require_prefix_idle"),
                             ("bol.prefix", "_prepare_managed_prefix_layout")):
            patch = mock.patch(f"{target}.{name}", return_value=True)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.dict(os.environ, {"BOL_WINEPREFIX": ""})
        patch.start()
        self.addCleanup(patch.stop)

    def _runtime(self, folder, platform):
        (self.umu / folder / platform).mkdir(parents=True)

    def _boot(self, *failures):
        """boot_prefix(), each wineboot ending as ``failures`` say, the last
        one installing the container."""
        runs = list(failures) + [None]

        def wineboot(_pfx, _log, _native):
            failure = runs.pop(0)
            if failure is None:
                self._runtime("steamrt4", "steamrt4_platform_4.0")
            return failure

        with mock.patch.object(prefix, "_run_wineboot",
                               side_effect=wineboot) as ran:
            return prefix.boot_prefix(self.pfx), ran.call_count

    def test_the_prefix_follows_the_engine_both_ways(self):
        self._runtime("steamrt4", "steamrt4_platform_4.0")
        self.assertEqual(self._boot(), (True, 0))
        self.assertEqual((self.sys32 / "user32.dll").read_bytes(),
                         b"MZ user32")
        self.assertEqual(prefix.read_managed_engine_rev(self.pfx),
                         NEW + "-x86_64")
        self.on = self.pinned_out
        self.assertTrue(prefix.managed_prefix_engine_is_stale(self.pfx))
        self.assertEqual(self._boot(), (True, 0))
        self.assertEqual((self.sys32 / "user32.dll").read_bytes(),
                         b"MZ user32 of ours")
        self.assertEqual(self.worlds.read_text(), "level.dat")

    def test_an_update_of_it_refreshes_the_prefix_too(self):
        self._runtime("steamrt4", "steamrt4_platform_4.0")
        self._boot()
        self.assertFalse(prefix.managed_prefix_engine_is_stale(self.pfx))
        self.releases = []
        self._install("GDK-Proton-cachyos-11.0-20261204-slr-24")
        self.assertTrue(prefix.managed_prefix_engine_is_stale(self.pfx))

    def test_the_container_it_runs_in_is_the_one_looked_for(self):
        self._runtime("steamrt3", "sniper_platform_3.0")
        self.assertTrue(prefix.runtime_setup_pending())
        self._runtime("steamrt4", "steamrt4_platform_4.0")
        self.assertFalse(prefix.runtime_setup_pending())
        self.on = self.pinned_out
        self.assertFalse(prefix.runtime_setup_pending())

    def test_a_prefix_that_is_ready_waits_for_the_container(self):
        # Every player who switches to it has one: made by this launcher's
        # engine, in the other container.
        self._runtime("steamrt3", "sniper_platform_3.0")
        self.assertEqual(self._boot(), (True, 1))
        self.assertEqual((self.sys32 / "user32.dll").read_bytes(),
                         b"MZ user32")
        self.assertEqual(self._boot(), (True, 0))

    def test_this_launchers_engine_is_not_held_up_for_its_own(self):
        self.on = self.pinned_out
        self.assertEqual(self._boot(), (True, 0))

    def test_it_runs_the_way_its_author_runs_it(self):
        _cmd, env = prefix.proton_umu_cmd("/game/x.exe", prefix=self.pfx)
        self.assertEqual(env["PROTONPATH"], str(self.out))
        self.assertNotIn("PROTON_USE_WOW64", env)
        self.on = self.pinned_out
        _cmd, env = prefix.proton_umu_cmd("/game/x.exe", prefix=self.pfx)
        self.assertEqual(env["PROTON_USE_WOW64"], "1")

    def _boot_or_other(self):
        def prepare():
            with mock.patch.object(winegdk, "_ensure_engine",
                                   return_value=self.pinned_out):
                self.on = winegdk.ensure_winegdk()
        return gamesetup.boot_prefix_or_x86(
            prepare, boot=lambda: self._boot("exited with status 1")[0],
            engine=lambda: prefix.managed_engine(self.on))

    def test_when_wine_cannot_start_with_it_the_launch_goes_on(self):
        self._runtime("steamrt3", "sniper_platform_3.0")
        self.assertTrue(self._boot_or_other())
        self.assertEqual(self.on, self.pinned_out)
        self.assertIn("Wine could not be prepared with it. wineboot exited "
                      "with status 1.", self._everything_said())
        self.assertEqual((self.sys32 / "user32.dll").read_bytes(),
                         b"MZ user32 of ours")
        # Once: the next launch tries it again.
        self.assertEqual(winegdk.ensure_winegdk(), self.out)

    def test_an_engine_that_cannot_be_changed_is_not_tried_twice(self):
        # Another profile plays: nothing is prepared, and nothing remembered.
        boots = []
        self.assertFalse(gamesetup.boot_prefix_or_x86(
            lambda: None, boot=lambda: boots.append(1),
            engine=lambda: prefix.managed_engine(self.on)))
        self.assertEqual(boots, [1])
        self.assertEqual(cachyos.ensure(), (self.out, None))


class LaunchTests(InstallHarness, ReadyLaunchHarness):
    def _play(self, engine):
        def popen(_command, **kwargs):
            self.env = kwargs["env"]
            os.write(kwargs["stdout"].fileno(), b"INFO: umu-launcher\n")
            proc = mock.Mock()
            proc.wait.return_value = 0
            return proc

        self.locales_env = None
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(launch, "managed_engine",
                                  return_value=engine):
            self.assertEqual(self._exercise_ready_launch(
                Path(td), popen, lambda: "token", lambda _token: True), 0)
            self.log = (Path(td) / "logs/minecraft.log").read_text()
            self.caches = Path(self.env["VKD3D_SHADER_CACHE_PATH"]) \
                .relative_to(Path(td) / "data").as_posix()

    def test_the_game_starts_with_what_this_engine_needs(self):
        self._install()
        self._play(cachyos.engine())
        self.assertIn(f"[BedrockOnLinux] Engine: {NEW}-x86_64, a community "
                      "build chosen in Settings\n", self.log)
        # It ships Wine Mono, runs in another container than the kept
        # locales were made in, and has a shader cache of its own.
        self.assertNotIn("mscoree", self.env["WINEDLLOVERRIDES"])
        self.assertIsNone(self.locales_env)
        self.assertEqual(self.caches, "graphics-cache/cachyos")

    def test_this_projects_engine_starts_as_before(self):
        self._play(engine_arch.Engine(engine_arch.X86_64, PINNED, "a" * 64,
                                      self.pinned_out))
        self.assertIn(f"Engine: {PINNED}\n", self.log)
        self.assertIn("mscoree=", self.env["WINEDLLOVERRIDES"])
        self.assertIsNotNone(self.locales_env)
        self.assertEqual(self.caches, "graphics-cache")

    def test_its_own_graphics_libraries_are_left_as_they_are(self):
        self._install()
        with mock.patch.object(launch, "custom_proton", return_value=False), \
                mock.patch.object(launch, "proton_path",
                                  return_value=self.out), \
                mock.patch.object(launch, "info", self.said.append), \
                mock.patch.object(launch, "prepare_universal_vkd3d") as slots:
            self.assertIsNone(launch._prepare_graphics_engine())
        slots.assert_not_called()
        self.assertIn("dxvk v3.2.1-9-g882df46", self._everything_said())


class BesideTheGameTests(InstallHarness):
    """Its Wine needs a newer glibc than some systems have, and only the
    game runs in the container that has one."""

    def setUp(self):
        super().setUp()
        self._install()
        self.glibc = (2, 36)            # Debian 12
        for target, name, value in (
                (engine_arch, "host_glibc", lambda: self.glibc),
                (winehelper, "proton_path", lambda: self.out),
                (winehelper, "extract",
                 lambda name, *_a: self.base / name),
                (winehelper, "active_prefix", lambda: self.base / "pfx"),
                (winehelper, "warn", self.said.append),
                (winehelper, "_SAID", set())):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_the_helpers_do_not_start_what_cannot_run(self):
        self.assertIsNone(winehelper.command("fullscreen-nudge.exe"))
        self.assertIsNone(winehelper.command("fullscreen-nudge.exe"))
        self.assertEqual(len(self.said), 1)
        self.assertIn("glibc 2.38 or newer, and this one has 2.36",
                      self.said[0])
        self.glibc = (2, 41)
        argv, _env = winehelper.command("fullscreen-nudge.exe")
        self.assertEqual(argv[0], str(self.out / "files/bin/wine"))

    def test_injection_says_which_engine_to_choose(self):
        dll = self.base / "client.dll"
        dll.write_bytes(b"MZ")
        with mock.patch.object(inject, "_mc_running", return_value=True), \
                mock.patch.object(inject, "_wine_debugger_running",
                                  return_value=False), \
                mock.patch.object(inject, "proton_path",
                                  return_value=self.out), \
                mock.patch.object(inject, "_extract_injector") as injector, \
                self.assertRaises(BolError) as refused:
            inject.run_injector(dll)
        injector.assert_not_called()
        self.assertIn("Game engine ▸ Automatic", str(refused.exception))
        self.assertTrue(refused.exception.player_fixable)

    def test_an_engine_of_this_project_is_never_held_back(self):
        self.assertIsNone(cachyos.host_problem(self.pinned_out))


class ReportTests(InstallHarness):
    def _components(self):
        with mock.patch("bol.proton.proton_path",
                        return_value=Path(self.settings["proton"])):
            return report._collect_components(self.settings)

    def test_a_report_names_the_release_in_use(self):
        self._install()
        text = self._components()
        for expected in (
                "cachyos",
                f"{NEW}-x86_64 (GDK-Proton-cachyos, source "
                "AsakiYuki/GDK-Proton-CachyOS, a community build)",
                "dxvk v3.2.1-9-g882df46, vkd3d-proton "
                "vkd3d-1.1-5800-g91320c7"):
            self.assertIn(expected, text)

    def test_doctor_says_what_the_system_is_too_old_for(self):
        from bol import doctor
        self._install()
        for glibc, warned in (((2, 36), True), ((2, 41), False)):
            with self.subTest(glibc), \
                    mock.patch.object(engine_arch, "host_glibc",
                                      return_value=glibc), \
                    mock.patch.object(doctor, "warn") as warn:
                doctor._warn_about_community_engine()
                self.assertEqual(warn.called, warned)
        del self.settings["proton"]
        with mock.patch.object(engine_arch, "host_glibc",
                               return_value=(2, 36)), \
                mock.patch.object(doctor, "warn") as warn:
            doctor._warn_about_community_engine()
        warn.assert_not_called()

    def test_doctors_line_names_it_and_what_ran_instead(self):
        said = engine_arch.summary(self.settings, environ={})
        self.assertIn("GDK-Proton-CachyOS, a community build", said)
        self.assertIn("not installed yet", said)
        self.assertIn("the last PLAY ran on GDK-Proton-xuser", said)
        self._install()
        said = engine_arch.summary(self.settings, environ={})
        self.assertIn(f"x86-64 {NEW}-x86_64, a community build", said)
        self.assertNotIn("the last PLAY", said)


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.settings = {}
        self.release = cachyos.Release(NEW, "x86_64", ASSET, "2026-12-21")
        for target, name, value in (
                ("bol.util", "load_settings", lambda: dict(self.settings)),
                ("bol.util", "save_settings", self._save),
                ("bol.cachyos", "lookup", self._lookup),
                ("bol.cachyos", "installed", lambda *_a: None),
                ("bol.hostarch", "machine", lambda: "x86_64"),
                ("bol.winegdk", "published_engines",
                 lambda **_k: [{"rev": PINNED, "date": "2026-12-20",
                                "pinned": True, "newer": False}])):
            patch = mock.patch(f"{target}.{name}", value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.dict(os.environ, {"BOL_ENGINE_REV": ""})
        patch.start()
        self.addCleanup(patch.stop)

    def _save(self, settings):
        self.settings = dict(settings)

    def _lookup(self, check=True, ignore_cache=False):
        self.assertTrue(check)
        if isinstance(self.release, Exception):
            raise self.release
        return self.release

    def _run(self, *argv):
        output, code = io.StringIO(), None
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", *argv]), \
                contextlib.redirect_stdout(output), \
                contextlib.redirect_stderr(output):
            try:
                cli.main()
            except SystemExit as exited:
                code = exited.code
        return output.getvalue(), code

    def test_it_is_listed_with_its_newest_release(self):
        said, _ = self._run("engine", "list")
        line = next(line for line in said.splitlines()
                    if line.strip().startswith("cachyos "))
        self.assertIn("2026-12-21", line)
        self.assertIn("a community build without BedrockOnLinux's own Wine "
                      "patches", line)
        self.assertIn(f"newest: {NEW}-x86_64", line)
        self.assertNotIn("chosen", line)

    def test_use_saves_it_and_auto_goes_back(self):
        for name in ("cachyos", "GDK-Proton-CachyOS"):
            with self.subTest(name):
                said, code = self._run("engine", "use", name)
                self.assertIsNone(code)
                self.assertEqual(self.settings, {"engine_rev": "cachyos"})
                self.assertIn("community build", said)
                said, _ = self._run("engine")
                self.assertIn("GDK-Proton-CachyOS, a community build, not "
                              "installed yet (chosen", said)
                self._run("engine", "use", "auto")
                self.assertEqual(self.settings, {})

    def test_use_offline_keeps_the_choice(self):
        self.release = OFFLINE
        said, code = self._run("engine", "use", "cachyos")
        self.assertIsNone(code)
        self.assertEqual(self.settings, {"engine_rev": "cachyos"})
        self.assertIn("Could not look for its newest release", said)

    def test_use_changes_nothing_when_it_cannot_run_here(self):
        with mock.patch("bol.hostarch.machine", lambda: "aarch64"):
            said, code = self._run("engine", "use", "cachyos")
            listed, _ = self._run("engine", "list")
        self.assertIsNotNone(code)
        self.assertEqual(self.settings, {})
        self.assertIn("built for x86-64 computers", said)
        self.assertNotIn("cachyos", listed.lower())
        self.release = None
        _said, code = self._run("engine", "use", "cachyos")
        self.assertIsNotNone(code)
        self.assertEqual(self.settings, {})


if __name__ == "__main__":
    unittest.main()
