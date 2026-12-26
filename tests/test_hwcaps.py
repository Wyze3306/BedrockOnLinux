"""A system that keeps a second C library for newer processors (#561)."""
# SPDX-License-Identifier: MIT

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import hwcaps, prefix

# /proc/cpuinfo of an i5-3210M, the processor of the report: AVX, no AVX2.
IVY_BRIDGE = (
    "fpu vme de pse tsc msr pae mce cx8 sse sse2 ht syscall nx lm pni "
    "pclmulqdq vmx ssse3 cx16 sse4_1 sse4_2 popcnt aes xsave avx f16c rdrand "
    "lahf_lm pti fsgsbase smep erms")
HASWELL = IVY_BRIDGE + " abm avx2 bmi1 bmi2 fma movbe"

# The end of the report's native-login.log.
REFUSED = (
    "INFO: Running 'steamrt3' using runtime 'host'\n"
    "/usr/lib/pressure-vessel/overrides/lib/x86_64-linux-gnu/libc.so.6: CPU "
    "ISA level is lower than required\n")


class HwcapsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def _cpuinfo(self, *flags):
        path = self.root / "cpuinfo"
        path.write_text("".join(
            f"processor\t: {n}\nmodel name\t: x\nflags\t\t: {line}\n\n"
            for n, line in enumerate(flags)), encoding="ascii")
        return path

    def _libraries(self, *levels, name="lib64"):
        folder = self.root / name
        for where in (folder, *(folder / "glibc-hwcaps" / level
                                for level in levels)):
            where.mkdir(parents=True, exist_ok=True)
            (where / "libc.so.6").write_bytes(b"\x7fELF")
        return str(folder)

    def _dirs(self, folders, *flags):
        return hwcaps.ordinary_library_dirs(folders, self._cpuinfo(*flags))

    def test_a_c_library_this_processor_cannot_run_is_found(self):
        solus = self._libraries("x86-64-v3")
        self.assertEqual(self._dirs([solus], IVY_BRIDGE, IVY_BRIDGE), [solus])

    def test_one_it_can_run_changes_nothing(self):
        solus = self._libraries("x86-64-v2", "x86-64-v3")
        self.assertEqual(self._dirs([solus], HASWELL, HASWELL), [])
        self.assertEqual(self._dirs([solus], HASWELL, IVY_BRIDGE), [solus])

    def test_a_system_with_one_c_library_changes_nothing(self):
        plain = self._libraries()
        # Other libraries may come in several builds; the container starts.
        zlib = Path(plain) / "glibc-hwcaps/x86-64-v3"
        zlib.mkdir(parents=True)
        (zlib / "libz.so.1").write_bytes(b"\x7fELF")
        self.assertEqual(
            self._dirs([plain, str(self.root / "none")], IVY_BRIDGE), [])

    def test_a_processor_that_is_not_known_changes_nothing(self):
        solus = self._libraries("x86-64-v3")
        self.assertEqual(self._dirs([solus]), [])
        self.assertEqual(hwcaps.ordinary_library_dirs(
            [solus], self.root / "none"), [])

    def test_the_ordinary_folder_is_searched_first_and_after_the_players(self):
        solus = self._libraries("x86-64-v3")
        cpuinfo = self._cpuinfo(IVY_BRIDGE)
        env = hwcaps.configure({"HOME": "/h"}, [solus], cpuinfo)
        self.assertEqual(env, {"HOME": "/h", "LD_LIBRARY_PATH": solus})
        env = hwcaps.configure({"LD_LIBRARY_PATH": "/mine"}, [solus], cpuinfo)
        self.assertEqual(env["LD_LIBRARY_PATH"].split(os.pathsep),
                         ["/mine", solus])
        again = hwcaps.configure(dict(env), [solus], cpuinfo)
        self.assertEqual(again, env)
        self.assertEqual(
            hwcaps.configure({}, [solus], self._cpuinfo(HASWELL)), {})

    def test_the_command_that_starts_wine_and_the_game_carries_it(self):
        solus = self._libraries("x86-64-v3")
        cpuinfo = self._cpuinfo(IVY_BRIDGE)
        real = hwcaps.ordinary_library_dirs
        with mock.patch.object(
                hwcaps, "ordinary_library_dirs",
                side_effect=lambda *_a: real([solus], cpuinfo)), \
                mock.patch.dict(os.environ), \
                mock.patch.object(prefix, "ensure_umu", return_value="umu"), \
                mock.patch.object(prefix, "proton_path",
                                  return_value=self.root / "engine"), \
                mock.patch.object(prefix, "steam_compat_dir",
                                  return_value=self.root), \
                mock.patch.object(prefix, "info"):
            os.environ.pop("LD_LIBRARY_PATH", None)
            _cmd, env = prefix.proton_umu_cmd("wineboot",
                                              prefix=self.root / "pfx")
        self.assertEqual(env["LD_LIBRARY_PATH"], solus)

    def test_a_container_that_still_got_it_is_explained(self):
        said = hwcaps.problem(REFUSED)
        self.assertIn("C library for newer processors", said)
        self.assertIn("STEAM_HACK_IGNORE_HWCAPS=1 | sudo tee -a "
                      "/etc/environment", said)
        self.assertIn("sudo ldconfig -X", said)
        self.assertEqual(hwcaps.problem(""), "")
        # An engine built for newer processors is not the system's doing.
        self.assertEqual(hwcaps.problem(
            "/data/proton/files/bin/wine: CPU ISA level is lower than "
            "required\n"), "")


if __name__ == "__main__":
    unittest.main()
