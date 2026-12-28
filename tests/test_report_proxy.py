"""The report names the network proxy the launcher found and uses (#506, #498).

Since 3.0.2 the launcher finds a proxy on its own and sends the sign-in, the
downloads and the game's environment through it. No report said so.
"""
# SPDX-License-Identifier: MIT

import os
import unittest
from unittest import mock

from bol import proxy, report


class ReportNamesTheProxyTests(unittest.TestCase):
    def test_a_found_proxy_is_named_without_its_password(self):
        found = proxy.DetectedProxy(
            http="http://someone:secret@127.0.0.1:7890",
            https="http://someone:secret@127.0.0.1:7890", source="kde")
        line = report._proxy_line({}, found)
        self.assertEqual(line, "http proxy on this computer, port 7890 "
                               "(found in KDE's proxy settings)")
        self.assertNotIn("secret", line)
        self.assertNotIn("someone", line)

    def test_none_and_turned_off(self):
        # The setting decides here, not conftest's switch for the suite.
        shell = mock.patch.dict(os.environ)
        shell.start()
        self.addCleanup(shell.stop)
        os.environ.pop(proxy.ENV, None)
        nothing = proxy.DetectedProxy(source="none")
        self.assertEqual(report._proxy_line({}, nothing), "none")
        self.assertEqual(
            report._proxy_line({proxy.SETTING: False}, nothing),
            "none (finding one is turned off)")

    def test_the_settings_section_carries_it(self):
        found = proxy.DetectedProxy(https="http://proxy.example:3128",
                                    source="gnome")
        with mock.patch.object(proxy, "current_status", return_value=found):
            text = report._collect_settings({})
        self.assertIn("network proxy", text)
        self.assertIn("proxy.example:3128 (found in GNOME's proxy settings)",
                      text)


if __name__ == "__main__":
    unittest.main()
