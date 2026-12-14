"""`bedrock-on-linux update`: a launcher update is installed on a yes only.

Without a terminal to ask in -- a script, a cron job, output sent to a
file -- it used to install unasked.
"""
# SPDX-License-Identifier: MIT

import argparse
import contextlib
import io
import unittest
from unittest import mock

from bol import cli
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


if __name__ == "__main__":
    unittest.main()
