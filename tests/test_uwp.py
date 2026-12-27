"""The UWP builds of Minecraft for Windows on wine-uwp (#387)."""
# SPDX-License-Identifier: MIT

import base64
import hashlib
import io
import os
import shutil
import stat
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from bol import games, launch, util, uwp, xodus
from bol.log import BolError, Cancelled, is_fixable

# Where sh is: a build sandbox such as Guix's has no /bin/sh (#404).
SH = shutil.which("sh") or "/bin/sh"

UWP = xodus.edition("uwp")
UWP_MANIFEST = ('<Package><Identity Name="Microsoft.MinecraftUWP" '
                'Publisher="CN=Microsoft Corporation" '
                'Version="1.21.5101.0" ProcessorArchitecture="x64" />'
                '<Applications><Application Id="App" '
                'Executable="Minecraft.Windows.exe" '
                'EntryPoint="Minecraft_Win10.App" /></Applications>'
                '</Package>')
# Minecraft: Windows 10 Edition Beta 0.14.2.1, as Windows Update serves it
# (#419): another executable than every build since 1.0.
BETA_MANIFEST = ('<Package><Identity Name="Microsoft.MinecraftUWP" '
                 'Publisher="CN=Microsoft Corporation, O=Microsoft '
                 'Corporation, L=Redmond, S=Washington, C=US" '
                 'Version="0.142.1.0" ProcessorArchitecture="x64" />'
                 '<Applications><Application Id="App" '
                 'Executable="Minecraft.Win10.DX11.exe" '
                 'EntryPoint="Minecraft_Win10.App"></Application>'
                 '</Applications></Package>')


