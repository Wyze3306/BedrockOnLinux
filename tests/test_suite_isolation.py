"""The suite never works in the developer's own data folder (see conftest)."""
# SPDX-License-Identifier: MIT

import os
import tempfile
import unittest
from pathlib import Path

from bol import auth, config, xodus


class SuiteIsolationTests(unittest.TestCase):
    def test_every_data_path_is_in_the_suites_throwaway_folder(self):
        # A sign-out test that forgot to patch the Xbox Live home once ran
        # the real xodus-cli logout there and signed the developer out.
        home = Path(os.environ["BOL_HOME"]).resolve()
        self.assertTrue(home.name.startswith("bol-tests-"), home)
        self.assertTrue(
            home.is_relative_to(Path(tempfile.gettempdir()).resolve()), home)
        for path in (config.DATA, config.LOGS, config.XBL_XODUS_HOME,
                     config.XODUS_BIN, auth.DATA, auth.LOGS, auth.MSA_DIR,
                     auth.XBL_XODUS_HOME, auth.XODUS_BIN, xodus.XODUS_KEYRING):
            self.assertTrue(Path(path).resolve().is_relative_to(home), path)


if __name__ == "__main__":
    unittest.main()
