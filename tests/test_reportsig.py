"""When two problem reports are the very same problem (bol/reportsig.py).

The texts below are the errors players sent from 3.0.0 (#412, #421, #422,
#426, #428, #430, #431, #432, #435), give or take what differs between
their machines."""
# SPDX-License-Identifier: MIT

import re
import unittest
from pathlib import Path

from bol import config, reportsig

ROOT = Path(__file__).resolve().parent.parent
TITLE = "Minecraft could not start"
LOCK = ("Cannot start Minecraft: another BedrockOnLinux setup, repair, or "
        "game session is already in progress. Close Minecraft or use 'Force "
        "stop Minecraft' before trying again.")
SHARED = ("Cannot start Minecraft: shared Minecraft files are in use by "
          "another BedrockOnLinux profile or are being updated.")
ENGINE = ("No verified game-engine archive is available for "
          "wow64-archs-{rev}. Connect to the network and retry. "
          "AppImage/zipapp users can also place "
          "GDK-Proton-xuser-wow64-archs-{rev}.tar.gz beside the launcher; "
          "Flatpak and packaged-app users should retry Install / Update "
          "after connectivity is restored.")
PREVIEW = ("{edition} {version} is not installed yet, and installing it "
           "needs the shared game files that the games already running are "
           "using. Pick a version that is already installed to play it beside "
           "them, or close the other games first.")
TRACEBACK = """Building the UWP prefix failed (exit 1).
{count} interfaces, {proxies} proxy DLL registrations
STAGE Fetching symbols for twinapi.appcore.dll
Traceback (most recent call last):
  File "{home}/wine-uwp/runtime/v2026.11.17/resolve_symbols.py", line 196, in <module>
    sys.exit(main())
  File "/usr/lib/python3.13/ssl.py", line 1304, in recv_into
    return self.read(nbytes, buffer)
{raised}"""


def auto(error):
    return reportsig.AUTO_PREFIX + "\n" + error


def sig(error, launcher="3.0.0", title=TITLE):
    return reportsig.signature(launcher, title, auto(error))


class SameProblemTests(unittest.TestCase):
    def test_the_same_error_from_different_machines_is_one_signature(self):
        self.assertIsNotNone(sig(LOCK))
        self.assertEqual(sig(LOCK), sig(LOCK + "\n"))
        self.assertEqual(sig(LOCK), reportsig.signature(
            "3.0.0", "  Minecraft   could not start ",
            "The launcher showed this error:\r\n" + LOCK + "  \r\n"))
        self.assertEqual(
            sig(PREVIEW.format(edition="Minecraft Preview for Windows",
                               version="1.27.0.20")),
            sig(PREVIEW.format(edition="Minecraft for Windows",
                               version="1.26.65.1")))
        raised = "TimeoutError: The read operation timed out"
        self.assertEqual(
            sig(TRACEBACK.format(count=25410, proxies=174,
                                 home="<data>", raised=raised)),
            sig(TRACEBACK.format(count=25398, proxies=171,
                                 home="/home/<user>/.local/share/x",
                                 raised=raised)))

    def test_what_differs_between_machines_is_set_aside(self):
        text = reportsig.normalize(
            "Game exited: pid 48213 at /home/<user>/games/1.26.65.1/x.exe, "
            "C:\\users\\steamuser\\AppData\\x.dll, profile 'Survival kids', "
            "session 3f2a9c4e-1b7d-4c1e-9a6f-2d5e8b7c1a90, build 0x7ffd1234abcd, "
            "see https://example.org/foo?bar=1")
        for gone in ("48213", "1.26.65.1", "steamuser", "Survival kids",
                     "3f2a9c4e", "7ffd1234abcd", "foo?bar"):
            self.assertNotIn(gone, text)
        self.assertIn("<url:example.org>", text)

    def test_the_editions_are_the_launchers(self):
        names = {product["name"] for product in config.MC_PRODUCTS}
        self.assertEqual(names, set(reportsig.EDITIONS))

    def test_the_launcher_writes_the_prefix_this_module_looks_for(self):
        source = (ROOT / "bol" / "gui.py").read_text(encoding="utf-8")
        self.assertIn('comment="' + reportsig.AUTO_PREFIX + '\\n" + message',
                      source)