def _write_build(folder, manifest=UWP_MANIFEST, exe="Minecraft.Windows.exe"):
    """A build as wineuwp-install leaves it: the package's files, and the
    identity.env wineuwp-launch reads (UWP_EXE is what it starts)."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / exe).write_bytes(b"MZ plaintext")
    (folder / "AppxManifest.xml").write_text(manifest, encoding="utf-8")
    (folder / "identity.env").write_text(
        f"export WINE_UWP_PACKAGE_FAMILY_NAME={uwp.FAMILY}\n"
        f"export UWP_EXE='{exe}'\n")
    return folder


class EditionTests(unittest.TestCase):
    def test_the_uwp_builds_are_an_edition_of_their_own(self):
        self.assertTrue(uwp.is_uwp(UWP))
        self.assertFalse(uwp.is_uwp(xodus.edition("release")))
        self.assertFalse(uwp.is_uwp(None))
        self.assertIn("uwp", [e["id"] for e in games.list_editions(False)])
        # Nothing Bedrock's GDK session does applies to them...
        self.assertFalse(games.is_bedrock(UWP))
        # ...but their package version is Bedrock's packed numbering.
        self.assertTrue(games.bedrock_numbering(UWP))
        # Stable stays what a fresh install picks.
        edition, _version = games._auto_selection({})
        self.assertEqual(edition["id"], "release")

    def test_a_folder_is_uwp_by_its_place_not_by_its_package_name(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "games"
            managed = _write_build(base / "uwp" / "1.21.51.1")
            # A GDK build carries the very same package name.
            gdk = _write_build(base / "release" / "1.26.44.3")
            with mock.patch.object(games, "GAMES", base):
                self.assertEqual(games.edition_for_dir(managed)["id"], "uwp")
                self.assertEqual(games.edition_for_dir(gdk)["id"], "release")
                self.assertFalse(games.uses_xbox_live(managed))

    def test_wine_uwps_own_folder_is_not_a_build(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            _write_build(base / "uwp" / "1.21.51.1")
            _write_build(base / "uwp" / ".wine-uwp" / "stage" / "1.21.50.7")
            with mock.patch.object(games, "GAMES", base):
                self.assertEqual(list(games._installed_versions("uwp")),
                                 ["1.21.51.1"])


class HostTests(unittest.TestCase):
    def test_an_old_glibc_is_said_before_anything_is_downloaded(self):
        with mock.patch.object(uwp.platform, "machine",
                               return_value="x86_64"), \
                mock.patch.object(uwp.os, "confstr",
                                  return_value="glibc 2.35"):
            problem = uwp.host_problem()
            self.assertIn("2.38", problem)
            self.assertIn("2.35", problem)
            with mock.patch.object(uwp, "require_ownership") as owned, \
                    self.assertRaisesRegex(uwp.UwpError, "glibc"):
                uwp.install(UWP, {"version": "1.21.51.1",
                                  "update_id": "x"}, "/nonexistent/x")
            owned.assert_not_called()
            with mock.patch.object(uwp, "ensure_runtime") as runtime, \
                    self.assertRaises(uwp.UwpError):
                uwp.prepare()
            runtime.assert_not_called()

    def test_a_recent_x86_64_system_has_no_problem(self):
        with mock.patch.object(uwp.platform, "machine",
                               return_value="x86_64"), \
                mock.patch.object(uwp.os, "confstr",
                                  return_value="glibc 2.41"):
            self.assertIsNone(uwp.host_problem())
        with mock.patch.object(uwp.platform, "machine",
                               return_value="aarch64"):
            self.assertIn("x86-64", uwp.host_problem())


class CatalogueTests(unittest.TestCase):
    ROWS = [
        ["1.21.50.7", "11111111-2222-3333-4444-555555555555", 0],
        ["1.21.51.1", "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE", 0],
        ["1.21.60.21", "99999999-2222-3333-4444-555555555555", 2],
        ["1.9.0.3", "12121212-2222-3333-4444-555555555555", 0],
        ["1.21.50.7", "22222222-2222-3333-4444-555555555555", 0],
        ["not a version", "33333333-2222-3333-4444-555555555555", 0],
        ["1.20.0.1", "not-a-guid", 0],
        ["1.20.1.2", "44444444-2222-3333-4444-555555555555", 1],
        "garbage",
    ]

    def test_releases_only_newest_first_the_later_row_winning(self):
        with mock.patch.object(uwp, "_fetch_with_fallback",
                               return_value=self.ROWS) as fetched:
            builds = uwp.version_catalogue(UWP)
        self.assertEqual([b["version"] for b in builds],
                         ["1.21.51.1", "1.21.50.7", "1.9.0.3"])
        self.assertEqual(builds[0]["update_id"],
                         "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        self.assertEqual(builds[1]["update_id"],
                         "22222222-2222-3333-4444-555555555555")
        self.assertEqual(builds[0]["urls"], [])
        self.assertGreater(fetched.call_args.kwargs["ttl"], 0)
        with mock.patch.object(uwp, "_fetch_with_fallback",
                               return_value=self.ROWS) as fetched:
            uwp.version_catalogue(UWP, ignore_cache=True)
        self.assertEqual(fetched.call_args.kwargs["ttl"], 0)

    def test_an_unreadable_list_is_said_so(self):
        with mock.patch.object(uwp, "_fetch_with_fallback",
                               side_effect=OSError("offline")), \
                self.assertRaisesRegex(uwp.UwpError, "offline"):
            uwp.version_catalogue(UWP)
        with mock.patch.object(uwp, "_fetch_with_fallback",
                               return_value={"a": 1}), \
                self.assertRaises(uwp.UwpError):
            uwp.version_catalogue(UWP)

    def test_the_fork_adds_the_builds_after_1_21_51_and_defers_to_it(self):
        # #472: mc-w10-versiondb stops at 1.21.51; ddf8196's fork carries the
        # same rows on to 1.21.114, the last UWP release.
        lists = {
            uwp.MC_UWP_VERSIONDB_URL: [
                ["1.21.51.1", "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE", 0]],
            uwp.MC_UWP_VERSIONDB_FORK_URL: [
                ["1.21.51.1", "BBBBBBBB-BBBB-CCCC-DDDD-EEEEEEEEEEEE", 0],
                ["1.21.114.1", "3738c248-0603-4560-abf4-fdd66e7cd852", 0],
                ["1.21.120.20", "c1872dc3-ddf8-4a91-844b-8dca1b681324", 2]],
        }
        with mock.patch.object(uwp, "_fetch_with_fallback",
                               side_effect=lambda name, url, ttl: lists[url]) \
                as fetched:
            builds = uwp.version_catalogue(UWP)
        self.assertEqual([b["version"] for b in builds],
                         ["1.21.114.1", "1.21.51.1"])
        self.assertEqual(builds[1]["update_id"],
                         "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
        # each list is kept in a cache file of its own
        self.assertEqual(len({call.args[0] for call in fetched.call_args_list}),
                         2)

    def test_either_list_alone_still_gives_its_builds(self):
        rows = [["1.21.114.1", "3738c248-0603-4560-abf4-fdd66e7cd852", 0]]
        for down in (uwp.MC_UWP_VERSIONDB_URL, uwp.MC_UWP_VERSIONDB_FORK_URL):
            def fetch(name, url, ttl, down=down):
                if url == down:
                    raise OSError("offline")
                return rows

            with self.subTest(down=down), \
                    mock.patch.object(uwp, "_fetch_with_fallback",
                                      side_effect=fetch):
                self.assertEqual(
                    [b["version"] for b in uwp.version_catalogue(UWP)],
                    ["1.21.114.1"])

    def test_the_fork_is_read_at_the_commit_it_was_checked_at(self):
        # Its rows were checked against mc-w10-versiondb's and its own
        # Windows Update records: a later push to it is not taken unseen.
        self.assertRegex(
            uwp.MC_UWP_VERSIONDB_FORK_URL,
            r"^https://raw\.githubusercontent\.com/ddf8196/"
            r"mc-w10-versiondb-auto-update/[0-9a-f]{40}/versions\.json\.min$")

    def test_games_lists_them_through_their_own_catalogue(self):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(games, "GAMES", Path(td)), \
                mock.patch.object(uwp, "_fetch_with_fallback",
                                  return_value=self.ROWS):
            _write_build(Path(td) / "uwp" / "1.21.50.7")
            listed = games.list_versions("uwp")
        versions = [entry["version"] for entry in listed]
        self.assertEqual(versions[:3], ["1.21.51.1", "1.21.50.7", "1.9.0.3"])
        installed = {entry["version"]: entry.get("installed")
                     for entry in listed}
        self.assertTrue(installed["1.21.50.7"])
        self.assertFalse(installed["1.21.51.1"])


class LicenceTests(unittest.TestCase):
    """xodus.require_licence, against a stand-in for xodus-cli."""

    def _cli(self, td, script):
        binary = Path(td) / "xodus-cli"
        binary.write_text(f"#!{SH}\n" + script)
        binary.chmod(binary.stat().st_mode | stat.S_IXUSR)
        record = Path(td) / "called"
        env = dict(os.environ, RECORD=str(record))
        patches = [
            mock.patch.object(xodus, "ensure_cli", return_value=binary),
            mock.patch.object(xodus, "signed_in", return_value=True),
            mock.patch.object(xodus, "_env", return_value=env),
            mock.patch.object(xodus, "_announce_device_registration"),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        return record

    def test_an_owned_copy_passes_and_its_keys_are_not_kept(self):
        with tempfile.TemporaryDirectory() as td:
            record = self._cli(td, 'echo "$1 $2 $3" > "$RECORD"\n'
                                   'printf secret > "$3"\n')
            self.assertTrue(xodus.require_licence(UWP["content_id"]))
            verb, content_id, keys = record.read_text().split()
            self.assertEqual((verb, content_id),
                             ("license", UWP["content_id"]))
            self.assertTrue(Path(keys).name == "keys")
            self.assertFalse(Path(keys).parent.exists())

    def test_the_keys_folder_xodus_cli_writes_is_a_grant(self):
        with tempfile.TemporaryDirectory() as td:
            self._cli(td, 'mkdir -p "$3" && printf k > "$3/1234.cik"\n')
            self.assertTrue(xodus.require_licence(UWP["content_id"]))

    def test_an_empty_keys_folder_is_no_grant(self):
        # A folder's own size is never 0: it is what it holds that counts.
        with tempfile.TemporaryDirectory() as td:
            self._cli(td, 'mkdir -p "$3"\n')
            with self.assertRaises(xodus.XodusError) as caught:
                xodus.require_licence(UWP["content_id"])
            self.assertNotIsInstance(caught.exception, xodus.NotOwned)
            self.assertIn("did not confirm", str(caught.exception))

    def test_a_copy_the_account_lacks_is_not_owned(self):
        with tempfile.TemporaryDirectory() as td:
            self._cli(td, 'echo "Error: not entitled to this content" >&2\n'
                          'exit 1\n')
            with self.assertRaises(xodus.NotOwned):
                xodus.require_licence(UWP["content_id"],
                                      title="Minecraft for Windows")

    def test_keys_written_with_a_refusal_are_still_a_refusal(self):
        with tempfile.TemporaryDirectory() as td:
            self._cli(td, 'printf x > "$3"\n'
                          'echo "package was not found, is it owned by the '
                          'user?"\n')
            with self.assertRaises(xodus.NotOwned):
                xodus.require_licence(UWP["content_id"])

    def test_no_network_is_not_mistaken_for_no_copy(self):
        with tempfile.TemporaryDirectory() as td:
            self._cli(td, 'echo "error sending request for url" >&2\n'
                          'exit 1\n')
            with self.assertRaises(xodus.XodusError) as caught:
                xodus.require_licence(UWP["content_id"])
            self.assertNotIsInstance(caught.exception, xodus.NotOwned)
            self.assertIn("network", str(caught.exception))

    def test_transient_network_error_retries_once_and_succeeds(self):
        with tempfile.TemporaryDirectory() as td:
            flag = Path(td) / "attempted"
            self._cli(
                td,
                f'if [ ! -f "{flag}" ]; then\n'
                f'  touch "{flag}"\n'
                '  echo "error sending request for url" >&2\n'
                '  exit 1\n'
                'fi\n'
                'mkdir -p "$3" && printf k > "$3/1234.cik"\n',
            )
            self.assertTrue(xodus.require_licence(UWP["content_id"]))

    def test_without_an_account_nothing_is_asked(self):
        with tempfile.TemporaryDirectory() as td:
            record = self._cli(td, 'echo called > "$RECORD"\n')
            with mock.patch.object(xodus, "signed_in", return_value=False), \
                    self.assertRaises(xodus.NotSignedIn):
                xodus.require_licence(UWP["content_id"])
            self.assertFalse(record.exists())


def _refused(status, body):
    """What xodus-cli prints when the licensing service turns the licence
    request down (third_party/xodus/patches)."""
    return (f"the licensing service refused the request (HTTP {status}): "
            f"{body}\n")


def _error_page(title, server="nginx"):
    """A gateway's error page, as nginx and its kin write one: several
    lines, the last of them "</html>"."""
    return (f"<html>\n<head><title>{title}</title></head>\n<body>\n"
            f"<center><h1>{title}</h1></center>\n"
            f"<hr><center>{server}</center>\n</body>\n</html>")


class LicenceRefusalTests(unittest.TestCase):
    """require_licence when Microsoft's licensing service turns the request
    down, said by what it was rather than as the account's copy (#514).

    xodus-cli is not run: each call answers with the next of ``answers``.
    """

    def setUp(self):
        self.pauses = []
        for patcher in (
                mock.patch.object(xodus, "ensure_cli",
                                  return_value=Path("xodus-cli")),
                mock.patch.object(xodus, "signed_in", return_value=True),
                mock.patch.object(xodus, "_env", return_value={}),
                mock.patch.object(xodus, "_announce_device_registration"),
                mock.patch.object(xodus, "_licence_pause",
                                  side_effect=self.pauses.append)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _answers(self, *answers):
        """xodus-cli answering each run with the next of ``answers``: what
        it prints on stderr, or None for a licence it grants."""
        calls = []

        def run(cmd, **_kwargs):
            calls.append(cmd)
            answer = answers[min(len(calls), len(answers)) - 1]
            if answer is None:
                keys = Path(cmd[3])
                keys.mkdir()
                (keys / "1234.cik").write_bytes(b"k")
                return xodus.subprocess.CompletedProcess(cmd, 0, "", "")
            return xodus.subprocess.CompletedProcess(cmd, 1, "", answer)

        patcher = mock.patch.object(xodus.subprocess, "run", side_effect=run)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def test_an_error_page_is_named_by_its_title_not_its_last_line(self):
        # #514 read "did not confirm that this account owns Minecraft
        # (</html>)": the last line of a gateway's page, as if it were
        # Microsoft's answer about the account.
        calls = self._answers(_refused(403, _error_page("403 Forbidden")))
        with self.assertRaises(xodus.XodusError) as caught:
            xodus.require_licence(UWP["content_id"],
                                  title="Minecraft for Windows")
        message = str(caught.exception)
        self.assertNotIsInstance(caught.exception, xodus.NotOwned)
        self.assertIn("HTTP 403 Forbidden", message)
        self.assertIn("error page", message)
        self.assertIn("says nothing about the account", message)
        self.assertNotIn("</html>", message)
        self.assertNotIn("did not confirm", message)
        # Nothing but the time changes a refusal: it is not asked again.
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.pauses, [])

    def test_a_busy_service_is_asked_again_after_a_pause(self):
        calls = self._answers(_refused(502, _error_page("502 Bad Gateway")),
                              None)
        self.assertTrue(xodus.require_licence(UWP["content_id"]))
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.pauses, [xodus._LICENCE_PAUSES[0]])

    def test_a_service_busy_every_time_is_said_as_such(self):
        calls = self._answers(_refused(503, _error_page(
            "503 Service Temporarily Unavailable")))
        with self.assertRaises(xodus.XodusError) as caught:
            xodus.require_licence(UWP["content_id"],
                                  title="Minecraft for Windows")
        message = str(caught.exception)
        self.assertIn("having trouble right now", message)
        self.assertIn("HTTP 503 Service Unavailable: Service Temporarily "
                      "Unavailable", message)
        self.assertIn("Nothing is wrong with the account", message)
        self.assertNotIn("</html>", message)
        # The player's to wait out: no report about it.
        self.assertTrue(is_fixable(caught.exception))
        self.assertEqual(len(calls), len(xodus._LICENCE_PAUSES) + 1)
        self.assertEqual(self.pauses, list(xodus._LICENCE_PAUSES))

    def test_the_service_own_reason_is_kept(self):
        calls = self._answers(_refused(
            401, "InvalidMsaTicketFormat: There was a problem parsing the "
                 "request"))
        with self.assertRaises(xodus.XodusError) as caught:
            xodus.require_licence(UWP["content_id"],
                                  title="Minecraft for Windows")
        self.assertIn("(HTTP 401: InvalidMsaTicketFormat: There was a problem "
                      "parsing the request)", str(caught.exception))
        self.assertFalse(is_fixable(caught.exception))
        self.assertEqual(len(calls), 1)

    def test_a_copy_the_account_lacks_is_still_not_owned(self):
        self._answers("not entitled to this content: no entitlement\n")
        with self.assertRaises(xodus.NotOwned):
            xodus.require_licence(UWP["content_id"])
        self.assertEqual(self.pauses, [])

    def test_an_unknown_page_is_never_said_by_a_tag(self):
        # Not a refusal xodus-cli names: still no "</html>".
        self._answers("unexpected answer:\n<html>\n<body>\n<p>Request "
                      "blocked</p>\n</body>\n</html>\n")
        with self.assertRaises(xodus.XodusError) as caught:
            xodus.require_licence(UWP["content_id"])
        self.assertIn("(Request blocked)", str(caught.exception))

    def test_a_download_refused_its_licence_ends_at_once(self):
        # The streaming download asks the same service for the same licence
        # from every mirror: a refusal is said, and no other mirror asked.
        page = _refused(403, _error_page("403 Forbidden"))
        with self.assertRaises(xodus.XodusError) as caught:
            xodus._raise_unretryable(page, title="Minecraft for Windows")
        self.assertIn("HTTP 403 Forbidden", str(caught.exception))
        # A busy one is left to the download's own rounds, which name the
        # licence's server rather than the mirror.
        busy = _refused(502, _error_page("502 Bad Gateway"))
        xodus._raise_unretryable(busy, title="Minecraft for Windows")
        self.assertEqual(
            xodus._failing_host(busy, "http://assets1.xboxlive.com/p.msixvc"),
            "licensing.mp.microsoft.com")


class LicencePauseTests(unittest.TestCase):
    def test_a_stopped_download_ends_the_pause_at_once(self):
        with mock.patch.dict(xodus._DOWNLOAD, {"cancelled": True}), \
                mock.patch.object(xodus.time, "sleep") as sleep, \
                self.assertRaises(xodus.Cancelled):
            xodus._licence_pause(30)
        sleep.assert_not_called()


class _Paths:
    """Every folder uwp writes to, inside one temporary directory."""

    def __init__(self, testcase):
        self.td = tempfile.TemporaryDirectory()
        testcase.addCleanup(self.td.cleanup)
        root = Path(self.td.name)
        self.root = root
        self.games = root / "games"
        self.share = root / "wine-uwp" / "runtime" / "v1" / "share" \
            / "wine-uwp"
        for target, value in (("GAMES", self.games),
                              ("WINE_UWP", root / "wine-uwp"),
                              ("WINE_UWP_PREFIX", root / "prefix"),
                              ("CACHE", root / "cache"),
                              ("LOGS", root / "logs"),
                              ("WINE_UWP_TAG", "v1")):
            patcher = mock.patch.object(uwp, target, value)
            patcher.start()
            testcase.addCleanup(patcher.stop)
        (root / "logs").mkdir()


# What new-prefix.sh's symbol step knows, the shape of wine-uwp's own
# packaging/harvest/resolve_symbols.py: the DLLs, the server, the PDB a DLL
# names. Here every DLL names "<dll>.pdb" with a signature of its first bytes.
_RESOLVE_SYMBOLS = """
WANTED = {"twinapi.appcore.dll": ["a"], "windows.ui.xaml.dll": ["b"]}
SYMSRV = "https://symbols.example/download/symbols"


