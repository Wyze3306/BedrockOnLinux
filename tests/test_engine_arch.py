"""The experimental ARM64EC engine: selection, validation, install, launch.

Every test runs on a fake aarch64 host (platform.machine and the page size
patched), with fake engine trees: there is no ARM machine, and no ARM
engine published, to test against.
"""
# SPDX-License-Identifier: MIT

import hashlib
import io
import json
import os
import shutil
import struct
import sys
import tarfile
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

from bol import (
    config,
    engine_arch,
    fixups,
    gamesetup,
    hostarch,
    launch,
    pe,
    prefix,
    vkd3d,
    wine_registry,
    winegdk,
)
from bol.log import BolError
from tests.test_launch import ReadyLaunchHarness

ARM_REV = "arm64ec-native1"

AMD64, ARM64 = 0x8664, 0xAA64
# What Wine's cryptbase.spec exports; advapi32 forwards the first.
RNG_EXPORTS = ("SystemFunction036", "SystemFunction040", "SystemFunction041")


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _dll(machine, exports):
    """A minimal PE32+ DLL for ``machine`` whose one section is an export
    directory naming ``exports``."""
    d = bytearray(0x400)
    d[0:2] = b"MZ"
    struct.pack_into("<I", d, 0x3C, 0x80)
    d[0x80:0x84] = b"PE\0\0"
    coff = 0x84
    struct.pack_into("<HH", d, coff, machine, 1)
    struct.pack_into("<HH", d, coff + 16, 0xF0, 0x2022)
    opt = coff + 20
    struct.pack_into("<H", d, opt, 0x20B)
    struct.pack_into("<I", d, opt + 108, 16)
    rva, raw = 0x1000, 0x200
    struct.pack_into("<II", d, opt + 112, rva, 0x200)
    section = opt + 0xF0
    d[section:section + 8] = b".edata\0\0"
    struct.pack_into("<IIII", d, section + 8, 0x200, rva, 0x200, raw)
    count = len(exports)
    functions, names = 40, 40 + 4 * count
    ordinals = names + 4 * count
    struct.pack_into("<IIIIII", d, raw + 16, 1, count, count,
                     rva + functions, rva + names, rva + ordinals)
    at = ordinals + 2 * count
    for index, name in enumerate(exports):
        struct.pack_into("<I", d, raw + functions + 4 * index, rva + 0x1F0)
        struct.pack_into("<I", d, raw + names + 4 * index, rva + at)
        struct.pack_into("<H", d, raw + ordinals + 2 * index, index)
        text = name.encode() + b"\0"
        d[raw + at:raw + at + len(text)] = text
        at += len(text)
    return bytes(d)


def _proton_setup_prefix(env):
    """What the engine's proton script does with a prefix it has never
    completed (CompatData.setup_prefix, GE-Proton10 and 11): its Wine
    prefix is $STEAM_COMPAT_DATA_PATH/pfx/, a directory it makes when
    nothing is there, and wineboot fills it. Returns that path."""
    base = env["STEAM_COMPAT_DATA_PATH"] + "/"
    wine_prefix = base + "pfx/"
    os.makedirs(wine_prefix + "drive_c/windows/system32", exist_ok=True)
    for hive in ("system.reg", "user.reg"):
        with open(wine_prefix + hive, "w") as stream:
            stream.write("WINE REGISTRY Version 2\n")
    with open(base + "version", "w") as stream:
        stream.write("11.0-100\n")
    return wine_prefix


class FakeHost:
    """Patch the processor, the page size and glibc for one test."""

    def fake_host(self, machine="aarch64", page=4096, glibc=(2, 41),
                  rev=ARM_REV, environ=None):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch("platform.machine",
                                       return_value=machine))
        stack.enter_context(mock.patch.object(hostarch, "page_size",
                                              return_value=page))
        stack.enter_context(mock.patch.object(engine_arch, "host_glibc",
                                              return_value=glibc))
        stack.enter_context(mock.patch.object(config,
                                              "WINEGDK_ARM64_BUILD_REV", rev))
        env = {key: value for key, value in os.environ.items()
               if key not in (engine_arch.ENV, engine_arch.RUNNER_ENV,
                              "BOL_WINEPREFIX")}
        env.update(environ or {})
        stack.enter_context(mock.patch.dict(os.environ, env, clear=True))
        # Where a failure of the ARM engine is recorded (#455), and the
        # profile's Wine prefix, which none has made yet (#442).
        data = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(mock.patch.object(config, "DATA", Path(data)))
        stack.enter_context(mock.patch.object(
            prefix, "PFX", Path(data) / "compatdata" / "pfx"))
        return stack

    def make_prefix(self, rev=None, maker=None, ready=True):
        """The profile's Wine prefix as an engine left it: complete, or
        what a wineboot that never finished leaves, with its markers."""
        pfx = prefix.PFX
        (pfx / "drive_c/windows/system32").mkdir(parents=True,
                                                 exist_ok=True)
        if ready:
            for hive in ("system.reg", "user.reg"):
                (pfx / hive).write_bytes(b"WINE REGISTRY Version 2\n")
        if rev:
            (pfx / prefix.ENGINE_REV_MARKER).write_text(rev + "\n")
        if maker:
            (pfx / prefix.ENGINE_MAKER_MARKER).write_text(maker + "\n")
        return pfx


