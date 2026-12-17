"""A system error is said as what was being done, never as a bare errno.

"[Errno 38] Function not implemented" was the whole of what PLAY said in
#502: the OSError's own str(), in the error box and in the report. It names
neither what was being done nor what to do about it.
"""
# SPDX-License-Identifier: MIT

import contextlib
import errno
import io
import sys
import unittest
import urllib.error
from unittest import mock

from bol import cli, gui
from bol.log import BolError, doing, failure_message
from tests.guiharness import qt_app

_ENOSYS = "[Errno 38] Function not implemented"


def _enosys(path=None):
    return OSError(errno.ENOSYS, "Function not implemented",
                   *((path,) if path else ()))


class FailureMessageTests(unittest.TestCase):

    def test_a_system_error_is_a_sentence_naming_the_work(self):
        message = failure_message(_enosys("/run/user/1000/doc/ab12/.lock"),
                                  "preparing Minecraft")
        self.assertNotIn("[Errno", message)
        self.assertTrue(message.startswith(
            "Could not finish preparing Minecraft: the system answered "
            "“Function not implemented” (ENOSYS) for "
            "/run/user/1000/doc/ab12/.lock."), message)
        # What it means, beyond the system's words.
        self.assertIn("does not support it", message)

    def test_with_nothing_named_it_is_still_a_sentence(self):
        message = failure_message(_enosys())
        self.assertNotIn("[Errno", message)
        self.assertIn("“Function not implemented” (ENOSYS)", message)

    def test_the_innermost_step_names_it(self):
        with self.assertRaises(OSError) as caught:
            with doing("starting Minecraft"):
                with doing("locking this profile's files"):
                    raise _enosys()
        message = failure_message(caught.exception, "preparing Minecraft")
        self.assertIn("Could not finish locking this profile's files:",
                      message)

    def test_a_full_drive_says_so(self):
        message = failure_message(
            OSError(errno.ENOSPC, "No space left on device", "/games/x"),
            "installing Minecraft")
        self.assertIn("(ENOSPC) for /games/x. The drive is full", message)

    def test_words_of_its_own_are_kept(self):
        self.assertEqual(
            failure_message(TimeoutError("TLS handshake timed out after 10s"),
                            "signing in"),
            "Could not finish signing in: TLS handshake timed out after 10s.")
        # With nothing named, exactly as before: the caller frames them.
        self.assertEqual(failure_message(OSError("Network is unreachable")),
                         "Network is unreachable")
        self.assertEqual(failure_message(BolError("Sign in first."), "x"),
                         "Sign in first.")
        self.assertEqual(failure_message(RuntimeError("boom"), "x"), "boom")

    def test_a_busy_server_is_said_as_busy(self):
        error = urllib.error.HTTPError(
            "https://github.com/x/y/releases/download/v1/a.tar.xz", 503,
            "Service Unavailable", {}, None)
        message = failure_message(error, "downloading the engine")
        self.assertEqual(
            message, "Could not finish downloading the engine: github.com is "
                     "busy right now (HTTP 503). Nothing is wrong on this "
                     "computer: try again later.")


class PlayTests(unittest.TestCase):
    """What the player is shown when PLAY ends on one."""

    def _play(self, error):
        qt_app()
        worker = gui.LaunchWorker({"edition": None, "tag": "1.26.70.3"})
        shown = []
        for signal in (worker.failed, worker.fixable_failure):
            signal.connect(shown.append)
        with mock.patch.object(gui, "setup_or_join", side_effect=error):
            worker.run()
        self.assertEqual(len(shown), 1, shown)
        return shown[0]

    def test_the_launcher_window_says_what_failed(self):
        message = self._play(_enosys())
        self.assertNotEqual(message, _ENOSYS)
        self.assertNotIn("[Errno", message)
        self.assertIn("Could not finish preparing Minecraft", message)
        self.assertIn("ENOSYS", message)

    def test_the_step_it_ended_in_is_named(self):
        def setup(*_args, **_kwargs):
            with doing("checking whether this profile's game is already "
                       "running"):
                raise _enosys()

        qt_app()
        worker = gui.LaunchWorker({"edition": None, "tag": "1.26.70.3"})
        shown = []
        worker.failed.connect(shown.append)
        with mock.patch.object(gui, "setup_or_join", side_effect=setup):
            worker.run()
        self.assertEqual(len(shown), 1, shown)
        self.assertTrue(shown[0].startswith(
            "Could not finish checking whether this profile's game is "
            "already running:"), shown[0])

    def test_the_terminal_says_what_failed(self):
        output = io.StringIO()
        with mock.patch.object(sys, "argv", ["bedrock-on-linux", "setup"]), \
                mock.patch.object(cli, "do_setup", side_effect=_enosys()), \
                contextlib.redirect_stdout(output), \
                contextlib.redirect_stderr(output), \
                self.assertRaises(SystemExit) as ended:
            cli.main()
        self.assertEqual(ended.exception.code, 1)
        printed = output.getvalue()
        self.assertIn("Could not finish the 'setup' command: the system "
                      "answered “Function not implemented” (ENOSYS)", printed)
        self.assertNotIn(_ENOSYS, printed)


if __name__ == "__main__":
    unittest.main()
