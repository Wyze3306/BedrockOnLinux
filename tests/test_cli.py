"""Offline command-line dispatch regressions."""
# SPDX-License-Identifier: MIT

import argparse
import builtins
import contextlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import cli, deps
from bol.log import BolError
from bol.network import NetworkCheck


class CliTests(unittest.TestCase):
    def test_direct_bol_error_is_printed_before_cli_exit(self):
        output = io.StringIO()
        with mock.patch.object(
                sys, "argv",
                ["bedrock-on-linux", "profiles", "create", "../bad"]), \
                mock.patch.object(
                    cli, "require_profile_shortcuts_supported"), \
                mock.patch.object(
                    cli, "create_profile",
                    side_effect=BolError("invalid profile name")), \
                contextlib.redirect_stdout(output), \
                self.assertRaises(SystemExit) as exited:
            cli.main()

        self.assertEqual(exited.exception.code, 1)
        self.assertIn("invalid profile name", output.getvalue())

    def test_regular_setup_preserves_existing_dispatch(self):
        with mock.patch.object(
                sys, "argv", ["bedrock-on-linux", "setup", "--force"]), \
                mock.patch.object(cli, "do_setup") as setup, \
                mock.patch.object(cli, "ok"):
            cli.main()

        setup.assert_called_once_with(
            mc_edition=None, mc_version=None, force=True)

    def test_play_says_when_nothing_is_signed_in_for_online_play(self):
        # The launcher window warns before starting the game (#240); a
        # terminal that just launches leaves the same absence to be found
        # in-game, as Realms and servers quietly missing.
        output = io.StringIO()
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", "play"]), \
                mock.patch.object(cli, "msa_signed_in", return_value=False), \
                mock.patch.object(cli, "msa_signed_out_by_update",
                                  return_value=False), \
                mock.patch.object(cli, "_plays_xbox_live", return_value=True), \
                mock.patch.object(cli, "launch") as launch, \
                contextlib.redirect_stdout(output):
            cli.main()

        # A warning, not a refusal: offline is a real way to play.
        self.assertTrue(launch.called)
        printed = output.getvalue()
        self.assertIn("Not signed in for online play", printed)
        # What a player notices first in-game (#396).
        self.assertIn("skin packs", printed)
        self.assertIn("login", printed)

    def test_play_says_the_update_signed_the_account_out(self):
        # #396: an account an earlier version linked is signed out once by
        # this one (#386). "Not signed in" would read as the launcher having
        # lost it, and the skin packs missing in-game as content gone.
        output = io.StringIO()
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", "play"]), \
                mock.patch.object(cli, "msa_signed_in", return_value=False), \
                mock.patch.object(cli, "msa_signed_out_by_update",
                                  return_value=True), \
                mock.patch.object(cli, "_plays_xbox_live", return_value=True), \
                mock.patch.object(cli, "launch") as launch, \
                contextlib.redirect_stdout(output):
            cli.main()

        self.assertTrue(launch.called)
        printed = output.getvalue()
        self.assertIn("Signed out by this update", printed)
        self.assertIn("skin packs", printed)
        self.assertIn("login", printed)

    def test_play_says_nothing_when_the_account_is_there(self):
        output = io.StringIO()
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", "play"]), \
                mock.patch.object(cli, "msa_signed_in", return_value=True), \
                mock.patch.object(cli, "launch") as launch, \
                contextlib.redirect_stdout(output):
            cli.main()

        self.assertTrue(launch.called)
        self.assertNotIn("Not signed in", output.getvalue())

    def test_play_finishes_a_build_that_did_not_finish_installing(self):
        # #524: started as it is, it closes before its window opens. The
        # setup installs it again into its folder, and sets it up after.
        order = []
        for unfinished, expected in ((True, ["setup", "launch"]),
                                     (False, ["launch"])):
            order.clear()
            with self.subTest(unfinished=unfinished), \
                    mock.patch.object(sys, "argv",
                                      ["bedrock-on-linux", "play"]), \
                    mock.patch.object(cli, "msa_signed_in",
                                      return_value=True), \
                    mock.patch.object(cli, "update_game_before_play"), \
                    mock.patch.object(cli, "selected_build_unfinished",
                                      return_value=unfinished), \
                    mock.patch.object(
                        cli, "do_setup",
                        side_effect=lambda: order.append("setup")), \
                    mock.patch.object(
                        cli, "launch",
                        side_effect=lambda **_kw: order.append("launch")):
                cli.main()
                self.assertEqual(order, expected)

    def test_profile_create_prints_profile_shortcut_and_command(self):
        profile = Path("/tmp/bol-profiles/family")
        shortcut = Path("/tmp/applications/bol-family.desktop")
        output = io.StringIO()
        with mock.patch.object(
                sys, "argv",
                ["bedrock-on-linux", "profiles", "create", "Family"]), \
                mock.patch.object(
                    cli, "create_profile", return_value=profile) as create, \
                mock.patch.object(
                    cli, "write_profile_shortcut",
                    return_value=shortcut) as write_shortcut, \
                mock.patch.object(
                    cli, "profile_launch_command",
                    return_value="BOL_HOME=/tmp/family bedrock-on-linux gui"
                ) as launch_command, \
                mock.patch.object(cli, "ok") as success, \
                contextlib.redirect_stdout(output):
            cli.main()

        create.assert_called_once_with("Family")
        write_shortcut.assert_called_once_with(
            "Family",
            profile_dir=profile,
        )
        launch_command.assert_called_once_with(profile)
        self.assertEqual(
            [call.args[0] for call in success.call_args_list],
            [f"Profile: {profile}", f"Desktop shortcut: {shortcut}"],
        )
        self.assertIn(
            "Steam command: BOL_HOME=/tmp/family bedrock-on-linux gui",
            output.getvalue(),
        )

    def test_shortcut_creates_a_direct_launch_entry_for_the_default_install(
            self):
        shortcut = Path("/tmp/applications/bedrock-on-linux-play.desktop")
        output = io.StringIO()
        with mock.patch.object(
                sys, "argv", ["bedrock-on-linux", "shortcut"]), \
                mock.patch.object(cli, "require_shortcuts_supported"), \
                mock.patch.object(cli, "create_profile") as create, \
                mock.patch.object(
                    cli, "write_play_shortcut",
                    return_value=shortcut) as write_shortcut, \
                mock.patch.object(
                    cli, "play_launch_command",
                    return_value="bedrock-on-linux play") as launch_command, \
                mock.patch.object(
                    cli, "direct_launch_readiness",
                    return_value=["Sign in from the launcher once."]), \
                mock.patch.object(cli, "warn") as warned, \
                mock.patch.object(cli, "info"), \
                mock.patch.object(cli, "ok") as success, \
                contextlib.redirect_stdout(output):
            cli.main()

        create.assert_not_called()
        write_shortcut.assert_called_once_with(
            profile_name=None, profile_dir=None)
        launch_command.assert_called_once_with(None)
        success.assert_called_once_with(f"Desktop shortcut: {shortcut}")
        self.assertIn("Steam command: bedrock-on-linux play",
                      output.getvalue())
        warned.assert_called_once_with("Sign in from the launcher once.")

    def test_profile_shortcut_reports_no_readiness_for_another_home(self):
        profile = Path("/tmp/bol-profiles/family")
        with mock.patch.object(
                sys, "argv",
                ["bedrock-on-linux", "shortcut", "--profile", "Family"]), \
                mock.patch.object(cli, "require_shortcuts_supported"), \
                mock.patch.object(
                    cli, "create_profile", return_value=profile), \
                mock.patch.object(
                    cli, "write_play_shortcut", return_value=Path("/tmp/e")), \
                mock.patch.object(
                    cli, "play_launch_command", return_value="cmd"), \
                mock.patch.object(
                    cli, "direct_launch_readiness") as readiness, \
                mock.patch.object(cli, "info"), \
                mock.patch.object(cli, "ok"), \
                contextlib.redirect_stdout(io.StringIO()):
            cli.main()

        # Settings under the current BOL_HOME say nothing about the profile.
        readiness.assert_not_called()

    def test_windowless_play_failure_reaches_the_desktop(self):
        with mock.patch.object(
                sys, "argv", ["bedrock-on-linux", "play"]), \
                mock.patch.object(cli, "IS_TTY", False), \
                mock.patch.object(
                    cli, "launch",
                    side_effect=BolError("No game — choose a version")), \
                mock.patch.object(cli, "desktop_notify") as notified, \
                mock.patch.object(cli, "err"), \
                self.assertRaises(SystemExit) as exited:
            cli.main()

        self.assertEqual(exited.exception.code, 1)
        self.assertIn("No game — choose a version", notified.call_args.args[0])

    def test_terminal_play_failure_is_not_duplicated_as_a_notification(self):
        with mock.patch.object(
                sys, "argv", ["bedrock-on-linux", "play"]), \
                mock.patch.object(cli, "IS_TTY", True), \
                mock.patch.object(
                    cli, "launch", side_effect=BolError("prefix busy")), \
                mock.patch.object(cli, "desktop_notify") as notified, \
                mock.patch.object(cli, "err"), \
                self.assertRaises(SystemExit):
            cli.main()

        notified.assert_not_called()

    def test_profile_list_prints_all_known_profiles(self):
        output = io.StringIO()
        profiles = [
            {
                "name": "Alice",
                "slug": "alice",
                "path": "/tmp/profiles/alice",
            },
            {
                "name": "Bob",
                "slug": "bob",
                "path": "/tmp/profiles/bob",
            },
        ]
        with mock.patch.object(
                sys, "argv",
                ["bedrock-on-linux", "profiles", "list"]), \
                mock.patch.object(
                    cli, "list_profiles", return_value=profiles) as listing, \
                contextlib.redirect_stdout(output):
            cli.main()

        listing.assert_called_once_with()
        self.assertIn("Alice (alice): /tmp/profiles/alice", output.getvalue())
        self.assertIn("Bob (bob): /tmp/profiles/bob", output.getvalue())

    def test_empty_profile_list_is_reported(self):
        with mock.patch.object(
                sys, "argv",
                ["bedrock-on-linux", "profiles", "list"]), \
                mock.patch.object(cli, "list_profiles", return_value=[]), \
                mock.patch.object(cli, "info") as informational:
            cli.main()

        informational.assert_called_once_with("No isolated profiles.")

    def test_doctor_network_combines_system_and_network_results(self):
        checks = [
            NetworkCheck("dns", "xbox.example", True, "resolved"),
            NetworkCheck("tls", "xbox.example", False, "timed out"),
            NetworkCheck("clock", "host", None, "status unavailable"),
        ]
        output = io.StringIO()
        with mock.patch.object(
                sys, "argv",
                ["bedrock-on-linux", "doctor", "--network"]), \
                mock.patch.object(
                    cli, "doctor", return_value=True) as system_doctor, \
                mock.patch.object(
                    cli, "diagnose_network",
                    return_value=(False, checks)) as network_doctor, \
                contextlib.redirect_stdout(output), \
                self.assertRaises(SystemExit) as exited:
            cli.main()

        self.assertEqual(exited.exception.code, 1)
        system_doctor.assert_called_once_with(False)
        network_doctor.assert_called_once_with(None)
        report = output.getvalue()
        self.assertIn("dns", report)
        self.assertIn("OK", report)
        # In English like the rest of the CLI: a French word stood among
        # English sentences, in every language.
        self.assertIn("FAIL", report)
        self.assertNotIn("ÉCHEC", report)
        self.assertIn("INFO", report)

    def test_doctor_host_implies_network_checks(self):
        with mock.patch.object(
                sys, "argv",
                ["bedrock-on-linux", "doctor", "--host", "192.0.2.7"]), \
                mock.patch.object(cli, "doctor", return_value=True), \
                mock.patch.object(
                    cli, "diagnose_network",
                    return_value=(True, [])) as network_doctor, \
                self.assertRaises(SystemExit) as exited:
            cli.main()

        self.assertEqual(exited.exception.code, 0)
        network_doctor.assert_called_once_with("192.0.2.7")

    def test_engine_list_offline_says_so_in_a_sentence(self):
        """It printed urllib's own words, `<urlopen error [Errno -3]
        Temporary failure in name resolution>`, where the other commands
        say the computer looks offline."""
        import socket  # noqa: PLC0415
        import urllib.error  # noqa: PLC0415

        from bol import neterrors, winegdk  # noqa: PLC0415
        error = urllib.error.URLError(socket.gaierror(
            -3, "Temporary failure in name resolution"))
        neterrors.note_host(error, "https://api.github.com/repos/x/y/releases")
        output = io.StringIO()
        with mock.patch.object(
                sys, "argv", ["bedrock-on-linux", "engine", "list"]), \
                mock.patch.object(winegdk, "published_engines",
                                  side_effect=error), \
                contextlib.redirect_stdout(output), \
                self.assertRaises(SystemExit) as exited:
            cli.main()
        self.assertEqual(exited.exception.code, 1)
        self.assertIn(
            "Could not list the game engines: api.github.com could not be "
            "found, so this computer looks offline.", output.getvalue())
        self.assertNotIn("urlopen", output.getvalue())

    def test_a_comment_file_that_cannot_be_read_is_said_in_a_sentence(self):
        """The message was Python's own ("[Errno 2] No such file or
        directory: ..."), and a file that is not text stopped the report
        on a traceback."""
        with tempfile.TemporaryDirectory() as td:
            binary = Path(td) / "photo.png"
            binary.write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe\x00\x81")
            cases = {
                str(Path(td) / "missing.txt"):
                    f"There is no file {Path(td) / 'missing.txt'}.",
                td: f"{td} is a folder: give the text file in it.",
                str(binary): f"{binary} is not a text file: the comment has "
                             "to be plain text.",
            }
            from bol import report as problem  # noqa: PLC0415
            for path, expected in cases.items():
                with self.subTest(path=path):
                    args = argparse.Namespace(
                        without=None, title=None, comment=None,
                        comment_file=path, preview=True, output=None,
                        yes=False, browser=False)
                    with mock.patch.object(problem, "collect",
                                           return_value=mock.Mock(pieces=[])), \
                            self.assertRaises(BolError) as failed, \
                            contextlib.redirect_stdout(io.StringIO()):
                        cli._cmd_report(args)
                    self.assertEqual(str(failed.exception), expected)
                    self.assertNotIn("Errno", str(failed.exception))
            readable = Path(td) / "comment.txt"
            readable.write_text("It froze on the loading screen.\n",
                                encoding="utf-8")
            self.assertEqual(cli._read_comment_file(str(readable)),
                             "It froze on the loading screen.\n")

    def test_doctor_refuses_a_host_that_is_not_an_ip_at_once(self):
        """It ran every check and listed the host as one more failed one at
        the end, instead of an error in what was typed."""
        errors = io.StringIO()
        with mock.patch.object(
                sys, "argv",
                ["bedrock-on-linux", "doctor", "--host", "notanip"]), \
                mock.patch.object(cli, "doctor") as system_doctor, \
                mock.patch.object(cli, "diagnose_network") as network_doctor, \
                contextlib.redirect_stderr(errors), \
                self.assertRaises(SystemExit) as exited:
            cli.main()
        self.assertEqual(exited.exception.code, 2)
        system_doctor.assert_not_called()
        network_doctor.assert_not_called()
        self.assertIn("'notanip' is not an IP address. Give the address of "
                      "the other device on your network", errors.getvalue())

    def test_doctor_takes_an_ipv6_host_too(self):
        with mock.patch.object(
                sys, "argv",
                ["bedrock-on-linux", "doctor", "--host", " fe80::1 "]), \
                mock.patch.object(cli, "doctor", return_value=True), \
                mock.patch.object(cli, "diagnose_network",
                                  return_value=(True, [])) as network_doctor, \
                self.assertRaises(SystemExit) as exited:
            cli.main()
        self.assertEqual(exited.exception.code, 0)
        network_doctor.assert_called_once_with("fe80::1")

    def test_plain_doctor_does_not_run_network_checks(self):
        with mock.patch.object(
                sys, "argv", ["bedrock-on-linux", "doctor"]), \
                mock.patch.object(
                    cli, "doctor", return_value=True) as system_doctor, \
                mock.patch.object(cli, "diagnose_network") as network_doctor, \
                self.assertRaises(SystemExit) as exited:
            cli.main()

        self.assertEqual(exited.exception.code, 0)
        system_doctor.assert_called_once_with(False)
        network_doctor.assert_not_called()

    def test_failed_system_doctor_is_not_masked_by_healthy_network(self):
        with mock.patch.object(
                sys, "argv",
                ["bedrock-on-linux", "doctor", "--network"]), \
                mock.patch.object(cli, "doctor", return_value=False), \
                mock.patch.object(
                    cli, "diagnose_network", return_value=(True, [])), \
                self.assertRaises(SystemExit) as exited:
            cli.main()

        self.assertEqual(exited.exception.code, 1)