class SelectionTests(FakeHost, unittest.TestCase):
    ARM = {engine_arch.SETTING: engine_arch.ARM64EC}
    X86 = {engine_arch.SETTING: engine_arch.X86_64}

    def test_x86_64_host_changes_nothing(self):
        self.fake_host(machine="x86_64")
        self.assertFalse(engine_arch.offered())
        self.assertEqual(engine_arch.active(self.ARM), engine_arch.X86_64)
        self.assertEqual(engine_arch.active({}), engine_arch.X86_64)
        self.assertFalse(hostarch.engine_needs_emulator())

    def test_hidden_without_a_published_engine(self):
        self.fake_host(rev="")
        self.assertFalse(engine_arch.offered())
        self.assertEqual(engine_arch.active(self.ARM), engine_arch.X86_64)
        # No published engine is not something to warn an ARM player about.
        self.assertIsNone(engine_arch.fallback_notice(self.ARM))

    def test_offered_on_4k_aarch64_with_a_pin(self):
        self.fake_host()
        self.assertTrue(engine_arch.offered())
        self.assertEqual(engine_arch.active(self.ARM), engine_arch.ARM64EC)
        self.assertEqual(engine_arch.active(self.X86), engine_arch.X86_64)

    def test_automatic_takes_the_arm_engine_where_it_can_run(self):
        """#455: on a Raspberry Pi the x86-64 engine ran all of Wine through
        box64, which could not start its wineserver, while the ARM engine
        waited in Settings."""
        self.fake_host()
        for settings in ({}, {engine_arch.SETTING: "auto"},
                         {engine_arch.SETTING: "riscv"}):
            self.assertEqual(engine_arch.chosen(settings), engine_arch.AUTO)
            self.assertEqual(engine_arch.active(settings), engine_arch.ARM64EC)
        self.assertFalse(hostarch.engine_needs_emulator())
        self.assertIsNone(engine_arch.fallback_notice({}))

    def test_442_automatic_keeps_the_x86_engine_that_made_the_prefix(self):
        """#442: on an Asahi M3 Max where the ARM engine is offered, a player
        plays on wow64-archs-native31 ("Normal rendering works"). A prefix
        that boots on the ARM engine would not prove the game right on it,
        so Automatic leaves that setup on its engine."""
        self.fake_host()
        self.make_prefix(rev="wow64-archs-native31")
        self.assertEqual(engine_arch.prefix_maker(), engine_arch.X86_64)
        self.assertEqual(engine_arch.chosen({}), engine_arch.AUTO)
        self.assertEqual(engine_arch.active({}), engine_arch.X86_64)
        self.assertTrue(hostarch.engine_needs_emulator())
        self.assertIsNone(engine_arch.fallback_notice({}))
        self.assertIn("Automatic keeps the x86-64 engine that made this "
                      "Wine prefix", engine_arch.summary({}))
        # Chosen in Settings, or for one run, the ARM engine still runs.
        self.assertEqual(engine_arch.active(self.ARM), engine_arch.ARM64EC)
        with mock.patch.dict(os.environ, {engine_arch.ENV: "arm64ec"}):
            self.assertEqual(engine_arch.active({}), engine_arch.ARM64EC)

    def test_a_complete_prefix_older_than_the_markers_is_the_x86_engines(self):
        self.fake_host()
        self.make_prefix()
        self.assertEqual(engine_arch.active({}), engine_arch.X86_64)

    def test_the_x86_engine_that_made_it_stays_after_the_arm_one_ran(self):
        # Chosen in Settings, the ARM engine refreshed the prefix and its
        # revision marker; back on Automatic, the x86-64 engine runs again.
        self.fake_host()
        self.make_prefix(rev=ARM_REV, maker=engine_arch.X86_64)
        self.assertEqual(engine_arch.active({}), engine_arch.X86_64)

    def test_a_new_setup_takes_the_arm_engine(self):
        self.fake_host()
        self.assertIsNone(engine_arch.prefix_maker())
        self.assertEqual(engine_arch.active({}), engine_arch.ARM64EC)

    def test_an_x86_prefix_that_never_came_up_takes_the_arm_engine(self):
        # #455: box64 could not start wineserver, and wineboot never
        # finished the prefix.
        self.fake_host()
        self.make_prefix(ready=False)
        self.assertIsNone(engine_arch.prefix_maker())
        self.assertEqual(engine_arch.active({}), engine_arch.ARM64EC)

    def test_a_prefix_the_arm_engine_made_stays_on_it(self):
        self.fake_host()
        self.make_prefix(rev=ARM_REV)
        self.assertEqual(engine_arch.prefix_maker(), engine_arch.ARM64EC)
        self.assertEqual(engine_arch.active({}), engine_arch.ARM64EC)

    def test_automatic_keeps_the_x86_engine_where_the_arm_one_cannot_run(self):
        for host in ({"glibc": (2, 36)}, {"page": 16384}, {"rev": ""},
                     {"machine": "x86_64"}):
            with self.subTest(**host):
                stack = self.fake_host(**host)
                self.assertEqual(engine_arch.active({}), engine_arch.X86_64)
                # Nothing was asked for, so nothing fell back.
                self.assertIsNone(engine_arch.fallback_notice({}))
                stack.close()

    def test_a_failed_prefix_keeps_the_x86_engine_until_a_new_arm_one(self):
        self.fake_host()
        engine_arch.remember_arm_failure(
            ARM_REV, "wineboot exited with status 1.")
        self.assertEqual(engine_arch.active({}), engine_arch.X86_64)
        # Chosen in Settings, it gives way too, and says why.
        self.assertEqual(engine_arch.active(self.ARM), engine_arch.X86_64)
        notice = engine_arch.fallback_notice(self.ARM)
        self.assertIn(f"The ARM engine ({ARM_REV}) could not create the "
                      "Wine prefix", notice)
        self.assertIn("wineboot exited with status 1.", notice)
        self.assertIn("x86-64 engine instead", notice)
        self.assertIn("could not create the Wine prefix",
                      engine_arch.summary({}))
        # Not a fault of the computer: Settings may still offer it.
        self.assertIsNone(engine_arch.problem(failures=False))
        with mock.patch.object(config, "WINEGDK_ARM64_BUILD_REV",
                               "arm64ec-native9"):
            self.assertEqual(engine_arch.active({}), engine_arch.ARM64EC)
        engine_arch.forget_arm_failure()
        self.assertEqual(engine_arch.active({}), engine_arch.ARM64EC)

    def test_the_x86_engine_chosen_over_a_runnable_arm_one_is_named(self):
        self.fake_host()
        self.assertIn("choose it in Settings",
                      engine_arch.arm_engine_hint(self.X86))
        self.assertIsNone(engine_arch.arm_engine_hint({}))
        self.assertIsNone(engine_arch.arm_engine_hint(self.ARM))
        # Automatic, keeping the x86-64 engine that made the prefix.
        self.make_prefix(rev="wow64-archs-native31")
        self.assertIn("ARM engine", engine_arch.arm_engine_hint({}))
        engine_arch.remember_arm_failure(ARM_REV, "it failed.")
        self.assertIsNone(engine_arch.arm_engine_hint(self.X86))

    def test_large_pages_are_not_offered(self):
        self.fake_host(page=16384)
        self.assertFalse(engine_arch.offered())
        self.assertEqual(engine_arch.active(self.ARM), engine_arch.X86_64)
        self.assertIn("16 KiB", engine_arch.problem())

    def test_old_glibc_falls_back_with_a_reason(self):
        self.fake_host(glibc=(2, 36))
        self.assertTrue(engine_arch.offered())
        self.assertEqual(engine_arch.active(self.ARM), engine_arch.X86_64)
        notice = engine_arch.fallback_notice(self.ARM)
        self.assertIn("glibc 2.41", notice)
        self.assertIn("2.36", notice)
        self.assertIn("x86-64 engine instead", notice)

    def test_umu_runner_does_not_need_the_host_glibc(self):
        self.fake_host(glibc=(2, 36),
                       environ={engine_arch.RUNNER_ENV: "umu"})
        self.assertEqual(engine_arch.active(self.ARM), engine_arch.ARM64EC)

    def test_environment_overrides_the_setting_both_ways(self):
        self.fake_host(environ={engine_arch.ENV: "x86_64"})
        self.assertEqual(engine_arch.active(self.ARM), engine_arch.X86_64)
        with mock.patch.dict(os.environ, {engine_arch.ENV: "arm64ec"}):
            self.assertEqual(engine_arch.active({}), engine_arch.ARM64EC)

    def test_unknown_values_mean_the_default(self):
        self.fake_host(machine="x86_64")
        self.assertEqual(engine_arch.active({engine_arch.SETTING: "riscv"}),
                         engine_arch.X86_64)

    def test_host_glibc_parses_confstr(self):
        with mock.patch("os.confstr", return_value="glibc 2.41"):
            self.assertEqual(engine_arch.host_glibc(), (2, 41))
        with mock.patch("os.confstr", side_effect=ValueError):
            self.assertIsNone(engine_arch.host_glibc())

    def test_engine_for_path_follows_the_tree(self):
        self.fake_host()
        arm = engine_arch.engine_for_path(config.WINEGDK_ARM64_OUT)
        self.assertEqual(arm.arch, engine_arch.ARM64EC)
        self.assertEqual(arm.build_rev, ARM_REV)
        self.assertEqual(arm.asset, f"GDK-Proton-xuser-{ARM_REV}.tar.gz")
        self.assertEqual(arm.host_pe_dir, "files/lib/wine/aarch64-windows")
        x86 = engine_arch.engine_for_path(config.WINEGDK_OUT)
        self.assertEqual(x86.arch, engine_arch.X86_64)
        self.assertIsNone(engine_arch.engine_for_path("/elsewhere"))

    def test_doctor_summary_names_the_engine(self):
        self.fake_host()
        self.assertIn("ARM64EC", engine_arch.summary(self.ARM))
        self.assertIn("FEX-Emu inside the prefix",
                      engine_arch.summary(self.ARM))
        self.assertIn("ARM64EC", engine_arch.summary({}))
        self.assertIn("the ARM engine can run here",
                      engine_arch.summary(self.X86))


