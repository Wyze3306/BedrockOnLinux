"""The Windows programs committed in bol/ come from src/ (#560).

CI builds them again and compares the bytes (scripts/build-windows-helpers.sh
--check). These hold what that check rests on: that it covers every binary the
repository holds, and that none carries something only one build would have.
"""
# SPDX-License-Identifier: MIT

import re
import struct
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "build-windows-helpers.sh"
# What a compiled program or library starts with: PE, ELF.
_COMPILED = (b"MZ", b"\x7fELF")


def _compiled_files():
    found = []
    for path in sorted((ROOT / "bol").rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            with open(path, "rb") as handle:
                if handle.read(4).startswith(_COMPILED):
                    found.append(path)
    return found


class WindowsHelperTests(unittest.TestCase):
    def test_every_binary_is_built_and_compared_by_the_script(self):
        script = SCRIPT.read_text(encoding="utf-8")
        compared = re.search(r"^for name in (.+); do$", script, re.M)
        self.assertEqual(sorted(compared.group(1).split()),
                         [path.name for path in _compiled_files()])

    def test_every_binary_has_its_source_and_says_where_it_comes_from(self):
        docs = (ROOT / "docs" / "BUILD.md").read_text(encoding="utf-8")
        for path in _compiled_files():
            with self.subTest(file=path.name):
                source = ROOT / "src" / f"{path.stem}.c"
                self.assertIn("Build: scripts/build-windows-helpers.sh",
                              source.read_text(encoding="utf-8"))
                self.assertIn(f"`bol/{path.name}` | `src/{source.name}`", docs)

    def test_no_binary_carries_the_time_it_was_built(self):
        for path in _compiled_files():
            with self.subTest(file=path.name):
                blob = path.read_bytes()
                header = struct.unpack_from("<I", blob, 0x3C)[0]
                self.assertEqual(blob[header:header + 4], b"PE\0\0")
                self.assertEqual(
                    struct.unpack_from("<I", blob, header + 8)[0], 0)

    def test_ci_and_the_packages_run_the_check(self):
        for name in ("ci.yml", "build-app.yml"):
            with self.subTest(workflow=name):
                workflow = (ROOT / ".github" / "workflows" / name).read_text(
                    encoding="utf-8")
                self.assertIn("scripts/build-windows-helpers.sh --check",
                              workflow)


if __name__ == "__main__":
    unittest.main()