def _offline(url):
    import socket  # noqa: PLC0415
    import urllib.error  # noqa: PLC0415

    from bol import neterrors  # noqa: PLC0415
    return neterrors.note_host(urllib.error.URLError(socket.gaierror(
        socket.EAI_AGAIN, "Temporary failure in name resolution")), url)


class OfflineCommandTests(unittest.TestCase):
    """Commands that read the network, run offline."""

    def _run(self, *argv):
        output = io.StringIO()
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", *argv]), \
                contextlib.redirect_stdout(output), \
                contextlib.redirect_stderr(output):
            try:
                cli.main()
            except SystemExit as exited:
                return exited.code, output.getvalue()
        return 0, output.getvalue()

    def test_changelog_out_of_reach_fails_and_says_why(self):
        """It printed "Error fetching changelog: <urlopen error …>" and
        exited 0, as if the changelog had been shown."""
        with mock.patch("bol.util.gh_latest", side_effect=_offline(
                "https://api.github.com/repos/a/b/releases/latest")):
            code, said = self._run("changelog")
        self.assertEqual(code, 1)
        self.assertIn("Could not fetch the changelog: api.github.com could "
                      "not be found, so this computer looks offline.", said)
        self.assertNotIn("urlopen", said)

    def test_versions_out_of_reach_says_why_in_one_sentence(self):
        """It printed "the builds could not be listed (Could not read the
        list of Minecraft builds (<urlopen error …>).)."."""
        from bol.xodus import XodusError  # noqa: PLC0415

        def list_versions(edition_id, ignore_cache=False):
            if edition_id == "preview":
                raise XodusError("The list of Minecraft builds has no "
                                 "'preview' section.")
            try:
                raise _offline("https://raw.githubusercontent.com/gdk.json")
            except OSError as exc:
                raise XodusError("Could not read the list of Minecraft "
                                 f"builds ({exc}).") from exc

        editions = [{"name": "Minecraft: Bedrock Edition", "id": "release"},
                    {"name": "Minecraft Preview", "id": "preview"}]
        with mock.patch.object(cli, "list_editions", return_value=editions), \
                mock.patch.object(cli, "list_versions", list_versions):
            code, said = self._run("versions")
        self.assertEqual(code, 1)               # nothing could be listed
        self.assertIn("Minecraft: Bedrock Edition: the builds could not be "
                      "listed. raw.githubusercontent.com could not be found, "
                      "so this computer looks offline.", said)
        self.assertIn("Minecraft Preview: the builds could not be listed. "
                      "The list of Minecraft builds has no 'preview' "
                      "section.", said)
        self.assertNotIn("urlopen", said)
        self.assertNotIn("listed (", said)      # no sentence in another

    def _versions_offline(self, readable=()):
        """'versions' with every source out of reach but ``readable``, and
        a Store title, whose one entry needs nothing read."""
        from bol.xodus import STORE_BUILD, XodusError  # noqa: PLC0415

        def list_versions(edition_id, ignore_cache=False):
            if edition_id == "dungeons":
                return [{"version": STORE_BUILD, "urls": ["9N8NJ74FTV4W"],
                         "installed": False}]
            if edition_id in readable:
                return [{"version": "1.26.52.3", "installed": False}]
            try:
                raise _offline("https://raw.githubusercontent.com/gdk.json")
            except OSError as exc:
                raise XodusError("Could not read the list of Minecraft "
                                 f"builds ({exc}).") from exc

        editions = [{"name": "Minecraft for Windows", "id": "release",
                     "catalogue": "index"},
                    {"name": "Minecraft Dungeons", "id": "dungeons",
                     "catalogue": "store"},
                    {"name": "Minecraft Education", "id": "education",
                     "catalogue": "windows-update"}]
        with mock.patch.object(cli, "list_editions", return_value=editions), \
                mock.patch.object(cli, "list_versions", list_versions):
            return self._run("versions")

    def test_versions_fails_when_no_list_could_be_read(self):
        """Offline, every list failed and it still exited 0: the Store
        titles' "latest from the Microsoft Store" is printed with nothing
        read, so a script could not tell that nothing was listed."""
        code, said = self._versions_offline()
        self.assertEqual(code, 1)
        self.assertIn("latest from the Microsoft Store", said)
        self.assertIn("Minecraft for Windows: the builds could not be "
                      "listed.", said)
        self.assertIn("Minecraft Education: the builds could not be "
                      "listed.", said)

    def test_versions_refuses_an_edition_that_does_not_exist(self):
        """'versions --mc nope' listed every edition without a word, and
        '--remove 1.21.0 --mc nope' answered that no build matched."""
        with mock.patch.object(cli, "list_versions") as listed, \
                mock.patch.object(cli, "_remove_installed_build") as removed:
            code, said = self._run("versions", "--mc", "nope")
            self.assertEqual(code, 1)
            self.assertIn("Unknown Minecraft edition 'nope'; expected "
                          "release or preview", said)
            code, said = self._run("versions", "--remove", "1.21.0",
                                   "--mc", "nope")
            self.assertEqual(code, 1)
            self.assertIn("Unknown Minecraft edition 'nope'", said)
        listed.assert_not_called()
        removed.assert_not_called()

    def test_setup_still_refuses_an_edition_that_does_not_exist(self):
        with mock.patch.object(cli, "_before_network_command"), \
                mock.patch.object(cli, "do_setup") as setup:
            code, said = self._run("setup", "--mc", "nope")
            self.assertEqual(code, 1)
            self.assertIn("Unknown Minecraft edition 'nope'; expected "
                          "release or preview", said)
            setup.assert_not_called()
            code, _said = self._run("setup", "--mc", " Preview ")
        self.assertEqual(code, 0)
        self.assertEqual(setup.call_args.kwargs["mc_edition"]["id"],
                         "preview")

    def test_versions_says_that_mc_does_not_narrow_the_list(self):
        editions = [{"name": "Minecraft for Windows", "id": "release",
                     "catalogue": "index"}]
        with mock.patch.object(cli, "list_versions", return_value=[
                {"version": "1.26.52.3", "installed": False}]), \
                mock.patch.object(cli, "list_editions",
                                  return_value=editions):
            code, said = self._run("versions", "--mc", "release")
        self.assertEqual(code, 0)
        self.assertIn("--mc only goes with --remove, --forget or --add", said)
        self.assertIn("1.26.52.3", said)

    def test_versions_remove_reads_the_edition_whatever_its_case(self):
        """--add and --forget lowered the edition, --remove did not: its
        "--mc Preview" matched no build."""
        with mock.patch.object(cli, "_remove_installed_build") as removed:
            code, _said = self._run("versions", "--remove", "1.21.0",
                                    "--mc", " Preview ")
        self.assertEqual(code, 0)
        removed.assert_called_once_with("1.21.0", "preview")

    def test_versions_succeeds_when_one_list_was_read(self):
        code, said = self._versions_offline(readable={"release"})
        self.assertEqual(code, 0)
        self.assertIn("1.26.52.3", said)
        self.assertIn("Minecraft Education: the builds could not be "
                      "listed.", said)