class HostArchTests(FakeHost, unittest.TestCase):
    def test_arm_engine_still_needs_binfmt_for_x86_64_helpers(self):
        # A launcher without the aarch64 xodus-cli pin runs the x86-64 one;
        # with it, nothing is left to emulate (tests/test_helpers_arm64.py).
        self.fake_host()
        with mock.patch.object(engine_arch, "active",
                               return_value=engine_arch.ARM64EC), \
                mock.patch.object(config, "XODUS_ARM64_ARCHIVE_SHA256", ""), \
                mock.patch.object(hostarch, "x86_64_emulator",
                                  return_value=None):
            self.assertFalse(hostarch.engine_needs_emulator())
            self.assertEqual(hostarch.x86_64_programs(),
                             ["xodus-cli", "the WebKitGTK sign-in window"])
            problem = hostarch.problem()
            self.assertIn("ARM game engine", problem)
            self.assertNotIn("Minecraft for Windows, Wine", problem)
            self.assertIn("its own FEX-Emu", hostarch.summary())

    def test_x86_engine_on_arm_is_unchanged(self):
        self.fake_host(environ={engine_arch.ENV: engine_arch.X86_64})
        with mock.patch.object(hostarch, "x86_64_emulator",
                               return_value=None):
            self.assertTrue(hostarch.engine_needs_emulator())
            self.assertIn("Minecraft for Windows, Wine and xodus-cli",
                          hostarch.problem())

    def test_muvm_relaunch_still_applies_on_large_pages(self):
        self.fake_host(page=16384)
        with mock.patch.object(hostarch, "muvm", return_value="/usr/bin/muvm"):
            cmd = hostarch.muvm_command(argv=["-m", "bol"], environ={})
        self.assertEqual(cmd[0], "/usr/bin/muvm")


