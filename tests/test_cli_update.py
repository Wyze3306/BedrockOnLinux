"""`bedrock-on-linux update`: a launcher update is installed on a yes only.

Without a terminal to ask in -- a script, a cron job, output sent to a
file -- it used to install unasked.
"""
# SPDX-License-Identifier: MIT

import argparse
import contextlib
import io
import json
import os
import socket
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from bol import cli, update, util
from bol.config import SELF_REPO
from bol.log import BolError

REL = {"version": "3.0.1", "tag": "v3.0.1",
       "url": "https://example.invalid/v3.0.1", "assets": []}


class UpdateCommandTests(unittest.TestCase):
    def run_command(self, kind="file", stdout_tty=False, stdin_tty=False,
                    answers=(), **flags):
        args = argparse.Namespace(channel=None, data_only=False, **flags)
        stdin = mock.Mock()
        stdin.isatty.return_value = stdin_tty
        self.ask = mock.Mock(side_effect=list(answers))
        self.install = mock.Mock(return_value=("ok", "Updated to v3.0.1."))
        with mock.patch("bol.netpolicy.decided", return_value=True), \
                mock.patch("bol.feed.refresh", return_value=("current", "")), \
                mock.patch.object(cli, "check_for_update", return_value=REL), \
                mock.patch.object(cli, "update_kind", return_value=kind), \
                mock.patch.object(cli, "self_update", self.install), \
                mock.patch.object(cli, "IS_TTY", stdout_tty), \
                mock.patch.object(cli.sys, "stdin", stdin), \
                mock.patch("builtins.input", self.ask), \
                contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            cli._cmd_update(args)

    def test_without_a_terminal_nothing_is_installed_unasked(self):
        with self.assertRaises(BolError) as raised:
            self.run_command()
        self.assertEqual(str(raised.exception), (
            "v3.0.1 was not installed: there is no terminal to ask you in. "
            "To install it without being asked: bedrock-on-linux update "
            "--yes"))
        self.install.assert_not_called()

    def test_yes_installs_without_a_terminal(self):
        self.run_command(yes=True)
        self.install.assert_called_once_with(REL)
        self.ask.assert_not_called()

    def test_output_to_a_file_is_no_terminal_to_ask_in(self):
        # input() would have written its question into the file.
        with self.assertRaises(BolError):
            self.run_command(stdin_tty=True)
        self.install.assert_not_called()

    def test_input_from_a_pipe_is_no_answer(self):
        with self.assertRaises(BolError):
            self.run_command(stdout_tty=True)
        self.install.assert_not_called()
        self.ask.assert_not_called()

    def test_a_terminal_is_still_asked(self):
        self.run_command(stdout_tty=True, stdin_tty=True, answers=["n"])
        self.install.assert_not_called()
        self.run_command(stdout_tty=True, stdin_tty=True, answers=["y"])
        self.install.assert_called_once_with(REL)

    def test_an_install_nobody_replaces_still_says_who_updates_it(self):
        for kind in ("git", "system", "flatpak", "nix"):
            with self.subTest(kind):
                self.run_command(kind=kind)
                self.install.assert_called_once_with(REL)


class _Answer(io.BytesIO):
    """What urlopen() returns: a body, and the address it came from."""

    def __init__(self, url, body=b""):
        super().__init__(body)
        self.url = url

    def geturl(self):
        return self.url


class NoApiTests(unittest.TestCase):
    """GitHub's API answers sixty requests an hour for one address."""

    BASE = f"https://github.com/{SELF_REPO}/releases"
    LISTING = ("a" * 64 + "  BedrockOnLinux-9.0.1-x86_64.AppImage\n"
               + "b" * 64 + " *bedrock-on-linux-9.0.1.pyz\n"
               + "not a line of the list\n").encode()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.cache = Path(folder.name)
        self.tag = "v9.0.1"
        self.page_fails = None
        for patch in (
                mock.patch.object(util, "CACHE", self.cache),
                mock.patch("bol.feed.launcher_release", return_value=None),
                mock.patch("bol.netpolicy.channel", return_value="stable"),
                mock.patch("urllib.request.urlopen", self.answer)):
            patch.start()
            self.addCleanup(patch.stop)

    def answer(self, request, timeout=None):
        url = request.full_url
        self.assertEqual(request.get_method(), "GET")
        if url.startswith("https://api.github.com/"):
            raise urllib.error.HTTPError(
                url, 403, "rate limit exceeded", {}, None)
        if self.page_fails:
            raise self.page_fails
        if url == f"{self.BASE}/latest":
            return _Answer(f"{self.BASE}/tag/{self.tag}")
        self.assertEqual(
            url, f"{self.BASE}/download/v9.0.1/"
                 "BedrockOnLinux-9.0.1-SHA256SUMS")
        return _Answer("https://files.example.invalid/x", self.LISTING)

    def test_the_releases_page_answers_when_the_api_refuses(self):
        rel = update.check_for_update()
        self.assertEqual((rel["version"], rel["tag"]), ("9.0.1", "v9.0.1"))
        self.assertEqual(update._asset(rel, ".pyz"), (
            f"{self.BASE}/download/v9.0.1/bedrock-on-linux-9.0.1.pyz",
            "bedrock-on-linux-9.0.1.pyz", "b" * 64))
        self.assertEqual(update._expected_sha256(
            rel, "BedrockOnLinux-9.0.1-x86_64.AppImage"), "a" * 64)
        self.assertEqual(len(rel["assets"]), 2)

    def test_an_answer_of_another_day_is_not_todays(self):
        kept = self.cache / (
            f"releases_latest_{SELF_REPO.replace('/', '_')}.json")
        kept.write_text(json.dumps({"tag_name": "v0.0.1", "assets": []}))
        os.utime(kept, (1, 1))
        self.assertEqual(update.check_for_update()["version"], "9.0.1")

    def test_the_prerelease_channel_takes_no_old_answer_either(self):
        kept = util._releases_cache(SELF_REPO, 100)
        kept.write_text(json.dumps([{"tag_name": "v0.0.1", "assets": []}]))
        os.utime(kept, (1, 1))
        with self.assertRaises(urllib.error.HTTPError):
            update.check_for_update("prerelease", raise_errors=True)

    def test_a_page_that_names_no_release_gives_the_apis_own_refusal(self):
        self.tag = "nightly"
        with self.assertRaises(urllib.error.HTTPError) as raised:
            update.check_for_update(raise_errors=True)
        self.assertEqual(raised.exception.code, 403)
        self.assertIsNone(update.check_for_update())

    def test_the_command_never_calls_a_failed_check_up_to_date(self):
        self.page_fails = urllib.error.URLError(
            socket.gaierror(-2, "Name or service not known"))
        said = io.StringIO()
        args = argparse.Namespace(channel=None, data_only=False, yes=True)
        with mock.patch("bol.netpolicy.decided", return_value=True), \
                mock.patch("bol.feed.refresh", return_value=("current", "")), \
                contextlib.redirect_stdout(said), \
                contextlib.redirect_stderr(said), \
                self.assertRaises(BolError) as raised:
            cli._cmd_update(args)
        self.assertIn("Could not check for a launcher update.",
                      str(raised.exception))
        self.assertNotIn("up to date", said.getvalue())


if __name__ == "__main__":
    unittest.main()