class JavaEditionCommandTests(unittest.TestCase):
    """'setup --mc java' and 'play' go to Mojang's launcher (#460)."""

    def setUp(self):
        self.settings = {}
        patchers = [
            mock.patch.object(cli, "load_settings",
                              lambda: dict(self.settings)),
            mock.patch("bol.util.load_settings",
                       lambda: dict(self.settings)),
            mock.patch("bol.util.save_settings", self.settings.update),
            mock.patch.object(cli, "_before_network_command"),
        ]
        self.wine = {}
        for name in ("do_setup", "launch"):
            patchers.append(mock.patch.object(cli, name))
        for patcher in patchers:
            patched = patcher.start()
            if getattr(patcher, "attribute", "") in ("do_setup", "launch"):
                self.wine[patcher.attribute] = patched
            self.addCleanup(patcher.stop)

    _run = OfflineCommandTests._run

    def test_setup_fetches_mojangs_launcher_and_nothing_else(self):
        with mock.patch.object(cli.javaedition, "setup") as setup:
            code, said = self._run("setup", "--mc", "Java", "--force")
        self.assertEqual(code, 0)
        setup.assert_called_once_with(force=True)
        self.wine["do_setup"].assert_not_called()
        self.assertEqual(self.settings["mc_edition"], "java")
        self.assertIn("play", said)

    def test_a_failed_setup_changes_nothing(self):
        with mock.patch.object(cli.javaedition, "setup",
                               side_effect=BolError("no network")):
            code, said = self._run("setup", "--mc", "java")
        self.assertEqual(code, 1)
        self.assertIn("no network", said)
        self.assertEqual(self.settings, {})

    def test_play_starts_it_while_it_is_the_game_chosen(self):
        self.settings["mc_edition"] = "java"
        with mock.patch.object(cli.javaedition, "play") as play:
            code, _said = self._run("play")
        self.assertEqual(code, 0)
        play.assert_called_once_with()
        self.wine["launch"].assert_not_called()
        self.settings["mc_edition"] = "release"
        with mock.patch.object(cli.javaedition, "play") as play, \
                mock.patch.object(cli, "msa_signed_in", return_value=True):
            self._run("play")
        play.assert_not_called()
        self.wine["launch"].assert_called_once()

    def test_play_with_it_already_open_is_no_failure(self):
        from bol.playguard import AlreadyRunning  # noqa: PLC0415
        self.settings["mc_edition"] = "java"
        with mock.patch.object(cli.javaedition, "play",
                               side_effect=AlreadyRunning("open")):
            code, _said = self._run("play")
        self.assertEqual(code, 0)

    def test_bedrock_editor_is_refused(self):
        self.settings["mc_edition"] = "java"
        with mock.patch.object(cli.javaedition, "play") as play:
            code, said = self._run("play", "--editor")
        self.assertEqual(code, 1)
        self.assertIn("Bedrock Editor", said)
        play.assert_not_called()

    def test_versions_lists_it_without_counting_it_as_a_list_read(self):
        """Offline, its one line must not make 'versions' succeed."""
        def list_versions(edition_id, ignore_cache=False):
            if edition_id == "java":
                return [cli.javaedition.version_entry()]
            raise BolError("out of reach")

        editions = [{"name": "Minecraft for Windows", "id": "release",
                     "catalogue": "index"}, dict(cli.javaedition.EDITION)]
        with mock.patch.object(cli, "list_editions", return_value=editions), \
                mock.patch.object(cli, "list_versions", list_versions):
            code, said = self._run("versions")
        self.assertEqual(code, 1)
        self.assertIn("Minecraft: Java Edition  (--mc java)", said)
        self.assertIn("the version picked in Mojang's launcher", said)


