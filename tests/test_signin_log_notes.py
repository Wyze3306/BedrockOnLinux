"""The sign-in log line #506 read as "waiting for a host that does not exist".

xodus-cli notes each host call of Microsoft's page that its window does not
answer. On a sign-in that went on to finish, the note is noise; in a report
it read as the reason sign-in broke.
"""
# SPDX-License-Identifier: MIT

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import auth, xodus


class SignInLogTests(unittest.TestCase):
    """The line #506 read as "waiting for a host that does not exist"."""

    host_call = ("Sign-in page is waiting on CloudExperienceHost.Telemetry."
                 "logEvent, which this host does not answer")
    pages = ["Sign-in page loaded: https://login.live.com/ppsecure/post.srf"]

    def _recorded(self, outcome):
        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(auth, "LOGS", Path(td)):
            auth._record_xbl_login(self.pages + [self.host_call], outcome)
            return (Path(td) / auth.XBL_LOGIN_LOG_NAME).read_text()

    def test_a_finished_sign_in_says_it_was_harmless(self):
        text = self._recorded("linked")
        self.assertNotIn("does not answer", text)
        self.assertIn("CloudExperienceHost.Telemetry.logEvent", text)
        self.assertIn("harmless: the sign-in finished", text)
        self.assertIn(self.pages[0], text)

    def test_an_unfinished_one_keeps_what_it_was_waiting_on(self):
        self.assertIn(self.host_call, self._recorded("not linked (exit 1)"))

    def test_the_download_sign_in_log_too(self):
        lines = xodus.finished_sign_in_lines(
            ["\x1b[2m" + self.host_call + "\x1b[0m", "Login successful"])
        self.assertNotIn("does not answer", "\n".join(lines))
        self.assertEqual(lines[1], "Login successful")


if __name__ == "__main__":
    unittest.main()