def pe_info(path):
    with open(path, "rb") as handle:
        signature = handle.read().decode()
    name = path.rsplit("/", 1)[-1].lower().replace(".dll", ".pdb")
    return 0, 0, [], (name, signature)
"""


class SymbolPrefetchTests(unittest.TestCase):
    """resolve_symbols.py fetches each PDB in one go and fails the prefix on
    a read that times out (#422): the launcher fetches them first, resuming,
    into the cache the script then finds them in."""

    def setUp(self):
        self.paths = _Paths(self)
        harvest = self.paths.share / "packaging" / "harvest"
        harvest.mkdir(parents=True)
        (harvest / "resolve_symbols.py").write_text(_RESOLVE_SYMBOLS)
        system32 = self.paths.root / "wine-uwp" / "windows" / "Windows" \
            / "System32"
        system32.mkdir(parents=True)
        (system32 / "twinapi.appcore.dll").write_text("AAAA1")
        (system32 / "Windows.UI.Xaml.dll").write_text("BBBB2")
        cache = mock.patch.dict(os.environ, {
            "XDG_CACHE_HOME": str(self.paths.root / "xdg-cache")})
        cache.start()
        self.addCleanup(cache.stop)
        self.cache = self.paths.root / "xdg-cache" / "wine-uwp" / "pdb"

    def _fetched(self, url, path, label, progress=None, attempts=5):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(b"MSF " + url.encode())

    def test_each_pdb_lands_where_resolve_symbols_looks(self):
        with mock.patch.object(uwp, "download",
                               side_effect=self._fetched) as fetched:
            uwp.prefetch_symbols()
        self.assertEqual(uwp.symbol_cache(), self.cache)
        urls = [call.args[0] for call in fetched.call_args_list]
        self.assertEqual(urls, [
            "https://symbols.example/download/symbols/twinapi.appcore.pdb/"
            "AAAA1/twinapi.appcore.pdb",
            "https://symbols.example/download/symbols/windows.ui.xaml.pdb/"
            "BBBB2/windows.ui.xaml.pdb"])
        self.assertTrue((self.cache / "AAAA1-twinapi.appcore.pdb").is_file())
        self.assertTrue((self.cache / "BBBB2-windows.ui.xaml.pdb").is_file())
        # Resumed and retried, not one read that may time out.
        for call in fetched.call_args_list:
            self.assertGreater(call.kwargs["attempts"], 5)

    def test_a_pdb_already_fetched_is_not_fetched_again(self):
        self.cache.mkdir(parents=True)
        (self.cache / "AAAA1-twinapi.appcore.pdb").write_bytes(b"MSF")
        with mock.patch.object(uwp, "download",
                               side_effect=self._fetched) as fetched:
            uwp.prefetch_symbols()
        self.assertEqual(fetched.call_count, 1)
        self.assertIn("windows.ui.xaml.pdb", fetched.call_args.args[0])

    def test_the_prefix_is_not_started_without_its_symbols(self):
        with mock.patch.object(uwp, "download",
                               side_effect=BolError("timed out")), \
                mock.patch("bol.prefix.prefix_processes", return_value=[]), \
                mock.patch.object(uwp, "_run") as ran, \
                self.assertRaisesRegex(uwp.UwpError,
                                       "next try goes on from there"):
            uwp.ensure_prefix()
        ran.assert_not_called()
        self.assertFalse(uwp.prefix_ready())

    def test_the_symbols_come_before_new_prefix_sh(self):
        order = []

        def new_prefix(cmd, *args, **kwargs):
            order.append(Path(cmd[1]).name)
            Path(cmd[3]).mkdir(parents=True)

        with mock.patch.object(uwp, "download",
                               side_effect=lambda *a, **k: (
                                   order.append("pdb"),
                                   self._fetched(*a, **k))), \
                mock.patch("bol.prefix.prefix_processes", return_value=[]), \
                mock.patch.object(uwp, "_run", side_effect=new_prefix):
            uwp.ensure_prefix()
        self.assertEqual(order, ["pdb", "pdb", "new-prefix.sh"])
        self.assertTrue(uwp.prefix_ready())

    def test_a_runtime_without_the_script_is_left_to_new_prefix_sh(self):
        (self.paths.share / "packaging" / "harvest"
         / "resolve_symbols.py").unlink()
        with mock.patch.object(uwp, "download") as fetched:
            uwp.prefetch_symbols()
        fetched.assert_not_called()


class EnvironmentTests(unittest.TestCase):
    def test_wine_uwps_variables_and_nothing_of_another_wine(self):
        paths = _Paths(self)
        with mock.patch.dict(os.environ, {"WINEPREFIX": "/elsewhere",
                                          "WINEDLLOVERRIDES": "x=n",
                                          "WAYLAND_DISPLAY": "wayland-0",
                                          "PATH": "/usr/bin"}):
            env = uwp.environment()
        runtime = paths.root / "wine-uwp" / "runtime" / "v1"
        self.assertEqual(env["WINEPREFIX"], str(paths.root / "prefix"))
        self.assertEqual(env["WINE_UWP_ROOT"], str(paths.share))
        self.assertEqual(env["WIN11"], str(paths.root / "wine-uwp" /
                                           "windows"))
        self.assertEqual(env["WINE_BUILD"], str(runtime / "bin"))
        self.assertEqual(env["SHIM_DIR"], str(paths.share / "shims"))
        self.assertTrue(env["PATH"].startswith(str(runtime / "bin")))
        self.assertTrue(env["PATH"].endswith("/usr/bin"))
        self.assertTrue(env["WINE_UWP_D3D_RUNTIME"].endswith(
            "ext/d3d-runtime/x86_64-windows"))
        self.assertNotIn("WINEDLLOVERRIDES", env)
        self.assertNotIn("WAYLAND_DISPLAY", env)
        self.assertEqual(uwp.environment(debug="+loaddll")["WINEDEBUG"],
                         "+loaddll")

    def test_the_game_starts_as_run_sh_starts_it(self):
        paths = _Paths(self)
        build = paths.games / "uwp" / "1.21.51.1"
        argv, env, cwd = uwp.launch_command(build)
        self.assertEqual(argv[:2], ["wine", "wineuwp-launch"])
        self.assertEqual(argv[argv.index("--stage") + 1], str(build))
        self.assertEqual(argv[argv.index("--defaults") + 1],
                         str(paths.share / "launch-defaults.env"))
        self.assertEqual(argv[-2:], ["--graphics", "x11"])
        self.assertEqual(cwd, str(build))

    def test_a_step_that_fails_says_how(self):
        _Paths(self)
        with self.assertRaisesRegex(uwp.UwpError, "exit 3"):
            uwp._run(["sh", "-c", "echo 'STAGE one'; echo boom; exit 3"],
                     dict(os.environ), "A step")

    def test_a_step_stops_when_the_window_asks(self):
        _Paths(self)

        class Cancelled(Exception):
            pass

        calls = []

        def progress(done, total):
            calls.append(done)
            raise Cancelled()

        with mock.patch.object(uwp, "stop_prefix") as stopped, \
                self.assertRaises(Cancelled):
            uwp._run(["sleep", "30"], dict(os.environ), "A step", progress)
        stopped.assert_called_once()
        self.assertTrue(calls)


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.paths = _Paths(self)
        self.dest = self.paths.games / "uwp" / "1.21.51.1"
        self.entry = {"version": "1.21.51.1", "urls": [],
                      "update_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"}
        self.payload = b"appx bytes"
        digest = base64.b64encode(hashlib.sha1(self.payload).digest())
        self.digest = digest.decode()
        for target, kwargs in (
                ("prepare", {}),
                ("ensure_store_engagement", {}),
                ("prefix_ready", {"return_value": True}),
                ("windows_files_ready", {"return_value": True}),
                ("_free_space", {"return_value": 100 << 30}),
                ("host_problem", {"return_value": None})):
            patcher = mock.patch.object(uwp, target, **kwargs)
            setattr(self, target.strip("_"), patcher.start())
            self.addCleanup(patcher.stop)

    def _download(self, payload=None):
        def fake(url, path, label, progress=None, **_options):
            # bol.util.download makes the folder it writes into.
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_bytes(self.payload if payload is None
                                   else payload)
        return fake

    def _install_step(self, cmd, env, what, progress=None, **kwargs):
        package, data = Path(cmd[2]), Path(cmd[3])
        self.assertTrue(package.is_file())
        stage = data / "stage" / cmd[cmd.index("--stage") + 1]
        _write_build(stage)
        return []

    def test_the_package_is_checked_installed_and_moved_into_place(self):
        with mock.patch.object(uwp, "require_ownership") as owned, \
                mock.patch.object(uwp, "_package_url",
                                  return_value=(self.digest, "http://x/p")), \
                mock.patch.object(uwp, "download",
                                  side_effect=self._download()), \
                mock.patch.object(uwp, "_run",
                                  side_effect=self._install_step) as ran:
            uwp.install(UWP, self.entry, self.dest)
        owned.assert_called_once_with(UWP)
        cmd = ran.call_args[0][0]
        self.assertEqual(cmd[:2], ["wine", "wineuwp-install"])
        self.assertEqual(cmd[cmd.index("--category") + 1],
                         UWP["wu_category"])
        self.assertTrue((self.dest / "Minecraft.Windows.exe").is_file())
        data = uwp.install_data()
        self.assertFalse((data / "stage" / "1.21.51.1").exists())
        self.assertFalse(list(data.glob("*.appx*")))

    def test_a_download_that_fails_is_resumed_and_a_stopped_one_is_not(self):
        # 829 MB of package came down from the first byte again after a
        # connection that dropped for good.
        data = uwp.install_data()
        data.mkdir(parents=True, exist_ok=True)
        part = data / "Minecraft.Windows_1.21.51.1.appx.part"
        other = data / "Minecraft.Windows_1.16.100.4.appx.part"
        other.write_bytes(b"left")

        def ends_with(failure):
            def fake(url, path, *_args, **_options):
                Path(str(path) + ".part").write_bytes(b"appx")
                raise failure
            return fake

        def install(download, **located):
            with mock.patch.object(uwp, "require_ownership"), \
                    mock.patch.object(uwp, "_package_url", **(located or {
                        "return_value": (self.digest, "http://x/p")})), \
                    mock.patch.object(uwp, "download", side_effect=download), \
                    mock.patch.object(uwp, "_run",
                                      side_effect=self._install_step):
                uwp.install(UWP, self.entry, self.dest)

        with self.assertRaises(util.DownloadFailed):
            install(ends_with(util.DownloadFailed("cut", True, "cut")))
        self.assertTrue(part.is_file())
        self.assertFalse(other.exists())
        # Windows Update out of reach on the next try: still there.
        with self.assertRaises(uwp.UwpError):
            install(None, side_effect=uwp.UwpError("could not be asked"))
        self.assertTrue(part.is_file())
        install(self._download())
        self.assertFalse(part.exists())
        with self.assertRaises(Cancelled):
            install(ends_with(Cancelled("stopped")))
        self.assertFalse(part.exists())

    def test_ownership_comes_before_any_download(self):
        with mock.patch.object(uwp, "require_ownership",
                               side_effect=xodus.NotOwned("no copy")), \
                mock.patch.object(uwp, "_package_url") as asked, \
                mock.patch.object(uwp, "download") as downloaded, \
                self.assertRaises(xodus.NotOwned):
            uwp.install(UWP, self.entry, self.dest)
        asked.assert_not_called()
        downloaded.assert_not_called()
        self.prepare.assert_not_called()

    def test_a_package_that_is_not_the_one_published_is_not_installed(self):
        with mock.patch.object(uwp, "require_ownership"), \
                mock.patch.object(uwp, "_package_url",
                                  return_value=(self.digest, "http://x/p")), \
                mock.patch.object(uwp, "download",
                                  side_effect=self._download(b"tampered")), \
                mock.patch.object(uwp, "_run") as ran, \
                self.assertRaisesRegex(uwp.UwpError, "does not match"):
            uwp.install(UWP, self.entry, self.dest)
        ran.assert_not_called()
        self.assertFalse(list(uwp.install_data().glob("*.appx*")))
        self.assertFalse(self.dest.exists())

    def test_another_package_than_minecraft_is_refused(self):
        def other(cmd, env, what, progress=None, **kwargs):
            stage = Path(cmd[3]) / "stage" / "1.21.51.1"
            _write_build(stage, manifest='<Identity Name="Other.App" />')
            return []

        with mock.patch.object(uwp, "require_ownership"), \
                mock.patch.object(uwp, "_package_url",
                                  return_value=(self.digest, "http://x/p")), \
                mock.patch.object(uwp, "download",
                                  side_effect=self._download()), \
                mock.patch.object(uwp, "_run", side_effect=other), \
                self.assertRaisesRegex(uwp.UwpError, "did not install"):
            uwp.install(UWP, self.entry, self.dest)
        self.assertFalse(self.dest.exists())

    def test_a_beta_build_with_its_own_executable_is_installed(self):
        # 0.14.x: wineuwp-install said INSTALLED, the launcher "did not
        # install", for want of a Minecraft.Windows.exe (#419).
        def beta(cmd, env, what, progress=None, **kwargs):
            stage = Path(cmd[3]) / "stage" / "0.14.2.1"
            _write_build(stage, BETA_MANIFEST, "Minecraft.Win10.DX11.exe")
            return []

        dest = self.paths.games / "uwp" / "0.14.2.1"
        entry = dict(self.entry, version="0.14.2.1")
        with mock.patch.object(uwp, "require_ownership"), \
                mock.patch.object(uwp, "_package_url",
                                  return_value=(self.digest, "http://x/p")), \
                mock.patch.object(uwp, "download",
                                  side_effect=self._download()), \
                mock.patch.object(uwp, "_run", side_effect=beta):
            uwp.install(UWP, entry, dest)
        self.assertTrue((dest / "Minecraft.Win10.DX11.exe").is_file())
        self.assertEqual(uwp.executable(dest), "Minecraft.Win10.DX11.exe")
        # ...and the launcher then counts it installed and starts that file.
        with mock.patch.object(games, "GAMES", self.paths.games):
            self.assertIn("0.14.2.1", games.installed_versions("uwp"))
            self.assertEqual(games.game_executable(dest, UWP),
                             dest / "Minecraft.Win10.DX11.exe")

    def test_a_build_without_its_declared_executable_is_refused(self):
        def missing(cmd, env, what, progress=None, **kwargs):
            stage = _write_build(Path(cmd[3]) / "stage" / "0.14.2.1",
                                 BETA_MANIFEST, "Minecraft.Win10.DX11.exe")
            (stage / "Minecraft.Win10.DX11.exe").unlink()
            (stage / "Minecraft.Windows.exe").write_bytes(b"MZ")
            return []

        with mock.patch.object(uwp, "require_ownership"), \
                mock.patch.object(uwp, "_package_url",
                                  return_value=(self.digest, "http://x/p")), \
                mock.patch.object(uwp, "download",
                                  side_effect=self._download()), \
                mock.patch.object(uwp, "_run", side_effect=missing), \
                self.assertRaisesRegex(uwp.UwpError, "did not install"):
            uwp.install(UWP, dict(self.entry, version="0.14.2.1"),
                        self.paths.games / "uwp" / "0.14.2.1")

    def test_the_executable_is_the_manifests_without_an_identity(self):
        folder = _write_build(self.paths.games / "uwp" / "0.14.0.1",
                              BETA_MANIFEST, "Minecraft.Win10.DX11.exe")
        (folder / "identity.env").unlink()
        self.assertEqual(uwp.executable(folder), "Minecraft.Win10.DX11.exe")
        (folder / "AppxManifest.xml").write_text("<Package/>")
        self.assertEqual(uwp.executable(folder), uwp.EXE)

    def test_too_little_room_is_said_before_the_download(self):
        self.free_space.return_value = 4 << 30
        self.prefix_ready.return_value = False
        with mock.patch.object(uwp, "require_ownership"), \
                mock.patch.object(uwp, "download") as downloaded, \
                self.assertRaisesRegex(uwp.UwpError, "8 GiB"):
            uwp.install(UWP, self.entry, self.dest)
        downloaded.assert_not_called()

    def test_the_package_url_is_the_signed_one_not_the_block_map(self):
        with mock.patch("bol.wustore.file_urls", return_value={
                "bWFw": "http://tlu.example/blockmap",
                "cGtn": "http://tlu.example/file?P1=1&P2=2"}):
            self.assertEqual(uwp._package_url("id"),
                             ("cGtn", "http://tlu.example/file?P1=1&P2=2"))
        with mock.patch("bol.wustore.file_urls",
                        return_value={"bWFw": "http://tlu.example/map"}), \
                self.assertRaisesRegex(uwp.UwpError, "no longer serves"):
            uwp._package_url("id")

    def test_games_installs_them_through_uwp(self):
        catalogue = [self.entry]
        with mock.patch.object(games, "GAMES", self.paths.games), \
                mock.patch.object(games, "load_settings", return_value={}), \
                mock.patch.object(games, "list_versions",
                                  return_value=catalogue), \
                mock.patch.object(
                    games.uwp, "install",
                    side_effect=lambda edition, entry, dest, progress=None:
                        _write_build(Path(dest))) as install:
            root = games.install_game(UWP)
        self.assertEqual(root, self.dest)
        self.assertEqual(install.call_args[0][1], self.entry)


class StoreEngagementTests(unittest.TestCase):
    def test_the_framework_is_unpacked_from_the_sdks_appx(self):
        _Paths(self)
        appx = io.BytesIO()
        with zipfile.ZipFile(appx, "w") as archive:
            archive.writestr("AppxManifest.xml", (
                '<Package><Identity Name="Microsoft.Services.Store.Engagement"'
                ' Version="10.0.19011.0" ProcessorArchitecture="x64" />'
                '</Package>'))
            archive.writestr("Microsoft.Services.Store.Engagement.dll", b"MZ")
        package = appx.getvalue()
        def fetched(url, path, *args, **kwargs):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"msi")

        with mock.patch.object(uwp, "_fetch_pinned", side_effect=fetched), \
                mock.patch("bol.gameinput._msi_embedded_cab",
                           return_value=b"cab"), \
                mock.patch("bol.gameinput._cab_payload",
                           return_value=[(3, b"x86"), (len(package),
                                                       package)]), \
                mock.patch.object(uwp, "STORE_ENGAGEMENT_APPX_SHA256",
                                  hashlib.sha256(package).hexdigest()):
            fw = uwp.ensure_store_engagement()
            target = fw / ("Microsoft.Services.Store.Engagement_10.0.19011.0_"
                           "x64__8wekyb3d8bbwe")
            self.assertTrue((target / "AppxManifest.xml").is_file())
            self.assertTrue(
                (target / "Microsoft.Services.Store.Engagement.dll").is_file())
            # Once there, nothing is downloaded again.
            with mock.patch.object(uwp, "_fetch_pinned") as fetched:
                uwp.ensure_store_engagement()
            fetched.assert_not_called()


def _package(path, manifest=None, members=(), signed=True, bundle=None):
    """A package file as Windows Update or a player's backup has it."""
    with zipfile.ZipFile(path, "w") as archive:
        if bundle is not None:
            archive.writestr("AppxMetadata/AppxBundleManifest.xml", bundle)
        else:
            archive.writestr("AppxManifest.xml", manifest or _APPX_MANIFEST)
        for name, data in members:
            archive.writestr(name, data)
        if signed:
            archive.writestr("AppxSignature.p7x", b"PKCX")
    return Path(path)


_PUBLISHER = ("CN=Microsoft Corporation, O=Microsoft Corporation, "
              "L=Redmond, S=Washington, C=US")
_APPX_MANIFEST = (
    '<?xml version="1.0" encoding="utf-8"?><Package>'
    '<!-- <Identity Name="Not.This" /> -->'
    '<Identity Name="Microsoft.MinecraftUWP" '
    f'Publisher="{_PUBLISHER}" Version="1.18.1201.0" '
    'ProcessorArchitecture="x64" /></Package>')
_BUNDLE_MANIFEST = (
    '<Bundle><Identity Name="Microsoft.MinecraftUWP" '
    f'Publisher="{_PUBLISHER}" Version="1.16.4002.0" />'
    '<Packages>'
    '<Package Type="resource" Version="1.16.4002.0" ResourceId="en" '
    'FileName="en.appx" />'
    '<Package Type="application" Version="1.16.4002.0" Architecture="x86" '
    'FileName="x86.appx" />'
    '<Package Type="application" Version="1.16.4002.0" Architecture="x64" '
    'FileName="x64.appx" />'
    '</Packages></Bundle>')


class PackageFileTests(unittest.TestCase):
    """uwp.read_package: what a player's own package file is."""

    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.dir = Path(self.td.name)

    def test_the_package_version_is_the_build_versiondb_names(self):
        for packed, build in (("1.18.1201.0", "1.18.12.1"),
                              ("1.18.2.0", "1.18.0.2"),
                              ("1.16.22101.0", "1.16.221.1"),
                              ("1.21.5101.0", "1.21.51.1")):
            self.assertEqual(uwp.build_of_package_version(packed), build)

    def test_the_beta_packed_its_minor_and_patch_into_the_second_field(self):
        # Windows Update's package of each 0.x build mc-w10-versiondb lists
        # (#441: 0.14.2.1 was named 0.142.0.1 here, 0.142.1 in reports).
        for packed, build in (("0.130.0.0", "0.13.0.0"), ("0.140.1.0", "0.14.0.1"),
                             ("0.142.1.0", "0.14.2.1"), ("0.154.1.0", "0.15.4.1"),
                             ("0.1510.0.0", "0.15.10.0"),
                             ("0.1600.5.0", "0.16.0.5"),
                             ("0.1601.0.0", "0.16.1.0")):
            self.assertEqual(uwp.build_of_package_version(packed), build)

    def test_an_x64_package_is_read_from_its_manifest(self):
        found = uwp.read_package(_package(self.dir / "mc.appx"))
        self.assertEqual((found["build"], found["arch"], found["bundle"],
                          found["signed"]), ("1.18.12.1", "x64", False, True))

    def test_a_patched_package_without_a_signature_is_still_read(self):
        found = uwp.read_package(_package(self.dir / "mc.appx", signed=False))
        self.assertFalse(found["signed"])

    def test_a_bundle_gives_its_x64_application_package(self):
        found = uwp.read_package(
            _package(self.dir / "mc.appxbundle", bundle=_BUNDLE_MANIFEST))
        self.assertEqual((found["build"], found["arch"], found["bundle"]),
                         ("1.16.40.2", "x64", True))

    def test_a_32_bit_build_is_refused_with_the_reason(self):
        manifest = _APPX_MANIFEST.replace('"x64"', '"x86"')
        with self.assertRaisesRegex(uwp.UwpError, "only the 64-bit") as got:
            uwp.read_package(_package(self.dir / "mc.appx", manifest))
        self.assertIn("32-bit (x86) build of Minecraft 1.18.12.1",
                      str(got.exception))
        bundle = _BUNDLE_MANIFEST.replace(
            '<Package Type="application" Version="1.16.4002.0" '
            'Architecture="x64" FileName="x64.appx" />', "")
        with self.assertRaisesRegex(uwp.UwpError, "only the 64-bit"):
            uwp.read_package(_package(self.dir / "b.appxbundle",
                                      bundle=bundle))

    def test_another_app_or_publisher_is_not_minecraft(self):
        for manifest in (
                _APPX_MANIFEST.replace("Microsoft.MinecraftUWP", "Other.App"),
                _APPX_MANIFEST.replace("CN=Microsoft Corporation, ",
                                       "CN=Someone, ")):
            with self.assertRaisesRegex(uwp.UwpError,
                                        "not Minecraft for Windows"):
                uwp.read_package(_package(self.dir / "x.appx", manifest))

    def test_an_encrypted_or_unreadable_file_is_said_so(self):
        encrypted = self.dir / "mc.eappx"
        encrypted.write_bytes(b"EXPH" + bytes(60))
        with self.assertRaisesRegex(uwp.UwpError, "encrypted"):
            uwp.read_package(encrypted)
        junk = self.dir / "mc.appx"
        junk.write_bytes(b"not a zip")
        with self.assertRaisesRegex(uwp.UwpError, "not an app package"):
            uwp.read_package(junk)
        with self.assertRaisesRegex(uwp.UwpError, "no app manifest"):
            uwp.read_package(_package(self.dir / "empty.appx",
                                      manifest="<Package/>"))

    def test_only_package_names_are_routed_to_it(self):
        for name in ("a.appx", "A.MSIX", "b.appxbundle", "c.msixbundle"):
            self.assertTrue(uwp.is_package_file(name))
        for name in ("a.mcpack", "a.zip", "a.eappx"):
            self.assertFalse(uwp.is_package_file(name))


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.paths = _Paths(self)
        self.package_file = _package(self.paths.root / "kept.appx")
        self.dest = self.paths.games / "uwp" / "1.18.12.1"
        for target, kwargs in (
                ("prepare", {}),
                ("ensure_store_engagement", {}),
                ("prefix_ready", {"return_value": True}),
                ("windows_files_ready", {"return_value": True}),
                ("_free_space", {"return_value": 100 << 30}),
                ("host_problem", {"return_value": None})):
            patcher = mock.patch.object(uwp, target, **kwargs)
            setattr(self, target.strip("_"), patcher.start())
            self.addCleanup(patcher.stop)

    def _install_step(self, cmd, env, what, progress=None, **kwargs):
        self.assertEqual(Path(cmd[2]), self.package_file.resolve())
        stage = Path(cmd[3]) / "stage" / cmd[cmd.index("--stage") + 1]
        _write_build(stage)
        return []

    def test_a_kept_package_is_installed_and_left_where_it_was(self):
        package = uwp.read_package(self.package_file)
        with mock.patch.object(uwp, "require_ownership") as owned, \
                mock.patch.object(uwp, "_run",
                                  side_effect=self._install_step) as ran, \
                mock.patch.object(uwp, "download") as downloaded:
            uwp.import_package(UWP, package, self.dest)
        owned.assert_called_once_with(UWP)
        downloaded.assert_not_called()
        cmd = ran.call_args[0][0]
        self.assertEqual(cmd[cmd.index("--stage") + 1], "1.18.12.1")
        self.assertTrue((self.dest / "Minecraft.Windows.exe").is_file())
        self.assertTrue(self.package_file.is_file())
        self.assertFalse((uwp.install_data() / "stage" / "1.18.12.1")
                         .exists())

    def test_ownership_comes_before_anything_is_prepared(self):
        package = uwp.read_package(self.package_file)
        with mock.patch.object(uwp, "require_ownership",
                               side_effect=xodus.NotOwned("no copy")), \
                mock.patch.object(uwp, "_run") as ran, \
                self.assertRaises(xodus.NotOwned):
            uwp.import_package(UWP, package, self.dest)
        self.prepare.assert_not_called()
        ran.assert_not_called()

    def test_games_puts_it_under_its_build_and_keeps_an_installed_one(self):
        def fake_import(edition, package, dest, progress=None):
            _write_build(Path(dest))
            return dest

        with mock.patch.object(games, "GAMES", self.paths.games), \
                mock.patch.object(games.uwp, "import_package",
                                  side_effect=fake_import) as imported:
            dest = games.import_uwp_build(self.package_file)
            self.assertEqual(dest, self.dest)
            record = games._install_record(dest)
            self.assertEqual((record["edition"], record["version"],
                              record["source_url"]),
                             ("uwp", "1.18.12.1", "file:kept.appx"))
            with self.assertRaisesRegex(BolError, "already installed"):
                games.import_uwp_build(self.package_file)
            self.assertEqual(imported.call_count, 1)
            games.import_uwp_build(self.package_file, replace=True)
            self.assertEqual(imported.call_count, 2)

    def test_the_import_command_takes_a_package_as_a_build(self):
        from bol import content, gamesetup
        with mock.patch.object(gamesetup, "import_uwp_package",
                               return_value=self.dest) as imported:
            done = content.import_content(self.package_file)
        imported.assert_called_once_with(self.package_file)
        self.assertEqual(done, ["Minecraft build: Minecraft for Windows (UWP) "
                                "1.18.12.1"])


class LaunchTests(unittest.TestCase):
    def test_a_copy_the_account_does_not_own_never_starts(self):
        with tempfile.TemporaryDirectory() as td:
            build = _write_build(Path(td) / "uwp" / "1.21.51.1")
            with mock.patch.object(launch.uwp, "require_ownership",
                                   side_effect=xodus.NotOwned("no copy")), \
                    mock.patch.object(launch.subprocess, "Popen") as popen, \
                    mock.patch.object(launch, "arm_gpu_launch") as armed, \
                    self.assertRaises(xodus.NotOwned):
                launch._launch_uwp((), UWP, str(build),
                                   build / "Minecraft.Windows.exe")
            popen.assert_not_called()
            armed.assert_not_called()

    def test_the_store_is_asked_while_the_prefix_is_readied(self):
        with tempfile.TemporaryDirectory() as td:
            build = _write_build(Path(td) / "uwp" / "1.21.51.1")
            readied = []

            def refused(_edition):
                # The answer comes once the prefix step has started.
                for _ in range(200):
                    if readied:
                        break
                    time.sleep(0.01)
                raise xodus.NotOwned("no copy")

            with mock.patch.object(launch.uwp, "require_ownership",
                                   side_effect=refused), \
                    mock.patch.object(launch.uwp, "check_ready",
                                      return_value=None), \
                    mock.patch.object(launch.uwp, "prepare") as prepared, \
                    mock.patch.object(launch.uwp, "before_launch",
                                      side_effect=lambda env:
                                      readied.append(env)), \
                    mock.patch.object(launch,
                                      "retire_idle_current_boot_marker"), \
                    mock.patch.object(launch, "require_safe_graphics_session"), \
                    mock.patch.object(launch, "load_settings",
                                      return_value={}), \
                    mock.patch.object(launch.subprocess, "Popen") as popen, \
                    mock.patch.object(launch, "arm_gpu_launch") as armed, \
                    self.assertRaises(xodus.NotOwned):
                launch._launch_uwp((), UWP, str(build),
                                   build / "Minecraft.Windows.exe")
            self.assertEqual(len(readied), 1)
            prepared.assert_not_called()
            popen.assert_not_called()
            armed.assert_not_called()

    def test_nothing_is_prepared_for_a_copy_not_owned(self):
        with tempfile.TemporaryDirectory() as td:
            build = _write_build(Path(td) / "uwp" / "1.21.51.1")
            with mock.patch.object(launch.uwp, "require_ownership",
                                   side_effect=xodus.NotOwned("no copy")), \
                    mock.patch.object(launch.uwp, "check_ready",
                                      return_value="no prefix yet"), \
                    mock.patch.object(launch.uwp, "prepare") as prepared, \
                    self.assertRaises(xodus.NotOwned):
                launch._launch_uwp((), UWP, str(build),
                                   build / "Minecraft.Windows.exe")
            prepared.assert_not_called()

    def test_the_game_log_says_it_ran_on_wine_uwp(self):
        # What a report reads to leave an earlier launch's proton.log out
        # of a UWP build's (#423, #424).
        from bol import gamesetup
        with tempfile.TemporaryDirectory() as td:
            build = _write_build(Path(td) / "uwp" / "1.21.51.1")
            logs = Path(td) / "logs"
            logs.mkdir()
            with mock.patch.object(launch, "LOGS", logs), \
                    mock.patch.object(launch.uwp, "require_ownership"), \
                    mock.patch.object(launch.uwp, "check_ready",
                                      return_value=None), \
                    mock.patch.object(launch.uwp, "before_launch"), \
                    mock.patch.object(launch.uwp, "link_d3d_runtime"), \
                    mock.patch.object(launch,
                                      "retire_idle_current_boot_marker"), \
                    mock.patch.object(launch, "require_safe_graphics_session"), \
                    mock.patch.object(launch, "load_settings",
                                      return_value={}), \
                    mock.patch.object(launch.supervision, "begin_session"), \
                    mock.patch.object(launch, "arm_gpu_launch"), \
                    mock.patch.object(launch, "disarm_gpu_launch",
                                      return_value=True), \
                    mock.patch.object(launch.subprocess, "Popen",
                                      side_effect=OSError("no wine")), \
                    self.assertRaises(OSError):
                launch._launch_uwp((), UWP, str(build),
                                   build / "Minecraft.Windows.exe")
            log = logs / "minecraft.log"
            self.assertTrue(gamesetup.last_launch_on_wine_uwp(log),
                            log.read_text())
            self.assertIn("1.21.51.1", log.read_text())

    def _run_to_exit(self, output, rc):
        """_launch_uwp around a game that writes ``output`` and returns
        ``rc``; the notices it left."""
        notices = []
        with tempfile.TemporaryDirectory() as td:
            build = _write_build(Path(td) / "uwp" / "0.14.2.1")
            logs = Path(td) / "logs"
            logs.mkdir()

            def popen(argv, **options):
                options["stdout"].write(output)
                options["stdout"].flush()
                proc = mock.Mock()
                proc.wait.return_value = rc
                return proc

            with mock.patch.object(launch, "LOGS", logs), \
                    mock.patch.object(launch.uwp, "require_ownership"), \
                    mock.patch.object(launch.uwp, "check_ready",
                                      return_value=None), \
                    mock.patch.object(launch.uwp, "before_launch"), \
                    mock.patch.object(launch.uwp, "link_d3d_runtime"), \
                    mock.patch.object(launch,
                                      "retire_idle_current_boot_marker"), \
                    mock.patch.object(launch, "require_safe_graphics_session"), \
                    mock.patch.object(launch, "load_settings",
                                      return_value={}), \
                    mock.patch.object(launch.supervision, "begin_session"), \
                    mock.patch.object(launch.supervision,
                                      "stop_requested_for",
                                      return_value=None), \
                    mock.patch.object(launch, "arm_gpu_launch",
                                      return_value="token"), \
                    mock.patch.object(launch, "mark_gpu_wrapper_returned"), \
                    mock.patch.object(launch,
                                      "_prefix_stably_idle_after_wrapper",
                                      return_value=True), \
                    mock.patch.object(launch, "disarm_gpu_launch",
                                      return_value=True), \
                    mock.patch.object(launch, "_open_instance"), \
                    mock.patch.object(launch.discord, "start_session"), \
                    mock.patch.object(launch.subprocess, "Popen",
                                      side_effect=popen):
                got = launch._launch_uwp((), UWP, str(build),
                                         build / "Minecraft.Win10.DX11.exe",
                                         notices=notices)
        self.assertEqual(got, rc)
        return notices

    def test_a_build_that_crashes_as_it_starts_is_named(self):
        # #441: 0.14.2.1 faults a few seconds in, and the player saw only
        # nothing at all.
        notices = self._run_to_exit(
            "018c:err:seh:NtRaiseException Unhandled exception code "
            "c0000005 flags 0 addr 0x14062f609\n", 5)
        self.assertEqual(len(notices), 1)
        self.assertIn("crashed while starting", notices[0])
        self.assertIn("does not run on wine-uwp yet", notices[0])
        # Under its own title, not the signed-out session's.
        self.assertEqual(launch.session_notice_title(notices[0]),
                         "Minecraft crashed while starting")
        self.assertEqual(
            launch.session_notice_title(launch.uwp.start_crash_notice(None)),
            "Minecraft crashed while starting")
        self.assertEqual(launch.session_notice_title(
            "You were signed out: your worlds are safe."),
            launch.SIGNED_OUT_NOTICE_TITLE)

    def test_a_game_closed_normally_says_nothing_more(self):
        self.assertEqual(self._run_to_exit("all good\n", 0), [])
        # A non-zero exit with no fault of the game's own is not this.
        self.assertEqual(self._run_to_exit("all good\n", 1), [])

    def test_the_editor_is_not_offered(self):
        with mock.patch.object(launch.uwp, "require_ownership") as owned, \
                self.assertRaises(BolError):
            launch._launch_uwp((), UWP, "/x", Path("/x/Minecraft.Windows.exe"),
                               editor=True)
        owned.assert_not_called()

    def test_a_uwp_build_is_started_by_its_own_path(self):
        with mock.patch.object(launch, "load_settings", return_value={}), \
                mock.patch.object(launch, "_selected_game",
                                  return_value=(UWP, "/g", Path("/g/x.exe"))), \
                mock.patch.object(launch, "_launch_uwp",
                                  return_value=0) as started, \
                mock.patch.object(launch, "proton_path") as proton:
            self.assertEqual(launch._launch_once(), 0)
        started.assert_called_once()
        proton.assert_not_called()


if __name__ == "__main__":
    unittest.main()


class D3DRuntimeLinkTests(unittest.TestCase):
    """wine-uwp's profile makes dxgi and d3d11 native for every build; its
    installer links DXVK only beside one that names d3d12.dll."""

    def setUp(self):
        self.paths = _Paths(self)
        self.runtime = uwp.d3d_runtime_dir()
        dxvk = self.paths.root / "wine-uwp" / "ext" / "dxvk-1" / "x64"
        dxvk.mkdir(parents=True)
        self.runtime.mkdir(parents=True)
        for dll in ("dxgi.dll", "d3d11.dll"):
            (dxvk / dll).write_bytes(b"MZ dxvk " + dll.encode())
            (self.runtime / dll).symlink_to(dxvk / dll)
        self.dxvk = dxvk

    def _build(self, exe):
        folder = _write_build(self.paths.games / "uwp" / "1.16.0.2")
        (folder / uwp.EXE).write_bytes(exe)
        return folder

    def test_a_direct3d_11_build_gets_dxvk_beside_it(self):
        folder = self._build(b"MZ ... D3D11.dll ... dxgi.dll")
        with mock.patch.object(uwp, "ensure_d3d_runtime") as ensure:
            uwp.link_d3d_runtime(folder)
        ensure.assert_not_called()
        for dll in ("dxgi.dll", "d3d11.dll"):
            self.assertTrue((folder / dll).is_symlink())
            self.assertEqual((folder / dll).resolve(), self.dxvk / dll)

    def test_a_build_that_draws_otherwise_is_left_alone(self):
        folder = self._build(b"MZ ... d3d9.dll")
        uwp.link_d3d_runtime(folder)
        self.assertFalse((folder / "dxgi.dll").exists())

    def test_what_the_installer_put_there_is_kept(self):
        folder = self._build(b"MZ d3d11.dll")
        for dll in ("dxgi.dll", "d3d11.dll"):
            (folder / dll).write_bytes(b"hard link")
        uwp.link_d3d_runtime(folder)
        for dll in ("dxgi.dll", "d3d11.dll"):
            self.assertFalse((folder / dll).is_symlink())
            self.assertEqual((folder / dll).read_bytes(), b"hard link")

    def test_a_link_left_dangling_is_made_again(self):
        folder = self._build(b"MZ d3d11.dll")
        (folder / "dxgi.dll").symlink_to(self.paths.root / "gone" / "dxgi.dll")
        uwp.link_d3d_runtime(folder)
        self.assertEqual((folder / "dxgi.dll").resolve(),
                         self.dxvk / "dxgi.dll")

    def test_a_missing_runtime_is_fetched_first(self):
        folder = self._build(b"MZ d3d11.dll")
        shutil.rmtree(self.runtime)

        def ensure(progress=None):
            self.runtime.mkdir(parents=True)
            for dll in ("dxgi.dll", "d3d11.dll"):
                (self.runtime / dll).symlink_to(self.dxvk / dll)
            return self.runtime

        with mock.patch.object(uwp, "ensure_d3d_runtime",
                               side_effect=ensure) as fetch:
            uwp.link_d3d_runtime(folder)
        fetch.assert_called_once()
        self.assertTrue((folder / "d3d11.dll").exists())

    def test_a_xaml_build_runs_on_wines_own_direct3d(self):
        # 1.1.5 (#445): DXVK has no composition swap chain for its
        # SwapChainPanel, and only a blue window showed.
        folder = self._build(b"MZ d3d11.dll dxgi.dll " + "Windows.UI.Xaml."
                             "Controls.SwapChainPanel".encode("utf-16-le"))
        (folder / "local.env").write_text("UWP_FOO=1\n", encoding="utf-8")
        with mock.patch.object(uwp, "info") as said:
            uwp.link_d3d_runtime(folder)
            uwp.link_d3d_runtime(folder)
        self.assertEqual(
            (folder / "local.env").read_text(encoding="utf-8").splitlines(),
            ["UWP_FOO=1", "WINEDLLOVERRIDES+=dxgi=b;d3d11=b"])
        said.assert_called_once()
        self.assertIn("Direct3D 11", said.call_args.args[0])
        self.assertFalse((folder / "dxgi.dll").exists())

    def test_a_corewindow_build_keeps_dxvk(self):
        # The name in plain ASCII is not the class a build draws into.
        folder = self._build(b"MZ d3d11.dll Windows.UI.Xaml.Controls."
                             b"SwapChainPanel")
        uwp.link_d3d_runtime(folder)
        self.assertNotIn("dxgi=b", (folder / "local.env").read_text(
            encoding="utf-8") if (folder / "local.env").exists() else "")
        self.assertTrue((folder / "dxgi.dll").is_symlink())


class ShaderCompilerTests(unittest.TestCase):
    """The builds before RenderDragon compile HLSL at start, which Wine's
    D3DCompiler_47 turns into a black screen."""

    def setUp(self):
        self.paths = _Paths(self)
        self.compiler = self.paths.root / "extra" / "D3DCompiler_47.dll"
        self.compiler.parent.mkdir(parents=True)
        self.compiler.write_bytes(b"MZ microsoft")

    def _build(self, hlsl=True):
        folder = _write_build(self.paths.games / "uwp" / "1.16.0.2")
        if hlsl:
            (folder / "data" / "shaders" / "hlsl").mkdir(parents=True)
        return folder

    def test_microsofts_compiler_beside_a_build_that_compiles_hlsl(self):
        folder = self._build()
        (folder / "local.env").write_text("WINE_UWP_INJECT=mod.dll!Start\n")
        with mock.patch.object(uwp, "ensure_d3dcompiler",
                               return_value=self.compiler) as ensure:
            uwp.link_d3d_runtime(folder)
            uwp.link_d3d_runtime(folder)
        ensure.assert_called_once()
        self.assertEqual((folder / "D3DCompiler_47.dll").resolve(),
                         self.compiler)
        self.assertEqual((folder / "local.env").read_text().splitlines(),
                         ["WINE_UWP_INJECT=mod.dll!Start",
                          "WINEDLLOVERRIDES+=d3dcompiler_47=n"])

    def test_the_shader_folders_of_the_xaml_builds_count_too(self):
        # 0.14 keeps its HLSL in data/shaders/dx11, 1.1 in its vanilla
        # resource pack: without Microsoft's compiler, Wine's refused 0.14's
        # vertex shaders and the game used the missing shader (#441).
        for version, where in (
                ("0.14.2.1", ("shaders", "dx11")),
                ("1.1.5.0", ("resource_packs", "vanilla", "shaders", "dx11"))):
            with self.subTest(version=version):
                folder = _write_build(self.paths.games / "uwp" / version)
                folder.joinpath("data", *where).mkdir(parents=True)
                with mock.patch.object(uwp, "ensure_d3dcompiler",
                                       return_value=self.compiler):
                    uwp.link_d3d_runtime(folder)
                self.assertEqual(
                    (folder / "D3DCompiler_47.dll").resolve(), self.compiler)
                self.assertIn("WINEDLLOVERRIDES+=d3dcompiler_47=n",
                              (folder / "local.env").read_text().splitlines())

    def test_a_renderdragon_build_needs_none(self):
        folder = self._build(hlsl=False)
        with mock.patch.object(uwp, "ensure_d3dcompiler") as ensure:
            uwp.link_d3d_runtime(folder)
        ensure.assert_not_called()
        self.assertFalse((folder / "local.env").exists())

    def test_no_compiler_is_a_warning_not_a_failed_start(self):
        folder = self._build()
        with mock.patch.object(uwp, "ensure_d3dcompiler",
                               side_effect=uwp.UwpError("offline.")), \
                mock.patch.object(uwp, "warn") as warned:
            uwp.link_d3d_runtime(folder)
        warned.assert_called_once()
        self.assertFalse((folder / "local.env").exists())

    def test_it_is_read_out_of_the_image_apart_from_wine_uwps_list(self):
        def harvest(image, lines, outdir, progress=None):
            target = Path(outdir) / lines[0]
            target.parent.mkdir(parents=True)
            target.write_bytes(b"MZ")
            return 1, []

        with mock.patch.object(uwp.wim.HttpFile, "open"), \
                mock.patch.object(uwp.wim, "open_iso_wim"), \
                mock.patch.object(uwp.wim, "harvest",
                                  side_effect=harvest) as read:
            path = uwp.ensure_d3dcompiler()
            self.assertEqual(uwp.ensure_d3dcompiler(), path)
        read.assert_called_once()
        self.assertEqual(read.call_args.args[1],
                         ["Windows/System32/D3DCompiler_47.dll"])
        self.assertNotEqual(Path(read.call_args.args[2]), uwp.windows_dir())
        self.assertTrue(path.is_file())


class RuntimePinTests(unittest.TestCase):
    """The pinned runtime names the patches it was built with."""

    def test_the_tag_counts_the_patches(self):
        from bol import config
        patches = sorted((Path(__file__).resolve().parent.parent / "third_party"
                          / "wine-uwp" / "patches").glob("*.patch"))
        self.assertTrue(config.WINE_UWP_SOURCE_COMMIT)
        if config.WINE_UWP_TAG == config.WINE_UWP_UPSTREAM_TAG:
            # upstream's own release, until a patched build is pinned
            self.assertIn("designgears/wine-uwp/releases/download/"
                          + config.WINE_UWP_TAG + "/", config.WINE_UWP_URL)
            return
        self.assertEqual(config.WINE_UWP_TAG,
                         f"{config.WINE_UWP_UPSTREAM_TAG}-p{len(patches)}")
        self.assertIn(f"/releases/download/{config.FILES_TAG}/wine-uwp-"
                      f"{config.WINE_UWP_TAG}-{config.WINE_UWP_SHA256[:12]}-",
                      config.WINE_UWP_URL)
