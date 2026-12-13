"""`bedrock-on-linux doctor` says where the launcher keeps everything (#458)."""
# SPDX-License-Identifier: MIT

import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import doctor


class DataFolderSummaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp))
        self.default = self.tmp / "share" / "bedrock-on-linux"
        self.pointer = self.tmp / "config" / "bedrock-on-linux" / \
            "install_location"
        self.legacy = self.tmp / "home-config" / "bedrock-on-linux" / \
            "install_location"

    def summary(self, data, environ=None):
        return doctor.data_folder_summary(
            environ=environ or {}, data=data, default=self.default,
            pointers=(self.pointer, self.legacy))

    def test_the_default_folder_is_named_plainly(self):
        self.assertEqual(self.summary(self.default), str(self.default))

    def test_a_moved_folder_names_the_pointer_in_the_config_folder(self):
        moved = self.tmp / "games" / "bol"
        self.pointer.parent.mkdir(parents=True)
        self.pointer.write_text(str(moved))
        line = self.summary(moved)
        self.assertTrue(line.startswith(str(moved)))
        self.assertIn(str(self.pointer), line)

    def test_an_older_launchers_pointer_is_the_one_named(self):
        moved = self.tmp / "games" / "bol"
        self.legacy.parent.mkdir(parents=True)
        self.legacy.write_text(str(moved))
        self.assertIn(str(self.legacy), self.summary(moved))

    def test_bol_home_says_it_chose_the_folder(self):
        chosen = self.tmp / "elsewhere"
        line = self.summary(chosen, environ={"BOL_HOME": str(chosen)})
        self.assertEqual(line, f"{chosen} (set by BOL_HOME)")

    def test_doctor_prints_it_first(self):
        output = io.StringIO()
        with mock.patch.object(doctor, "data_folder_summary",
                               return_value="/somewhere/bedrock-on-linux"), \
                mock.patch.object(doctor, "info"), \
                mock.patch.object(doctor, "hostarch") as hostarch, \
                contextlib.redirect_stdout(output):
            hostarch.summary.side_effect = RuntimeError("stop here")
            with self.assertRaises(RuntimeError):
                doctor.doctor()
        first = output.getvalue().splitlines()[0]
        self.assertEqual(
            first, "  data folder  : /somewhere/bedrock-on-linux")


if __name__ == "__main__":
    unittest.main()