class ArmManifestTests(FakeHost, unittest.TestCase):
    """bol.vkd3d's aarch64 expectations, against a fake ARM engine tree."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)

    def pin(self, stack, variant_hashes, threading_hash):
        for name, value in {
            "REQUIRED_VARIANT_HASHES_ARM64_BUILD_REV": ARM_REV,
            "REQUIRED_ARM64_COMPONENTS": {
                "dxvk": "3.1.1", "vkd3d_ext_dgc": "3.0.1-bol-dgc-arm64x",
                "vkd3d_nv_dgc": "3.0.1-bol-dgc-arm64x"},
            "REQUIRED_ARM64_VKD3D_BASE_COMMIT": "a" * 40,
            "REQUIRED_ARM64_VKD3D_REVERT": "b" * 40,
            "REQUIRED_ARM64_PROTON_BASE_ARCHIVE_SHA256": "c" * 64,
            "REQUIRED_VARIANT_HASHES_ARM64": variant_hashes,
        }.items():
            stack.enter_context(mock.patch.object(vkd3d, name, value))
        stack.enter_context(mock.patch.dict(
            vkd3d.REQUIRED_PINNED_CRITICAL_HASHES,
            {vkd3d.XGAMERUNTIME_THREADING_PATH: threading_hash}))

    def make_arm_engine(self, root, rev=ARM_REV, arch="aarch64",
                        pin=True):
        """A fake ARM64EC engine tree and its manifest; pins it when asked."""
        stack = ExitStack()
        self.addCleanup(stack.close)
        source_manifest = ("critical:" +
                           vkd3d.REQUIRED_WINEGDK_SOURCE_MANIFEST_PATH).encode()
        for name in ("WINEGDK_SOURCE_MANIFEST_SHA256",
                     "WINEGDK_ARM64_SOURCE_MANIFEST_SHA256"):
            stack.enter_context(mock.patch.object(
                vkd3d, name, _digest(source_manifest)))
        root.mkdir(parents=True)
        variants, variant_hashes = {}, {}
        for variant in vkd3d.VARIANTS:
            files = {}
            for relative in vkd3d._variant_relative_paths(
                    variant, vkd3d.ARM64_ARCHES):
                data = (variant + ":" + relative).encode()
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                files[relative] = _digest(data)
            variants[variant] = {"files": files}
            variant_hashes[variant] = dict(files)
        provenance = {
            "winegdk": vkd3d.REQUIRED_WINEGDK_SOURCE_MANIFEST_PATH,
            "vkd3d": "files/share/bedrock-on-linux/vkd3d.env",
            "base": "files/share/bedrock-on-linux/base.env",
        }
        critical_paths = (tuple(vkd3d.REQUIRED_ARM64_CRITICAL_FILE_PATHS)
                          + tuple(provenance.values()))
        for relative in critical_paths:
            path = root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(("critical:" + relative).encode())
        for relative in vkd3d.REQUIRED_ARM64_EXECUTABLE_FILE_PATHS:
            (root / relative).chmod(0o755)
        critical = {relative: _digest((root / relative).read_bytes())
                    for relative in critical_paths}
        if pin:
            self.pin(stack, variant_hashes,
                     critical[vkd3d.XGAMERUNTIME_THREADING_PATH])
        expect = vkd3d.engine_expectations("aarch64")
        manifest = {
            "schema": 1,
            "build_rev": rev,
            "arch": arch,
            "components": dict(expect.components),
            "provenance": {
                "winegdk": {
                    "commit": vkd3d.WINEGDK_SOURCE_COMMIT,
                    "distribution_files": {
                        provenance["winegdk"]: critical[provenance["winegdk"]]},
                },
                "vkd3d_universal": {
                    "base_commit": expect.vkd3d_base_commit,
                    "restored_by_reverting": expect.vkd3d_revert,
                    "distribution_files": {
                        provenance["vkd3d"]: critical[provenance["vkd3d"]]},
                },
                "gdk_proton_base": dict(
                    expect.base_fields,
                    distribution_files={
                        provenance["base"]: critical[provenance["base"]]}),
                "build": {"glibc_max": "2.41"},
            },
            "critical_files": critical,
            "variants": variants,
        }
        (root / "engine-manifest.json").write_text(json.dumps(manifest))
        return manifest

    def test_pinned_arm_engine_validates(self):
        self.fake_host()
        root = self.base / "GDK-Proton-xuser-arm64"
        self.make_arm_engine(root)
        result = vkd3d.validate_engine_manifest(
            root, ARM_REV, enforce_pins=True, arch="aarch64")
        self.assertEqual(result.build_rev, ARM_REV)
        self.assertEqual(len(result.variants[vkd3d.EXT_DGC]), 6)
        self.assertIn("files/lib/wine/aarch64-windows/libarm64ecfex.dll",
                      result.critical_files)

    def test_unpinned_arm_engine_is_refused(self):
        self.fake_host()
        root = self.base / "GDK-Proton-xuser-arm64"
        self.make_arm_engine(root)
        # A launcher that has the revision but not yet its DLL hashes.
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(mock.patch.object(
            vkd3d, "REQUIRED_VARIANT_HASHES_ARM64",
            {vkd3d.EXT_DGC: {}, vkd3d.NV_DGC: {}}))
        with self.assertRaisesRegex(BolError, "no reviewed"):
            vkd3d.validate_engine_manifest(
                root, ARM_REV, enforce_pins=True, arch="aarch64")

    def test_an_engine_never_stands_in_for_the_other(self):
        self.fake_host()
        root = self.base / "GDK-Proton-xuser-arm64"
        self.make_arm_engine(root, arch="x86_64")
        with self.assertRaisesRegex(BolError, "architecture mismatch"):
            vkd3d.validate_engine_manifest(
                root, ARM_REV, enforce_pins=True, arch="aarch64")
        other = self.base / "other"
        self.make_arm_engine(other, rev="wow64-archs-native28")
        with self.assertRaisesRegex(BolError, "architecture mismatch"):
            vkd3d.validate_engine_manifest(other, "wow64-archs-native28")

    def test_missing_fex_dll_is_refused(self):
        self.fake_host()
        root = self.base / "GDK-Proton-xuser-arm64"
        manifest = self.make_arm_engine(root)
        del manifest["critical_files"][
            "files/lib/wine/aarch64-windows/libarm64ecfex.dll"]
        (root / "engine-manifest.json").write_text(json.dumps(manifest))
        with self.assertRaisesRegex(BolError, "libarm64ecfex"):
            vkd3d.validate_engine_manifest(
                root, ARM_REV, enforce_pins=True, arch="aarch64")

    def test_vkd3d_activation_fills_all_three_arch_slots(self):
        self.fake_host()
        root = self.base / "GDK-Proton-xuser-arm64"
        self.make_arm_engine(root)
        variant, changed = vkd3d.prepare_universal_vkd3d(
            root, ARM_REV, environ={}, arch="aarch64")
        self.assertEqual(variant, vkd3d.EXT_DGC)
        self.assertTrue(changed)
        for arch in vkd3d.ARM64_ARCHES:
            for dll in vkd3d.DLL_NAMES:
                self.assertTrue(
                    (root / "files/lib/wine/vkd3d-proton" / arch / dll)
                    .is_file())

    def test_x86_expectations_are_untouched(self):
        expect = vkd3d.engine_expectations("x86_64")
        self.assertEqual(expect.vkd3d_arches, vkd3d.ARCHES)
        self.assertEqual(expect.critical_file_paths,
                         vkd3d.REQUIRED_CRITICAL_FILE_PATHS)
        self.assertEqual(expect.variant_hashes_build_rev,
                         config.WINEGDK_BUILD_REV)
        self.assertIsNone(vkd3d._incomplete_expectations(expect))

    def test_shipped_arm_pins_are_consistent(self):
        self.assertRegex(config.WINEGDK_ARM64_BUILD_REV,
                         r"^arm64ec-native[0-9]+$")
        for pin in (config.WINEGDK_ARM64_ARCHIVE_SHA256,
                    config.WINEGDK_ARM64_PREFIX_SHA256):
            self.assertRegex(pin, r"^([0-9a-f]{64})?$")
        self.assertIsNone(vkd3d._incomplete_expectations(
            vkd3d.engine_expectations("aarch64")))
        self.assertEqual(config.WINEGDK_ARM64_OUT.name,
                         "GDK-Proton-xuser-arm64")
        self.assertEqual(vkd3d.REQUIRED_VARIANT_HASHES_ARM64_BUILD_REV,
                         config.WINEGDK_ARM64_BUILD_REV)


class ArmInstallTests(FakeHost, unittest.TestCase):
    """bol.winegdk picks, downloads and activates the ARM engine."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.proton_dir = self.base / "proton"
        self.cache = self.base / "cache"
        self.settings = {"proton_source": "winegdk",
                         engine_arch.SETTING: engine_arch.ARM64EC}
        self.validator = mock.Mock(name="validate_engine_manifest")
        stack = self.fake_host()
        for name, value in {
            "PROTON_DIR": self.proton_dir,
            "CACHE": self.cache,
            "WINEGDK_OUT": self.proton_dir / "GDK-Proton-xuser",
            "WINEGDK_ARM64_OUT": self.proton_dir / "GDK-Proton-xuser-arm64",
            "WINEGDK_ARM64_BUILD_REV": ARM_REV,
            "WINEGDK_BUILD_REV": "wow64-archs-test",
        }.items():
            stack.enter_context(mock.patch.object(winegdk, name, value))
        stack.enter_context(mock.patch.object(
            winegdk, "load_settings", side_effect=lambda: dict(self.settings)))
        stack.enter_context(mock.patch.object(
            winegdk, "save_settings", side_effect=self.settings.update))
        stack.enter_context(mock.patch.object(winegdk, "patch_proton"))
        stack.enter_context(mock.patch.dict(
            sys.modules, {"bol.vkd3d": mock.Mock(
                validate_engine_manifest=self.validator)}))

    def archive(self, top):
        source = self.base / "src" / top
        (source / "files").mkdir(parents=True)
        (source / "proton").write_text("proton")
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w:gz") as tf:
            tf.add(source, arcname=top)
        shutil.rmtree(self.base / "src")
        return data.getvalue()

    def test_arm_engine_is_downloaded_validated_and_wired(self):
        payload = self.archive("GDK-Proton-xuser-arm64")
        urls = []

        def fake_download(url, dest, *_args, **_kwargs):
            urls.append(url)
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(payload)

        with mock.patch.object(winegdk, "WINEGDK_ARM64_ARCHIVE_SHA256",
                               _digest(payload)), \
                mock.patch.object(winegdk, "download",
                                  side_effect=fake_download):
            out = winegdk.ensure_winegdk()
        self.assertEqual(out, self.proton_dir / "GDK-Proton-xuser-arm64")
        # The launcher's file store first (docs/release-files.md).
        self.assertEqual(urls, [
            f"https://github.com/{config.WINEGDK_PREBUILT_REPO}/releases/"
            f"download/files/GDK-Proton-xuser-{ARM_REV}.tar.gz"])
        self.assertTrue((out / "proton").is_file())
        self.assertEqual(self.settings["proton"], str(out))
        self.assertEqual(self.settings["winegdk_arm64_built"],
                         "prebuilt:" + ARM_REV)
        self.assertEqual(self.validator.call_args.kwargs["arch"], "aarch64")
        self.assertEqual(self.validator.call_args.args[1], ARM_REV)
        # The x86-64 engine's tree was never touched.
        self.assertFalse((self.proton_dir / "GDK-Proton-xuser").exists())

    def test_unavailable_arm_engine_falls_back_to_x86(self):
        x86 = self.archive("GDK-Proton-xuser")

        def fake_download(url, dest, *_args, **_kwargs):
            if "arm64ec" in url:
                raise OSError("404")
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(x86)

        with mock.patch.object(winegdk, "WINEGDK_ARM64_ARCHIVE_SHA256",
                               "0" * 64), \
                mock.patch.object(winegdk, "WINEGDK_ARCHIVE_SHA256",
                                  _digest(x86)), \
                mock.patch.object(winegdk, "download",
                                  side_effect=fake_download), \
                mock.patch.object(winegdk, "warn") as warned:
            out = winegdk.ensure_winegdk()
        self.assertEqual(out, self.proton_dir / "GDK-Proton-xuser")
        self.assertTrue(any("x86-64 engine this time" in str(call)
                            for call in warned.call_args_list))

    def test_cache_keeps_the_current_archive_of_both_engines(self):
        self.cache.mkdir()
        keep_arm = self.cache / f"GDK-Proton-xuser-{ARM_REV}.tar.gz"
        keep_x86 = self.cache / "GDK-Proton-xuser-wow64-archs-test.tar.gz"
        stale = self.cache / "GDK-Proton-xuser-wow64-archs-old.tar.gz"
        for path in (keep_arm, keep_x86, stale):
            path.write_bytes(b"x")
        winegdk._prune_stale_engine_archives(
            winegdk._current_archive_names())
        self.assertTrue(keep_arm.exists())
        self.assertTrue(keep_x86.exists())
        self.assertFalse(stale.exists())