class ChromeOsWindowTests(unittest.TestCase):
    """Qt's Wayland backend crashed the window in ChromeOS's container (#302)."""

    def _root(self, tmp, marker=True):
        root = Path(tmp)
        if marker:
            (root / "dev").mkdir()
            (root / "dev" / ".cros_milestone").write_text("128\n")
        return root

    def test_the_container_gets_xwayland(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}
            self.assertTrue(cli._prefer_x11_on_chromeos(env, self._root(tmp)))
        self.assertEqual(env["QT_QPA_PLATFORM"], "xcb")

    def test_the_compositor_alone_is_enough_to_tell(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"DISPLAY": ":0", "SOMMELIER_VERSION": "0.20"}
            self.assertTrue(cli._prefer_x11_on_chromeos(
                env, self._root(tmp, marker=False)))
        self.assertEqual(env["QT_QPA_PLATFORM"], "xcb")

    def test_a_platform_someone_chose_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"DISPLAY": ":0", "QT_QPA_PLATFORM": "wayland"}
            self.assertFalse(cli._prefer_x11_on_chromeos(env, self._root(tmp)))
        self.assertEqual(env["QT_QPA_PLATFORM"], "wayland")

    def test_nothing_changes_without_xwayland_or_off_chromeos(self):
        with tempfile.TemporaryDirectory() as tmp:
            no_x = {"WAYLAND_DISPLAY": "wayland-0"}
            self.assertFalse(cli._prefer_x11_on_chromeos(no_x, self._root(tmp)))
            desktop = {"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}
            self.assertFalse(cli._prefer_x11_on_chromeos(
                desktop, self._root(tmp + "-none", marker=False)))
        self.assertNotIn("QT_QPA_PLATFORM", no_x)
        self.assertNotIn("QT_QPA_PLATFORM", desktop)


class SudoRefusalTests(unittest.TestCase):
    def test_nothing_runs_as_root_for_someone_else(self):
        # `sudo ... doctor --acknowledge-gpu-crash` looked at root's data
        # and found no incident to acknowledge (#299).
        output = io.StringIO()
        with mock.patch.object(
                sys, "argv",
                ["bedrock-on-linux", "doctor", "--acknowledge-gpu-crash"]), \
                mock.patch.dict(os.environ, {"SUDO_USER": "bilal"}), \
                mock.patch.object(os, "geteuid", return_value=0), \
                mock.patch("bol.util._ensure_xdg_storage") as storage, \
                mock.patch.object(cli, "doctor") as doctor, \
                contextlib.redirect_stdout(output), \
                self.assertRaises(SystemExit) as exited:
            cli.main()

        self.assertEqual(exited.exception.code, 1)
        self.assertIn("without sudo", output.getvalue())
        storage.assert_not_called()
        doctor.assert_not_called()


class LauncherStartTests(unittest.TestCase):
    """Starting the launcher opens the launcher — in Game Mode too."""

    def _run(self, argv, gamescope):
        # Qt is imported where it is used, so the window is patched on
        # bol.gui itself rather than on a name bol.cli holds.
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.dict(os.environ, {"DISPLAY": ":0"}), \
                mock.patch.object(cli, "launch") as launched, \
                mock.patch("bol.gui.gui") as window, \
                mock.patch.object(cli, "info"), \
                mock.patch("bol.gpu_safety.in_gamescope_session",
                           return_value=gamescope):
            cli.main()
        return launched, window

    def test_the_window_opens_in_every_session(self):
        # The 2.1.4 behaviour — Game Mode starts the game and never shows the
        # launcher — also fired on the reporter's desktop session (#127, #130).
        for gamescope in (True, False):
            for argv in (["bedrock-on-linux"], ["bedrock-on-linux", "gui"]):
                with self.subTest(argv=argv, gamescope=gamescope):
                    launched, window = self._run(argv, gamescope)
                    window.assert_called_once_with()
                    launched.assert_not_called()

    def test_play_stays_the_launcher_free_path(self):
        launched, window = self._run(["bedrock-on-linux", "play"], True)
        launched.assert_called_once_with(editor=False)
        window.assert_not_called()

    def test_betterrtx_commands_reach_the_manager(self):
        for argv, expected in (
                (["betterrtx", "list"], ("list", None)),
                (["betterrtx", "install", "default"], ("install", "default")),
                (["betterrtx", "restore"], ("restore", None))):
            with self.subTest(argv=argv), \
                    mock.patch.object(sys, "argv", ["bedrock-on-linux"] + argv), \
                    mock.patch("bol.betterrtx.cli") as manager:
                cli.main()
            manager.assert_called_once_with(*expected)

    def test_betterrtx_install_needs_something_to_install(self):
        with mock.patch.object(sys, "argv",
                               ["bedrock-on-linux", "betterrtx", "install"]), \
                mock.patch("bol.betterrtx.cli") as manager, \
                self.assertRaises(SystemExit):
            cli.main()
        manager.assert_not_called()

    def test_play_editor_opens_bedrock_editor(self):
        launched, window = self._run(
            ["bedrock-on-linux", "play", "--editor"], True)
        launched.assert_called_once_with(editor=True)
        window.assert_not_called()

    def test_shortcut_launch_failure_reaches_the_desktop(self):
        # A shortcut leaves no terminal, so the notification is the only place
        # this can surface.
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", "play"]), \
                mock.patch.object(cli, "IS_TTY", False), \
                mock.patch.object(
                    cli, "launch",
                    side_effect=BolError("No game — choose a version")), \
                mock.patch.object(cli, "desktop_notify") as notified, \
                mock.patch.object(cli, "err"), \
                self.assertRaises(SystemExit) as exited:
            cli.main()

        self.assertEqual(exited.exception.code, 1)
        self.assertIn("No game — choose a version", notified.call_args.args[0])

    def test_window_failure_is_not_reported_as_a_launch_failure(self):
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", "gui"]), \
                mock.patch.dict(os.environ, {"DISPLAY": ":0"}), \
                mock.patch.object(cli, "IS_TTY", False), \
                mock.patch("bol.gui.gui",
                           side_effect=BolError("Qt is missing")), \
                mock.patch.object(cli, "desktop_notify") as notified, \
                mock.patch.object(cli, "err"), \
                self.assertRaises(SystemExit):
            cli.main()

        notified.assert_not_called()

    def test_a_toolkit_that_is_not_installed_yet_is_installed_first(self):
        # bol.cli imported bol.gui -- and with it the whole Qt stack -- while
        # it was still being imported itself, so the pip bootstrap that is
        # supposed to install the toolkit on a portable .pyz or a bare
        # checkout could never run: the import had already failed.
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", "gui"]), \
                mock.patch.dict(os.environ, {"DISPLAY": ":0"}), \
                mock.patch.object(deps, "have", return_value=False), \
                mock.patch.object(deps, "ensure_gui_deps",
                                  return_value=[]) as bootstrap, \
                mock.patch("bol.gui.gui") as window:
            cli.main()

        bootstrap.assert_called_once_with()
        window.assert_called_once_with()

    def test_an_installed_toolkit_is_not_reinstalled_on_every_launch(self):
        # pip must not be reached for a toolkit that is already there.
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", "gui"]), \
                mock.patch.dict(os.environ, {"DISPLAY": ":0"}), \
                mock.patch.object(deps, "have", return_value=True), \
                mock.patch.object(deps, "ensure_gui_deps") as bootstrap, \
                mock.patch("bol.gui.gui") as window:
            cli.main()

        bootstrap.assert_not_called()
        window.assert_called_once_with()

    def test_a_toolkit_that_cannot_be_installed_is_reported_plainly(self):
        output = io.StringIO()
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", "gui"]), \
                mock.patch.dict(os.environ, {"DISPLAY": ":0"}), \
                mock.patch.object(deps, "have", return_value=False), \
                mock.patch.object(deps, "ensure_gui_deps",
                                  return_value=["PySide6"]), \
                contextlib.redirect_stdout(output), \
                self.assertRaises(SystemExit) as exited:
            cli.main()

        self.assertEqual(exited.exception.code, 1)
        self.assertIn("PySide6", output.getvalue())

    def test_a_qt_library_the_host_lacks_is_named_rather_than_raised(self):
        # Issue #205: the AppImage on NixOS reported the launcher as a
        # traceback out of `from PySide6.QtCore import ...`. The loader says
        # exactly which library it could not open; say it back.
        refused = ImportError("libzstd.so.1: cannot open shared object file: "
                              "No such file or directory")
        real_import = builtins.__import__

        def without_qt(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "gui" or name.endswith("bol.gui"):
                raise refused
            return real_import(name, globals, locals, fromlist, level)

        output = io.StringIO()
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", "gui"]), \
                mock.patch.dict(os.environ, {"DISPLAY": ":0"}), \
                mock.patch.object(deps, "ensure_gui_deps", return_value=[]), \
                mock.patch.object(builtins, "__import__", without_qt), \
                contextlib.redirect_stdout(output), \
                self.assertRaises(SystemExit) as exited:
            cli.main()

        self.assertEqual(exited.exception.code, 1)
        self.assertIn("libzstd.so.1", output.getvalue())
        self.assertNotIn("Traceback", output.getvalue())

    def test_a_library_qt_core_links_is_named_with_its_package(self):
        # A stock openSUSE has no libgthread-2_0-0: a PyPI PySide6 then fails
        # its very first import, and from a menu nobody saw why.
        refused = ImportError("libgthread-2.0.so.0: cannot open shared object "
                              "file: No such file or directory")
        real_import = builtins.__import__

        def without_qt(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "gui" or name.endswith("bol.gui"):
                raise refused
            return real_import(name, globals, locals, fromlist, level)

        output = io.StringIO()
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", "gui"]), \
                mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0",
                                             "XDG_SESSION_TYPE": "wayland",
                                             "QT_QPA_PLATFORM": ""}), \
                mock.patch.object(deps, "have", return_value=True), \
                mock.patch.object(deps, "fill_qt_library_gaps",
                                  return_value=[]) as filled, \
                mock.patch.object(deps, "missing_qt_libraries",
                                  return_value=["libgthread-2.0.so.0",
                                                "libxcb-shape.so.0"]), \
                mock.patch("shutil.which",
                           side_effect=lambda name: "/usr/bin/zypper"
                           if name == "zypper" else None), \
                mock.patch.object(builtins, "__import__", without_qt), \
                mock.patch.object(cli, "IS_TTY", False), \
                mock.patch.object(cli, "desktop_notify") as notified, \
                contextlib.redirect_stdout(output), \
                self.assertRaises(SystemExit) as exited:
            cli.main()
        self.assertEqual(exited.exception.code, 1)
        filled.assert_called_once_with()
        # Both at once: the loader only ever names the first.
        self.assertIn("libgthread-2.0.so.0 and libxcb-shape.so.0",
                      output.getvalue())
        self.assertIn("sudo zypper install libgthread-2_0-0 libxcb-shape0",
                      output.getvalue())
        self.assertIn("libgthread-2.0.so.0", notified.call_args[0][0])

    def test_an_x11_plugin_qt_would_abort_on_is_named_first(self):
        # Stock Ubuntu and Mint have no libxcb-cursor0: Qt's xcb plugin then
        # aborts the process, with nothing on screen from a menu launch.
        output = io.StringIO()
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", "gui"]), \
                mock.patch.dict(os.environ, {"DISPLAY": ":0",
                                             "XDG_SESSION_TYPE": "x11",
                                             "QT_QPA_PLATFORM": ""}), \
                mock.patch.object(deps, "ensure_gui_deps", return_value=[]), \
                mock.patch.object(deps, "have", return_value=True), \
                mock.patch.object(deps, "xcb_plugin_missing_library",
                                  return_value="libxcb-cursor.so.0"), \
                mock.patch.object(deps, "install_hint",
                                  return_value="sudo apt install libxcb-cursor0"), \
                mock.patch.object(deps, "missing_qt_libraries",
                                  return_value=["libxcb-cursor.so.0"]), \
                mock.patch.object(cli, "IS_TTY", False), \
                mock.patch.object(cli, "desktop_notify") as notified, \
                mock.patch("bol.gui.gui") as window, \
                contextlib.redirect_stdout(output), \
                self.assertRaises(SystemExit) as exited:
            cli.main()
        self.assertEqual(exited.exception.code, 1)
        self.assertIn("sudo apt install libxcb-cursor0", output.getvalue())
        self.assertIn("libxcb-cursor.so.0", notified.call_args[0][0])
        window.assert_not_called()

    def test_a_wayland_session_is_not_held_back_by_the_x11_plugin(self):
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", "gui"]), \
                mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-0",
                                             "XDG_SESSION_TYPE": "wayland"}), \
                mock.patch.object(deps, "have", return_value=True), \
                mock.patch.object(cli, "_apply_gui_display_backend"), \
                mock.patch.object(deps, "xcb_plugin_missing_library",
                                  return_value="libxcb-cursor.so.0") as probe, \
                mock.patch("bol.gui.gui") as window:
            os.environ.pop("QT_QPA_PLATFORM", None)
            cli.main()
        probe.assert_not_called()
        window.assert_called_once_with()

    def test_a_gui_import_failure_of_our_own_making_still_raises(self):
        # Only the loader's "cannot open shared object file" is answered with
        # a system library to install; a broken import inside bol.gui is a bug
        # here and must keep its traceback.
        real_import = builtins.__import__

        def broken_gui(name, globals=None, locals=None, fromlist=(), level=0):
            if name == "gui" or name.endswith("bol.gui"):
                raise ImportError("cannot import name 'QToolButton'")
            return real_import(name, globals, locals, fromlist, level)

        with mock.patch.object(sys, "argv", ["bedrock-on-linux", "gui"]), \
                mock.patch.dict(os.environ, {"DISPLAY": ":0"}), \
                mock.patch.object(deps, "ensure_gui_deps", return_value=[]), \
                mock.patch.object(builtins, "__import__", broken_gui), \
                self.assertRaises(ImportError):
            cli.main()