class DifferentProblemTests(unittest.TestCase):
    def test_the_errors_players_sent_stay_apart(self):
        signatures = [
            sig(LOCK), sig(SHARED), sig(ENGINE.format(rev="native30")),
            sig(PREVIEW.format(edition="Minecraft Preview for Windows",
                               version="1.27.0.20")),
            sig(TRACEBACK.format(count=1, proxies=1, home="<data>",
                                 raised="TimeoutError: timed out")),
        ]
        self.assertEqual(len(set(signatures)), len(signatures))

    def test_what_changes_the_meaning_is_kept(self):
        pairs = [
            (ENGINE.format(rev="native30"), ENGINE.format(rev="native29")),
            (ENGINE.format(rev="native28-p15"), ENGINE.format(rev="native28-p14")),
            ("Downloading the engine failed: HTTP Error 404: Not Found",
             "Downloading the engine failed: HTTP Error 403: Forbidden"),
            ("The store answered 502.", "The store answered 503."),
            ("Wine exited with exit code 1.", "Wine exited with exit code 3."),
            ("Wineserver died (signal 9).", "Wineserver died (signal 11)."),
            ("Could not write: [Errno 28] No space left",
             "Could not write: [Errno 13] No space left"),
            ("Sign-in failed (0x80070005).", "Sign-in failed (0x8007000E)."),
            (TRACEBACK.format(count=1, proxies=1, home="<data>",
                              raised="TimeoutError: The read operation "
                                     "timed out"),
             TRACEBACK.format(count=1, proxies=1, home="<data>",
                              raised="ssl.SSLError: [SSL] record layer "
                                     "failure (_ssl.c:2648)")),
            ("Missing d3d12.dll", "Missing d3d11.dll"),
        ]
        for one, other in pairs:
            with self.subTest(one=one):
                self.assertNotEqual(sig(one), sig(other))

    def test_the_launcher_version_and_the_title_are_part_of_it(self):
        self.assertNotEqual(sig(LOCK), sig(LOCK, launcher="3.0.1"))
        self.assertNotEqual(sig(LOCK), sig(LOCK, title="It will not start"))


class FreeTextTests(unittest.TestCase):
    def test_the_players_own_words_are_never_a_candidate(self):
        for comment in ("it can be shown that opened but nothing could be "
                        "seen", "", "   ", reportsig.AUTO_PREFIX,
                        reportsig.AUTO_PREFIX + "\n   \n",
                        "Hi! " + auto(LOCK), "help\n" + auto(LOCK)):
            with self.subTest(comment=comment):
                self.assertIsNone(
                    reportsig.signature("3.0.0", TITLE, comment))

    def test_words_added_to_the_error_make_another_problem(self):
        self.assertNotEqual(sig(LOCK), sig(LOCK + "\nIt happens every time "
                                                  "since I updated."))

    def test_no_launcher_no_signature(self):
        self.assertIsNone(reportsig.signature("", TITLE, auto(LOCK)))


class MarkerTests(unittest.TestCase):
    def test_the_marker_is_found_only_at_the_top(self):
        value = sig(LOCK)
        self.assertTrue(re.fullmatch(r"[0-9a-f]{32}", value))
        body = reportsig.marker(value) + "\n*Sent from the launcher*"
        self.assertEqual(reportsig.found_in(body), value)
        self.assertIsNone(reportsig.found_in(
            "*Sent from the launcher*\n```text\n" + reportsig.marker(value)
            + "\n```"))
        self.assertIsNone(reportsig.found_in(""))


if __name__ == "__main__":
    unittest.main()