class ArmLaunchTests(FakeHost, unittest.TestCase):
    """bol.prefix starts the ARM engine directly, as umu would have."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.engine = self.base / "proton" / "GDK-Proton-xuser-arm64"
        (self.engine / "files/lib/wine/aarch64-windows").mkdir(parents=True)
        self.pfx = self.base / "compatdata" / "pfx"
        (self.pfx / "drive_c/windows/system32").mkdir(parents=True)
        for hive in ("system.reg", "user.reg"):
            (self.pfx / hive).write_text(
                "WINE REGISTRY Version 2\n;; All keys relative to \\\\Machine\n\n")
        stack = self.fake_host()
        for name, value in {
            "PFX": self.pfx,
            "COMPAT": self.pfx.parent,
            "WINEGDK_ARM64_OUT": self.engine,
            "WINEGDK_ARM64_BUILD_REV": ARM_REV,
            "WINEGDK_OUT": self.base / "proton" / "GDK-Proton-xuser",
        }.items():
            stack.enter_context(mock.patch.object(prefix, name, value))
        stack.enter_context(mock.patch.object(
            prefix, "proton_path", return_value=self.engine))
        stack.enter_context(mock.patch.object(
            prefix, "steam_compat_dir", return_value=self.base / "steam"))
        stack.enter_context(mock.patch.object(
            prefix, "prefix_processes", return_value=[]))
        self.ensure_umu = stack.enter_context(mock.patch.object(
            prefix, "ensure_umu", return_value=self.base / "umu-run"))
        # The login name umu reads from the password database.
        stack.enter_context(mock.patch(
            "pwd.getpwuid", return_value=mock.Mock(pw_name="player")))

    def test_direct_run_carries_umus_environment(self):
        exe = str(self.base / "game" / "Minecraft.Windows.exe")
        with mock.patch.dict(os.environ, {"GAMEID": "umu-1234"}):
            cmd, env = prefix.proton_umu_cmd(exe, prefix=self.pfx)
        self.assertEqual(cmd, [str(self.engine / "proton"), "run", exe])
        self.ensure_umu.assert_not_called()
        self.assertEqual(env["WINEPREFIX"], str(self.pfx))
        self.assertEqual(env["STEAM_COMPAT_DATA_PATH"], str(self.pfx))
        self.assertEqual(env["STEAM_COMPAT_INSTALL_PATH"],
                         str(self.base / "game"))
        self.assertEqual(env["STEAM_COMPAT_TOOL_PATHS"], str(self.engine))
        self.assertEqual(env["STEAM_COMPAT_CLIENT_INSTALL_PATH"],
                         str(self.base / "steam"))
        self.assertEqual(env["PROTON_USE_WOW64"], "1")
        self.assertEqual(env["UMU_ID"], "umu-1234")
        self.assertEqual(env["SteamAppId"], "1234")
        self.assertEqual(env["SteamGameId"], "1234")
        self.assertNotIn("PROTONPATH", env)
        self.assertNotIn("UMU_RUNTIME_UPDATE", env)

    def test_direct_run_gives_the_system_ca_store(self):
        with mock.patch.object(prefix, "_system_ca_environment",
                               return_value={"SSL_CERT_FILE": "/ca.pem"}), \
                mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SSL_CERT_FILE", None)
            _cmd, env = prefix.proton_umu_cmd("wineboot", prefix=self.pfx)
        self.assertEqual(env["SSL_CERT_FILE"], "/ca.pem")
        # umu's own derivation, kept as it is (see bol.prefix, #199).
        self.assertEqual(env["UMU_ID"], "umu-default")
        self.assertEqual(env["SteamAppId"], "default")

    def test_umu_runner_keeps_the_container_path(self):
        with mock.patch.dict(os.environ, {engine_arch.RUNNER_ENV: "umu"}):
            cmd, env = prefix.proton_umu_cmd("wineboot", prefix=self.pfx)
        self.assertEqual(cmd, [sys.executable, str(self.base / "umu-run"),
                               "wineboot"])
        self.assertEqual(env["PROTONPATH"], str(self.engine))

    def test_fex_is_registered_in_the_prefix(self):
        prefix.proton_umu_cmd("wineboot", prefix=self.pfx)
        hive = (self.pfx / "system.reg").read_text()
        self.assertIn("[Software\\\\Microsoft\\\\Wow64\\\\amd64]", hive)
        self.assertIn('@="libarm64ecfex.dll"', hive)
        self.assertIn('@="libwow64fex.dll"', hive)
        # Again is a no-op.
        self.assertFalse(prefix.register_fex_emulator(self.pfx))

    def test_existing_xtajit_default_is_replaced(self):
        (self.pfx / "system.reg").write_text(
            "WINE REGISTRY Version 2\n\n"
            "[Software\\\\Microsoft\\\\Wow64\\\\amd64] 1700000000\n"
            "#time=1da0000000000000\n"
            '@="xtajit64.dll"\n\n')
        self.assertTrue(prefix.register_fex_emulator(self.pfx))
        hive = (self.pfx / "system.reg").read_text()
        self.assertNotIn("xtajit64.dll", hive)
        self.assertEqual(hive.count('@="libarm64ecfex.dll"'), 1)

    def test_no_runtime_download_is_announced(self):
        self.assertFalse(prefix.runtime_setup_pending())

    def test_prefix_refresh_uses_the_arm_dlls(self):
        source = self.engine / "files/lib/wine/aarch64-windows/kernel32.dll"
        source.write_bytes(b"arm64x kernel32")
        target = self.pfx / "drive_c/windows/system32/kernel32.dll"
        target.write_bytes(b"x86-64 kernel32")
        with mock.patch.dict(os.environ, {"BOL_WINEPREFIX": ""}):
            self.assertTrue(prefix.managed_prefix_engine_is_stale(self.pfx))
            self.assertTrue(prefix.refresh_managed_prefix_runtime(self.pfx))
        self.assertEqual(target.read_bytes(), b"arm64x kernel32")

    def _new_prefix(self):
        """The profile's prefix before its first wineboot: what the
        cryptbase seed leaves (bol.prefix.seed_managed_bootstrap_cryptbase)."""
        shutil.rmtree(self.pfx)
        (self.pfx / "drive_c/windows/system32").mkdir(parents=True)
        (self.pfx / "drive_c/windows/system32/cryptbase.dll").write_bytes(
            b"seeded")
        self.assertFalse(prefix.prefix_ready(self.pfx))

    def _nested_prefix(self, game_data=False):
        """What 3.0.2's direct runner left (#515): a Wine prefix Proton made
        in a pfx directory inside the profile's prefix, which has none."""
        self._new_prefix()
        nested = self.pfx / "pfx"
        (nested / "drive_c/windows/system32").mkdir(parents=True)
        for hive in ("system.reg", "user.reg"):
            (nested / hive).write_text("WINE REGISTRY Version 2\n")
        (nested / "creation_sync_guard").touch()
        # Proton's record of it, beside it.
        (self.pfx / "version").write_text("11.0-100\n")
        (self.pfx / "config_info").write_text("11.0-100\n/engine/files\n")
        (self.pfx / "tracked_files").write_text(
            "drive_c/windows/system32/cryptbase.dll\n")
        if game_data:
            worlds = (nested / "drive_c/users/steamuser/AppData/Roaming/"
                      "Minecraft Bedrock/Users/Shared/games/com.mojang")
            worlds.mkdir(parents=True)
            (worlds / "world.txt").write_text("a world")
        return nested

    def assert_prefix_new_to_proton(self):
        """Proton's record of the nested prefix is gone with it: Proton
        makes the prefix as a new one, DLL setup included, and an engine
        downgrade deletes nothing by an old list (CompatData.setup_prefix,
        upgrade_pfx)."""
        for name in ("version", "config_info"):
            self.assertFalse(os.path.lexists(self.pfx / name), name)
        tracked = self.pfx / "tracked_files"
        self.assertFalse(tracked.is_file() and tracked.read_text(),
                         "tracked_files still lists the nested prefix")
        self.assertTrue(
            (self.pfx / "drive_c/windows/system32/cryptbase.dll").is_file())

    def test_proton_makes_its_wine_prefix_in_the_prefix_itself(self):
        # #515: Proton's Wine prefix is $STEAM_COMPAT_DATA_PATH/pfx/, and
        # nothing linked it to the prefix, so wineboot filled pfx/pfx/.
        self._new_prefix()
        _cmd, env = prefix.proton_umu_cmd("wineboot", prefix=self.pfx)
        self.assertEqual(env["STEAM_COMPAT_DATA_PATH"], str(self.pfx))
        wine_prefix = _proton_setup_prefix(env)
        self.assertEqual(Path(wine_prefix).resolve(), self.pfx.resolve())
        self.assertTrue((self.pfx / "pfx").is_symlink())
        self.assertEqual(os.readlink(self.pfx / "pfx"), ".")
        self.assertTrue(prefix.prefix_ready(self.pfx))
        # What else umu makes in a prefix: the player's files are in
        # steamuser, whichever name Wine gives the user.
        self.assertTrue((self.pfx / "drive_c/users/steamuser").is_dir())
        self.assertEqual(
            os.readlink(self.pfx / "drive_c/users/player"), "steamuser")
        for name in ("shadercache", "gstreamer-1.0"):
            self.assertTrue((self.pfx / name).is_dir(), name)
        self.assertTrue((self.pfx / "tracked_files").is_file())
        # The seeded cryptbase is where Wine looks for it.
        self.assertEqual(
            (Path(wine_prefix) / "drive_c/windows/system32/cryptbase.dll")
            .read_bytes(), b"seeded")

    def test_the_link_is_kept_and_a_wrong_one_replaced(self):
        self._new_prefix()
        link = self.pfx / "pfx"
        link.symlink_to(".", target_is_directory=True)
        prefix.proton_umu_cmd("wineboot", prefix=self.pfx)
        self.assertEqual(os.readlink(link), ".")
        link.unlink()
        elsewhere = self.base / "elsewhere"
        elsewhere.mkdir()
        link.symlink_to(elsewhere, target_is_directory=True)
        prefix.proton_umu_cmd("wineboot", prefix=self.pfx)
        self.assertEqual(os.readlink(link), ".")
        self.assertTrue(elsewhere.is_dir())

    def test_a_prefix_made_one_folder_too_deep_is_removed(self):
        self._nested_prefix()
        with mock.patch.object(prefix, "info") as said:
            _cmd, env = prefix.proton_umu_cmd("wineboot", prefix=self.pfx)
        self.assertTrue((self.pfx / "pfx").is_symlink())
        self.assertEqual(list(self.base.glob(".compatdata-repair-*")), [])
        self.assertTrue(any("second Wine prefix" in call.args[0]
                            for call in said.call_args_list))
        self.assert_prefix_new_to_proton()
        _proton_setup_prefix(env)
        self.assertTrue(prefix.prefix_ready(self.pfx))

    def test_one_holding_game_data_is_moved_aside_whole(self):
        self._nested_prefix(game_data=True)
        with mock.patch.object(prefix, "warn") as warned:
            prefix.proton_umu_cmd("wineboot", prefix=self.pfx)
        kept = list(self.base.glob("compatdata-pfx-nested-*"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(
            (kept[0] / "drive_c/users/steamuser/AppData/Roaming/Minecraft "
                       "Bedrock/Users/Shared/games/com.mojang/world.txt")
            .read_text(), "a world")
        self.assertTrue(any(str(kept[0]) in call.args[0]
                            for call in warned.call_args_list))
        self.assertTrue((self.pfx / "pfx").is_symlink())
        self.assert_prefix_new_to_proton()

    def test_the_x86_engine_through_umu_gets_it_out_too(self):
        # umu keeps a real pfx directory, so the x86-64 engine the launcher
        # falls back to (#455) made its prefix in there as well.
        nested = self._nested_prefix()
        with mock.patch.dict(os.environ, {engine_arch.RUNNER_ENV: "umu"}), \
                mock.patch.object(prefix, "info"):
            cmd, _env = prefix.proton_umu_cmd("wineboot", prefix=self.pfx)
        self.assertEqual(cmd[1], str(self.base / "umu-run"))
        self.assertFalse(os.path.lexists(nested))
        self.assert_prefix_new_to_proton()

    def test_a_busy_prefix_is_left_as_it_is(self):
        nested = self._nested_prefix()
        with mock.patch.object(prefix, "prefix_processes",
                               return_value=[4242]):
            prefix.proton_umu_cmd("wineboot", prefix=self.pfx)
        self.assertFalse(nested.is_symlink())
        self.assertTrue((nested / "system.reg").is_file())
        self.assertTrue((self.pfx / "version").is_file())

    def test_a_prefix_the_player_named_keeps_its_pfx_directory(self):
        named = self.base / "named-prefix"
        (named / "pfx/drive_c").mkdir(parents=True)
        (named / "pfx/system.reg").write_text("WINE REGISTRY Version 2\n")
        with mock.patch.dict(os.environ, {"BOL_WINEPREFIX": str(named)}), \
                mock.patch.object(prefix, "info"):
            _cmd, env = prefix.proton_umu_cmd("wineboot", prefix=named)
        self.assertEqual(env["STEAM_COMPAT_DATA_PATH"], str(named))
        self.assertFalse((named / "pfx").is_symlink())
        self.assertTrue((named / "pfx/system.reg").is_file())
        # As umu does: the user folders go in the Wine prefix Proton uses.
        self.assertTrue((named / "pfx/drive_c/users/steamuser").is_dir())
        self.assertFalse(os.path.lexists(named / "drive_c"))


class ArmCryptbaseTests(FakeHost, unittest.TestCase):
    """#515: the ARM engine's system32 gets an ARM64 cryptbase.dll.

    Its own programs, wineboot and the services it starts among them, are
    ARM64 programs: the x86-64 RNG stub of the OpenSSL XCurl set left
    advapi32's SystemFunction036 forward unresolved in them, and the game
    never opened a window.
    """

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.arm = base / "proton" / "GDK-Proton-xuser-arm64"
        self.x86 = base / "proton" / "GDK-Proton-xuser"
        for engine, pe_dir, machine in (
                (self.arm, "aarch64-windows", ARM64),
                (self.x86, "x86_64-windows", AMD64)):
            dll = engine / "files/lib/wine" / pe_dir / "cryptbase.dll"
            dll.parent.mkdir(parents=True)
            dll.write_bytes(_dll(machine, RNG_EXPORTS))
        self.openssl_set = base / "openssl-set"
        self.openssl_set.mkdir()
        self.stub = self.openssl_set / "cryptbase.dll"
        self.stub.write_bytes(_dll(AMD64, ("SystemFunction036",)))
        self.pfx = base / "compatdata" / "pfx"
        self.engine = None
        stack = self.fake_host()
        for target, name, value in (
                (config, "WINEGDK_ARM64_OUT", self.arm),
                (config, "WINEGDK_OUT", self.x86),
                (prefix, "PFX", self.pfx),
                (prefix, "WINEGDK_ARM64_OUT", self.arm),
                (prefix, "WINEGDK_ARM64_BUILD_REV", ARM_REV),
                (prefix, "WINEGDK_OUT", self.x86),
                (fixups, "OPENSSL_XCURL_SET", self.openssl_set)):
            stack.enter_context(mock.patch.object(target, name, value))
        for where in ("bol.proton.proton_path", "bol.prefix.proton_path"):
            stack.enter_context(mock.patch(
                where, side_effect=lambda: self.engine))
        stack.enter_context(mock.patch.object(fixups, "ok"))

    @property
    def installed(self):
        return self.pfx / "drive_c/windows/system32/cryptbase.dll"

    def assert_rng_dll_for(self, machine):
        self.assertEqual(pe.code_machine(self.installed), machine)
        self.assertIn("SystemFunction036",
                      pe.PE(self.installed).export_names())

    def test_a_new_arm_prefix_is_seeded_with_the_engines_arm64_dll(self):
        # Before the first wineboot, as boot_prefix() seeds it.
        self.engine = self.arm
        self.assertTrue(prefix.seed_managed_bootstrap_cryptbase(self.pfx))
        self.assert_rng_dll_for("arm64")
        self.assertEqual(
            self.installed.read_bytes(),
            (self.arm / "files/lib/wine/aarch64-windows/cryptbase.dll")
            .read_bytes())

    def test_the_x86_stub_an_earlier_version_installed_is_replaced(self):
        self.installed.parent.mkdir(parents=True)
        self.installed.write_bytes(self.stub.read_bytes())
        self.engine = self.arm
        self.assertTrue(fixups._install_cryptbase_in_prefix(self.pfx))
        self.assert_rng_dll_for("arm64")

    def test_the_x86_engine_keeps_the_openssl_stub(self):
        self.engine = self.x86
        self.assertTrue(prefix.seed_managed_bootstrap_cryptbase(self.pfx))
        self.assertEqual(self.installed.read_bytes(), self.stub.read_bytes())
        self.assert_rng_dll_for("x86_64")

    def test_without_the_stub_each_engine_seeds_its_own_build(self):
        self.stub.unlink()
        self.installed.parent.mkdir(parents=True)
        for engine, machine in ((self.x86, "x86_64"), (self.arm, "arm64")):
            with self.subTest(machine=machine):
                self.engine = engine
                self.assertTrue(fixups._install_cryptbase_in_prefix(self.pfx))
                self.assert_rng_dll_for(machine)


class RegistryDefaultValueTests(unittest.TestCase):
    def test_default_value_uses_wineservers_spelling(self):
        change = wine_registry.reg_sz(r"Software\Test", "", "value")
        self.assertEqual(wine_registry._value_line(change), '@="value"\n')
        named = wine_registry.reg_sz(r"Software\Test", "Name", "value")
        self.assertEqual(wine_registry._value_line(named),
                         '"Name"="value"\n')


class ArmPrefixFallbackTests(FakeHost, ReadyLaunchHarness,
                             unittest.TestCase):
    """#455: the ARM engine that cannot create the prefix gives way."""

    def setUp(self):
        self.arm = engine_arch.Engine(engine_arch.ARM64EC, ARM_REV, "",
                                      config.WINEGDK_ARM64_OUT)
        self.x86 = engine_arch.Engine(engine_arch.X86_64,
                                      "wow64-archs-native32", "a" * 64,
                                      config.WINEGDK_OUT)
        self.current = None
        self.boots = []
        self.addCleanup(setattr, prefix, "LAST_BOOT_PROBLEM", "")

    def _boot(self):
        self.boots.append(self.current.arch)
        if self.current.arch == engine_arch.ARM64EC:
            # What arm64ec-native1 did on a Raspberry Pi's Debian 13.
            prefix.LAST_BOOT_PROBLEM = (
                "wineboot finished, but the prefix is still incomplete: it "
                "has no valid system.reg, user.reg and system32.")
            return False
        if os.environ.get("FAKE_X86_BOOT") == "fail":
            prefix.LAST_BOOT_PROBLEM = "wineboot exited with status 1."
            return False
        return True

    def _prepare(self, *_args, **_kwargs):
        # What ensure_winegdk does: wire the engine bol.engine_arch picks.
        self.current = (self.arm if engine_arch.active() == engine_arch.ARM64EC
                        else self.x86)

    def test_setup_makes_the_prefix_with_the_x86_engine(self):
        self.fake_host()
        self._prepare()
        self.assertIs(self.current, self.arm)
        with mock.patch.object(gamesetup, "warn") as warned:
            self.assertTrue(gamesetup.boot_prefix_or_x86(
                self._prepare, boot=self._boot, engine=lambda: self.current))
        self.assertEqual(self.boots, [engine_arch.ARM64EC,
                                      engine_arch.X86_64])
        failure = engine_arch.arm_failure()
        self.assertEqual(failure["rev"], ARM_REV)
        self.assertIn("no valid system.reg", failure["reason"])
        self.assertIn(f"The ARM engine ({ARM_REV}) could not create the "
                      "Wine prefix", warned.call_args.args[0])
        # The next PLAY prepares the x86-64 engine from the start.
        self._prepare()
        self.assertIs(self.current, self.x86)

    def test_an_arm_engine_chosen_in_settings_gives_way_too(self):
        self.fake_host(environ={engine_arch.ENV: engine_arch.ARM64EC})
        self._prepare()
        with mock.patch.object(gamesetup, "warn"):
            self.assertTrue(gamesetup.boot_prefix_or_x86(
                self._prepare, boot=self._boot, engine=lambda: self.current))
        self.assertEqual(self.boots, [engine_arch.ARM64EC,
                                      engine_arch.X86_64])

    def test_an_x86_failure_is_not_retried_and_names_the_arm_engine(self):
        self.fake_host(environ={engine_arch.ENV: engine_arch.X86_64,
                                "FAKE_X86_BOOT": "fail"})
        self._prepare()
        prepare = mock.Mock()
        self.assertFalse(gamesetup.boot_prefix_or_x86(
            prepare, boot=self._boot, engine=lambda: self.current))
        prepare.assert_not_called()
        self.assertEqual(self.boots, [engine_arch.X86_64])
        self.assertIsNone(engine_arch.arm_failure())
        self.assertIn("wineboot exited with status 1.",
                      prefix.LAST_BOOT_PROBLEM)
        self.assertIn("ARM engine, whose Wine runs natively",
                      prefix.LAST_BOOT_PROBLEM)

    def test_a_full_drive_is_not_held_against_the_arm_engine(self):
        self.fake_host()
        self._prepare()
        prepare = mock.Mock()

        def boot():
            self.boots.append(self.current.arch)
            return prefix._boot_stopped_by_full_drive("The drive is full.")

        with mock.patch.object(prefix, "LAST_BOOT_PROBLEM", ""), \
                mock.patch.object(prefix, "LAST_BOOT_FIXABLE", False), \
                mock.patch.object(prefix, "LAST_BOOT_ACTION", ""), \
                mock.patch.object(prefix, "warn"):
            self.assertFalse(gamesetup.boot_prefix_or_x86(
                prepare, boot=boot, engine=lambda: self.current))
            self.assertEqual(prefix.LAST_BOOT_PROBLEM, "The drive is full.")
        prepare.assert_not_called()
        self.assertEqual(self.boots, [engine_arch.ARM64EC])
        self.assertIsNone(engine_arch.arm_failure())

    def test_no_second_try_on_the_same_arm_engine(self):
        self.fake_host()
        self._prepare()
        prepare = mock.Mock()   # an engine that could not be changed
        with mock.patch.object(gamesetup, "warn"):
            self.assertFalse(gamesetup.boot_prefix_or_x86(
                prepare, boot=self._boot, engine=lambda: self.current))
        self.assertEqual(self.boots, [engine_arch.ARM64EC])

    def test_play_goes_on_with_the_x86_engine(self):
        self.fake_host()
        self._prepare()

        def popen(_command, **kwargs):
            os.write(kwargs["stdout"].fileno(), b"INFO: umu-launcher\n")
            proc = mock.Mock()
            proc.wait.return_value = 0
            return proc

        with tempfile.TemporaryDirectory() as td, \
                mock.patch.object(launch, "managed_engine",
                                  side_effect=lambda _path: self.current), \
                mock.patch.object(gamesetup, "warn") as warned:
            rc = self._exercise_ready_launch(
                Path(td), popen, lambda: "owned-token", lambda _token: True,
                boot=self._boot, prepare_engine=self._prepare)
        self.assertEqual(rc, 0)
        self.assertEqual(self.boots, [engine_arch.ARM64EC,
                                      engine_arch.X86_64])
        self.assertIn("could not create the Wine prefix",
                      warned.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