class InjectCommandTests(unittest.TestCase):
    """`inject` loads extra DLLs without touching the automatic one."""

    def _main(self, *argv):
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", *argv]), \
                mock.patch.object(cli, "ok"):
            cli.main()

    def test_each_dll_is_injected_in_order(self):
        with mock.patch("bol.inject.run_injector",
                        side_effect=lambda dll: Path(dll).name) as inject, \
                mock.patch("bol.inject._await_injection_moment") as moment:
            self._main("inject", "/a/first.dll", "/b/second.dll")
        self.assertEqual([c.args[0] for c in inject.call_args_list],
                         ["/a/first.dll", "/b/second.dll"])
        # Without --wait the game is expected to be at its menu already.
        moment.assert_not_called()

    def test_wait_holds_for_the_menu_of_the_running_game(self):
        with mock.patch("bol.prefix._mc_running", return_value=True), \
                mock.patch.object(cli, "_game_started_at",
                                  return_value=1234.0), \
                mock.patch("bol.inject._await_injection_moment",
                           return_value=True) as moment, \
                mock.patch("bol.inject.run_injector",
                           return_value="x.dll") as inject:
            self._main("inject", "--wait", "/a/x.dll")
        # Markers older than this game's start belong to an earlier session.
        moment.assert_called_once_with(0, 1234.0)
        inject.assert_called_once_with("/a/x.dll")

    def test_wait_reports_a_game_that_exits_before_its_menu(self):
        output = io.StringIO()
        with mock.patch("bol.prefix._mc_running", return_value=True), \
                mock.patch.object(cli, "_game_started_at", return_value=None), \
                mock.patch("bol.inject._await_injection_moment",
                           return_value=False), \
                mock.patch("bol.inject.run_injector") as inject, \
                contextlib.redirect_stdout(output), \
                contextlib.redirect_stderr(output), \
                self.assertRaises(SystemExit) as exited:
            self._main("inject", "--wait", "/a/x.dll")
        self.assertEqual(exited.exception.code, 1)
        self.assertIn("exited before its main menu", output.getvalue())
        inject.assert_not_called()

    def test_wait_gives_up_on_a_game_that_never_starts(self):
        output = io.StringIO()
        with mock.patch("bol.prefix._mc_running", return_value=False), \
                mock.patch("bol.inject.run_injector") as inject, \
                contextlib.redirect_stdout(output), \
                contextlib.redirect_stderr(output), \
                self.assertRaises(SystemExit):
            self._main("inject", "--wait", "--timeout", "0", "/a/x.dll")
        self.assertIn("did not start", output.getvalue())
        inject.assert_not_called()

    def test_game_start_time_comes_from_the_game_process(self):
        stat = "4242 (Minecraft.Windo) S " + " ".join(
            ["0"] * 18 + ["5000"] + ["0"] * 10)
        files = {
            "/proc/stat": "cpu 1 2 3\nbtime 1000\n",
            "/proc/4242/stat": stat,
        }

        def read_text(path, *a, **k):
            return files[str(path)]

        with mock.patch("bol.prefix.active_prefix", return_value=Path("/p")), \
                mock.patch("bol.prefix.prefix_processes",
                           return_value=[4242]), \
                mock.patch.object(Path, "read_text", read_text), \
                mock.patch.object(Path, "read_bytes",
                                  return_value=b"Z:\\Minecraft.Windows.exe\0"), \
                mock.patch.object(os, "sysconf", return_value=100):
            self.assertEqual(cli._game_started_at(), 1000 + 5000 / 100)


if __name__ == "__main__":
    unittest.main()
