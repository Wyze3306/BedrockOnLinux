"""Which graphics card Minecraft renders on (#275).

A laptop starts every program on its integrated GPU unless told otherwise,
so Minecraft ran on an Intel iGPU beside an idle RTX 3050. These tests build
sysfs trees for the machines that matter and hold the inventory, the
environment a choice turns into, and the advice given when nothing was
chosen.
"""
# SPDX-License-Identifier: MIT

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import gpus

_PCI_IDS = """\
# fake pci.ids
1002  Advanced Micro Devices, Inc. [AMD/ATI]
\t1638  Cezanne [Radeon Vega Series / Radeon Vega Mobile Series]
\t73ff  Navi 23 [Radeon RX 6600/6600 XT/6600M]
10de  NVIDIA Corporation
\t1187  GK104 [GeForce GTX 760]
\t1292  GK208M [GeForce GT 740M]
\t25a2  GA107M [GeForce RTX 3050 Mobile]
\t2882  AD107 [GeForce RTX 4060]
8086  Intel Corporation
\t0416  4th Gen Core Processor Integrated Graphics Controller
\t3185  GeminiLake [UHD Graphics 600]
\t3e9b  CoffeeLake-H GT2 [UHD Graphics 630]
\t\t1028 0000  a subsystem line, never a device
\t56a5  DG2 [Arc A380]
"""


def _sysfs(root, cards):
    """cards: (card, slot, vendor, device, driver, boot_vga) tuples."""
    root = Path(root)
    drm = root / "class/drm"
    drm.mkdir(parents=True)
    for card, slot, vendor, device, driver, boot in cards:
        pci = root / "devices/pci" / slot
        pci.mkdir(parents=True)
        (pci / "vendor").write_text("0x%s\n" % vendor)
        (pci / "device").write_text("0x%s\n" % device)
        if boot is not None:
            (pci / "boot_vga").write_text("1\n" if boot else "0\n")
        if driver:
            target = root / "bus/pci/drivers" / driver
            target.mkdir(parents=True, exist_ok=True)
            os.symlink(target, pci / "driver")
        (drm / card).mkdir()
        os.symlink(pci, drm / card / "device")
        (drm / (card + "-eDP-1")).mkdir()
    ids = root / "pci.ids"
    ids.write_text(_PCI_IDS)
    return drm, ids


_OPTIMUS = (("card1", "0000:00:02.0", "8086", "3e9b", "i915", True),
            ("card0", "0000:01:00.0", "10de", "25a2", "nvidia", False))
_AMD_LAPTOP = (("card0", "0000:05:00.0", "1002", "1638", "amdgpu", True),
               ("card1", "0000:01:00.0", "10de", "25a2", "nvidia", False))
_DESKTOP = (("card0", "0000:2b:00.0", "10de", "2882", "nvidia", True),)
_DESKTOP_WITH_IGPU = (("card0", "0000:01:00.0", "1002", "73ff", "amdgpu", True),
                      ("card1", "0000:00:02.0", "8086", "3e9b", "i915", False))


class InventoryTests(unittest.TestCase):
    def _list(self, cards):
        with tempfile.TemporaryDirectory() as td:
            drm, ids = _sysfs(td, cards)
            return gpus.list_gpus(drm, ids)

    def test_a_laptop_lists_both_cards_display_first(self):
        found = self._list(_OPTIMUS)
        self.assertEqual([g.slot for g in found],
                         ["0000:00:02.0", "0000:01:00.0"])
        intel, nvidia = found
        self.assertTrue(intel.boot_vga and intel.integrated)
        self.assertEqual(intel.driver, "i915")
        self.assertEqual(intel.name, "Intel UHD Graphics 630")
        self.assertTrue(nvidia.nvidia and not nvidia.boot_vga)
        self.assertEqual(nvidia.name, "NVIDIA GeForce RTX 3050 Mobile")

    def test_connectors_and_non_pci_nodes_are_not_cards(self):
        with tempfile.TemporaryDirectory() as td:
            drm, ids = _sysfs(td, _DESKTOP)
            # simpledrm: a card node with no PCI identity behind it.
            (Path(td) / "platform").mkdir()
            (drm / "card9").mkdir()
            os.symlink(Path(td) / "platform", drm / "card9" / "device")
            found = gpus.list_gpus(drm, ids)
        self.assertEqual([g.slot for g in found], ["0000:2b:00.0"])

    def test_a_card_missing_from_pci_ids_still_has_a_name(self):
        found = self._list((("card0", "0000:03:00.0", "1af4", "1050",
                             "virtio-pci", True),))
        self.assertEqual(found[0].name, "Virtio graphics (1af4:1050)")

    def test_intel_arc_is_discrete(self):
        found = self._list((("card0", "0000:03:00.0", "8086", "56a5", "i915",
                             False),))
        self.assertFalse(found[0].integrated)
        self.assertEqual(found[0].name, "Intel Arc A380")

    def test_no_drm_at_all_is_no_cards(self):
        self.assertEqual(gpus.list_gpus("/nonexistent/drm"), [])


    def test_a_gpu_on_no_pci_bus_is_named_for_reports(self):
        # Apple silicon under Asahi: the GPU and the display controller are
        # platform devices, so list_gpus() has nothing to choose from.
        with tempfile.TemporaryDirectory() as td:
            drm = Path(td) / "drm"
            for card, driver, compatible in (
                    ("card0", "apple-drm", "apple,display-subsystem"),
                    ("card1", "asahi", "apple,agx-g15c\0apple,agx-g15")):
                device = Path(td) / "platform" / card
                (device / "of_node").mkdir(parents=True)
                (device / "of_node" / "compatible").write_text(compatible)
                (Path(td) / "drivers" / driver).mkdir(parents=True)
                os.symlink(Path(td) / "drivers" / driver, device / "driver")
                (drm / card).mkdir(parents=True)
                os.symlink(device, drm / card / "device")
            self.assertEqual(gpus.list_gpus(drm), [])
            self.assertEqual(gpus.platform_gpus(drm),
                             ["apple,agx-g15c (kernel driver asahi)"])

class EnvironmentTests(unittest.TestCase):
    def _cards(self, cards):
        with tempfile.TemporaryDirectory() as td:
            drm, ids = _sysfs(td, cards)
            return gpus.list_gpus(drm, ids)

    def test_an_nvidia_card_is_asked_for_through_every_layer(self):
        nvidia = self._cards(_OPTIMUS)[1]
        self.assertEqual(gpus.gpu_env(nvidia), {
            "MESA_VK_DEVICE_SELECT": "10de:25a2!",
            "DRI_PRIME": "pci-0000_01_00_0",
            "__NV_PRIME_RENDER_OFFLOAD": "1",
            "__VK_LAYER_NV_optimus": "NVIDIA_only",
            "__GLX_VENDOR_LIBRARY_NAME": "nvidia",
        })

    def test_another_card_is_asked_for_through_mesa(self):
        intel = self._cards(_OPTIMUS)[0]
        self.assertEqual(gpus.gpu_env(intel), {
            "MESA_VK_DEVICE_SELECT": "8086:3e9b!",
            "DRI_PRIME": "pci-0000_00_02_0",
        })

    def test_automatic_leaves_the_environment_alone(self):
        cards = self._cards(_OPTIMUS)
        env = {"DRI_PRIME": "1"}
        self.assertIsNone(gpus.apply_gpu_choice(env, {}, cards))
        self.assertIsNone(gpus.apply_gpu_choice(env, {"gpu": "auto"}, cards))
        self.assertEqual(env, {"DRI_PRIME": "1"})

    def test_a_chosen_card_replaces_what_the_desktop_asked_for(self):
        cards = self._cards(_OPTIMUS)
        # The desktop's "discrete" launch, overruled by an explicit iGPU.
        env = {"DRI_PRIME": "1", "__NV_PRIME_RENDER_OFFLOAD": "1",
               "__GLX_VENDOR_LIBRARY_NAME": "nvidia", "OTHER": "kept"}
        chosen = gpus.apply_gpu_choice(env, {"gpu": "0000:00:02.0"}, cards)
        self.assertEqual(chosen.slot, "0000:00:02.0")
        self.assertEqual(env, {"MESA_VK_DEVICE_SELECT": "8086:3e9b!",
                               "DRI_PRIME": "pci-0000_00_02_0",
                               "OTHER": "kept"})

    def test_a_card_that_is_gone_starts_on_the_default_and_says_so(self):
        cards = self._cards(_DESKTOP)
        env = {}
        with mock.patch("bol.log.warn") as warned:
            self.assertIsNone(gpus.apply_gpu_choice(
                env, {"gpu": "0000:08:00.0"}, cards))
        self.assertEqual(env, {})
        self.assertIn("0000:08:00.0", warned.call_args.args[0])


class HybridAdviceTests(unittest.TestCase):
    def _advice(self, cards, settings=None, environ=None, renderer="wined3d"):
        with tempfile.TemporaryDirectory() as td:
            drm, ids = _sysfs(td, cards)
            found = gpus.list_gpus(drm, ids)
        return gpus.hybrid_gpu_problem(settings or {}, environ or {}, found,
                                       renderer=renderer)

    def test_the_d3d12_path_already_takes_the_discrete_card(self):
        # DXVK ranks a discrete adapter first and vkd3d-proton renders on
        # DXGI's first one: nothing to warn about (#333).
        self.assertIsNone(self._advice(_OPTIMUS, renderer="d3d12"))
        self.assertIsNone(self._advice(_AMD_LAPTOP, renderer=None))

    def test_the_advice_names_the_legacy_renderer(self):
        self.assertIn("Legacy renderer", self._advice(_OPTIMUS))

    def test_an_intel_laptop_with_a_geforce_is_told_where_the_choice_is(self):
        advice = self._advice(_OPTIMUS)
        self.assertIn("Intel UHD Graphics 630", advice)
        self.assertIn("NVIDIA GeForce RTX 3050 Mobile", advice)
        self.assertIn("Settings ▸ Advanced ▸ Graphics card", advice)

    def test_an_amd_laptop_with_a_geforce_is_too(self):
        self.assertIn("NVIDIA GeForce RTX 3050 Mobile",
                      self._advice(_AMD_LAPTOP))

    def test_a_choice_already_made_is_not_questioned(self):
        self.assertIsNone(self._advice(_OPTIMUS, {"gpu": "0000:00:02.0"}))
        self.assertIsNone(self._advice(_OPTIMUS, {"gpu": "0000:01:00.0"}))

    def test_the_desktops_own_discrete_launch_is_an_answer(self):
        self.assertIsNone(self._advice(_OPTIMUS, environ={"DRI_PRIME": "1"}))
        self.assertIsNone(self._advice(
            _OPTIMUS, environ={"__NV_PRIME_RENDER_OFFLOAD": "1"}))

    def test_a_single_card_has_nothing_to_choose(self):
        self.assertIsNone(self._advice(_DESKTOP))

    def test_a_desktop_on_its_discrete_card_is_left_alone(self):
        # The enabled iGPU beside it is the slower one; nothing to suggest.
        self.assertIsNone(self._advice(_DESKTOP_WITH_IGPU))


# The reporters' computers, each with its iGPU alone: a Celeron N4500 (Jasper
# Lake) on Ubuntu 22.04's Mesa 23.2.1 (#444), an i3-N300 (Alder Lake-N) on
# Debian 12's Mesa 22.3.6 (#449), an i7-4700MQ (Haswell) on Mesa 26.2.4
# (#462). All three closed at start on "page fault on read access to 0x20"
# in DXVK 3.0.1's dxgi.dll.
_JASPER_LAKE = (("card0", "0000:00:02.0", "8086", "4e55", "i915", True),)
_ALDER_LAKE_N = (("card1", "0000:00:02.0", "8086", "46d0", "i915", True),)
_HASWELL = (("card0", "0000:00:02.0", "8086", "0416", "i915", True),)
_IGPU_AND_ARC = (("card0", "0000:03:00.0", "8086", "56a5", "i915", False),
                 ("card1", "0000:00:02.0", "8086", "3e9b", "i915", True))
# #496: a GeForce GTX 760 (Kepler) on NVIDIA's 470.256.02, alone, in the
# Flatpak; Minecraft closed at start on the same page fault in dxgi.dll.
_GTX_760 = (("card0", "0000:01:00.0", "10de", "1187", "nvidia", True),)
# A Haswell laptop with a Kepler GeForce beside it, on the 470 series.
_HASWELL_KEPLER = (("card0", "0000:00:02.0", "8086", "0416", "i915", True),
                   ("card1", "0000:01:00.0", "10de", "1292", "nvidia", False))


class DxvkRefusalTests(unittest.TestCase):
    """When DXVK can use none of the cards, and the game would close at start
    (#444, #449, #462, #496)."""

    # A driver of today, unless a test says otherwise: never the machine's.
    RECENT_NVIDIA = staticmethod(lambda: "580.105.08")

    def _refusal(self, cards, mesa=None, settings=None, nvidia=None):
        with tempfile.TemporaryDirectory() as td:
            drm, ids = _sysfs(td, cards)
            found = gpus.list_gpus(drm, ids)
        return gpus.dxvk_refusal(settings or {}, found, mesa=mesa,
                                 nvidia=nvidia or self.RECENT_NVIDIA)

    def test_the_496_kepler_card_on_the_470_driver_is_refused(self):
        reason = self._refusal(_GTX_760, nvidia=lambda: "470.256.02")
        self.assertEqual(
            reason,
            "NVIDIA's driver 470.256.02 gives the NVIDIA GeForce GTX 760 no "
            "Vulkan 1.3, which DXVK needs: NVIDIA's driver has it from "
            "510.47.03 on, and the 470 series is the last one for Kepler "
            "cards such as the GeForce GTX 600 and 700")

    def test_nvidia_has_vulkan_13_from_510_47(self):
        for version, refused in (("470.256.02", True), ("390.157", True),
                                 ("510.39.01", True), ("510.47.03", False),
                                 ("535.247.01", False), ("580.105.08", False)):
            with self.subTest(version=version):
                reason = self._refusal(_DESKTOP, nvidia=lambda v=version: v)
                self.assertEqual(reason is not None, refused, reason)

    def test_an_nvidia_version_that_cannot_be_read_changes_nothing(self):
        for version in (None, "", "unknown"):
            self.assertIsNone(self._refusal(_GTX_760,
                                            nvidia=lambda v=version: v))

    def test_nouveau_is_not_judged_by_nvidias_version(self):
        nvidia = mock.Mock(return_value="470.256.02")
        maxwell_on_nouveau = (("card0", "0000:01:00.0", "10de", "1380",
                               "nouveau", True),)
        self.assertIsNone(self._refusal(maxwell_on_nouveau, nvidia=nvidia))
        # A Kepler is, by its chip, whatever NVIDIA's version says.
        kepler_on_nouveau = (("card0", "0000:01:00.0", "10de", "1187",
                              "nouveau", True),)
        self.assertIn("NVIDIA GeForce GTX 760 is an NVIDIA chip older than "
                      "Maxwell",
                      self._refusal(kepler_on_nouveau, nvidia=nvidia))
        nvidia.assert_not_called()

    def test_an_old_intel_beside_an_old_nvidia_names_both(self):
        reason = self._refusal(_HASWELL_KEPLER, mesa=lambda: "26.2.4",
                               nvidia=lambda: "470.256.02")
        self.assertIn("GeForce GT 740M no Vulkan 1.3", reason)
        self.assertIn("Gen7 and Gen8", reason)
        # Either card DXVK can use is enough for the default renderer.
        self.assertIsNone(self._refusal(_HASWELL_KEPLER, mesa=lambda: "26.2.4"))
        self.assertIsNone(self._refusal(_OPTIMUS, mesa=lambda: "26.2.4",
                                        nvidia=lambda: "470.256.02"))
        # And the card chosen in Settings is the one judged.
        self.assertNotIn("GT 740M", self._refusal(
            _HASWELL_KEPLER, mesa=lambda: "26.2.4",
            settings={"gpu": "0000:00:02.0"}, nvidia=lambda: "470.256.02"))

    def test_intel_on_a_mesa_before_25_is_refused(self):
        for cards, package, shown in (
                (_JASPER_LAKE, "23.2.1-1ubuntu3.1~22.04.2", "Mesa 23.2.1"),
                (_ALDER_LAKE_N, "22.3.6-1+deb12u1", "Mesa 22.3.6"),
                (_IGPU_AND_ARC, "24.2.8-1ubuntu1~24.04.1", "Mesa 24.2.8")):
            reason = self._refusal(cards, mesa=lambda v=package: v)
            self.assertIsNotNone(reason, cards)
            self.assertIn(shown + " gives", reason)
            self.assertIn("128 bytes of push data", reason)
            self.assertIn("from Mesa 25.0", reason)

    def test_both_intel_cards_are_named(self):
        reason = self._refusal(_IGPU_AND_ARC, mesa=lambda: "24.0.5")
        self.assertIn("Intel UHD Graphics 630 and Intel Arc A380", reason)

    def test_gen7_and_gen8_are_refused_on_any_mesa(self):
        mesa = mock.Mock(return_value="26.2.4")
        reason = self._refusal(_HASWELL, mesa=mesa)
        self.assertIn("Gen7 and Gen8", reason)
        self.assertIn("Vulkan 1.3", reason)
        mesa.assert_not_called()

    def test_mesa_25_has_the_push_data(self):
        for version in ("25.0.0", "25.0.7-2+deb13u1", "26.2.4"):
            self.assertIsNone(self._refusal(_JASPER_LAKE,
                                            mesa=lambda v=version: v))

    def test_a_mesa_that_cannot_be_read_changes_nothing(self):
        for version in (None, "", "unknown"):
            self.assertIsNone(self._refusal(_ALDER_LAKE_N,
                                            mesa=lambda v=version: v))

    def test_a_card_of_another_vendor_is_trusted(self):
        mesa = mock.Mock(return_value="23.2.1")
        self.assertIsNone(self._refusal(_OPTIMUS, mesa=mesa))
        self.assertIsNone(self._refusal(_DESKTOP_WITH_IGPU, mesa=mesa))
        self.assertIsNone(self._refusal(_DESKTOP, mesa=mesa))
        mesa.assert_not_called()

    def test_the_card_chosen_in_settings_is_the_one_judged(self):
        # MESA_VK_DEVICE_SELECT=...! leaves DXVK that card alone.
        old = lambda: "23.2.1"  # noqa: E731
        self.assertIn("Intel UHD Graphics 630", self._refusal(
            _OPTIMUS, mesa=old, settings={"gpu": "0000:00:02.0"}))
        self.assertIsNone(self._refusal(
            _OPTIMUS, mesa=old, settings={"gpu": "0000:01:00.0"}))

    def test_no_card_no_verdict(self):
        self.assertIsNone(gpus.dxvk_refusal({}, [], mesa=lambda: "23.2.1"))

    # #524: an Ivy Bridge laptop with a GeForce GT 645M (Kepler) beside it,
    # on nouveau. Built as cards rather than as sysfs, so the verdict alone
    # is what is under test.
    _HD_4000 = gpus.Gpu("0000:00:02.0", "8086", "0166", "i915", True,
                        "Intel HD Graphics 4000")
    _GT_645M = gpus.Gpu("0000:01:00.0", "10de", "0fd9", "nouveau", False,
                        "NVIDIA GeForce GT 645M")

    def _judge(self, cards, settings=None, nvidia=None):
        nvidia = nvidia or mock.Mock(return_value="580.105.08")
        return gpus.dxvk_refusal(settings or {}, list(cards),
                                 mesa=lambda: "25.2.8-0ubuntu0.24.04.5",
                                 nvidia=nvidia)

    def test_a_kepler_on_nouveau_is_refused_for_its_chip(self):
        nvidia = mock.Mock(return_value="580.105.08")
        reason = self._judge([self._GT_645M], nvidia=nvidia)
        self.assertEqual(
            reason,
            "the NVIDIA GeForce GT 645M is an NVIDIA chip older than Maxwell, "
            "and no driver gives such a chip the Vulkan 1.3 DXVK needs "
            "(nouveau's Vulkan stops at 1.2 on a Kepler, such as most "
            "GeForce 600 and 700 cards, and does not drive older chips at "
            "all)")
        # NVIDIA's version is its own driver's, never nouveau's.
        nvidia.assert_not_called()

    def test_the_524_laptop_starts_legacy_on_either_card(self):
        both = self._judge([self._HD_4000, self._GT_645M])
        self.assertIn("GeForce GT 645M is an NVIDIA chip older than Maxwell",
                      both)
        self.assertIn("HD Graphics 4000 has no Vulkan driver", both)
        self.assertIn("GT 645M", self._judge(
            [self._HD_4000, self._GT_645M], settings={"gpu": "0000:01:00.0"}))
        self.assertNotIn("GT 645M", self._judge(
            [self._HD_4000, self._GT_645M], settings={"gpu": "0000:00:02.0"}))

    def test_maxwell_and_later_on_nouveau_are_trusted(self):
        # GM108M, the first Maxwell (GeForce 830M), a GTX 750 Ti and an RTX
        # 4060: NVK gives them Vulkan 1.3 and more.
        for device in ("1340", "1380", "2882"):
            card = gpus.Gpu("0000:01:00.0", "10de", device, "nouveau", True,
                            "NVIDIA card")
            with self.subTest(device=device):
                self.assertIsNone(self._judge([card]))
        # Beside a Kepler, the Maxwell is what DXVK takes.
        maxwell = gpus.Gpu("0000:02:00.0", "10de", "1380", "nouveau", False,
                           "NVIDIA GeForce GTX 750 Ti")
        self.assertIsNone(self._judge([self._GT_645M, maxwell]))

    def test_only_nouveau_is_judged_by_the_chip(self):
        # NVIDIA's own driver is judged by its version, as for #496; a chip
        # with no driver bound is none the launcher can say anything about.
        for driver in ("nvidia", "", "vfio-pci"):
            card = gpus.Gpu("0000:01:00.0", "10de", "0fd9", driver, True,
                            "NVIDIA GeForce GT 645M")
            with self.subTest(driver=driver):
                self.assertIsNone(self._judge([card]))

    def test_every_nvidia_chip_before_maxwell_is_below_0x1340(self):
        # From pci.ids: the last Kepler ID, and Fermi and older ones.
        for device in ("0fd9", "1187", "12ba", "130b", "0dc4", "06c0"):
            card = gpus.Gpu("0000:01:00.0", "10de", device, "nouveau", True,
                            "NVIDIA card")
            with self.subTest(device=device):
                self.assertTrue(gpus.nvidia_before_maxwell(card))
        self.assertFalse(gpus.nvidia_before_maxwell(
            gpus.Gpu("0000:01:00.0", "10de", "1340", "nouveau", True, "")))
        # Another vendor's ID in the same range is not NVIDIA's.
        self.assertFalse(gpus.nvidia_before_maxwell(self._HD_4000))
        self.assertFalse(gpus.nvidia_before_maxwell(
            gpus.Gpu("0000:01:00.0", "10de", "zzzz", "nouveau", True, "")))

    def test_gen7_and_gen8_are_mesas_list(self):
        # ivb, byt and hsw in crocus_pci_ids.h, bdw and chv in
        # iris_pci_ids.h, Mesa 26.2.4.
        self.assertEqual(len(gpus.INTEL_GEN7_GEN8), 93)
        for device in ("0416", "0166", "0f31", "1616", "22b0"):
            self.assertIn(device, gpus.INTEL_GEN7_GEN8)
        for device in ("4e55", "46d0", "3185", "3e9b", "56a5", "9a49"):
            self.assertNotIn(device, gpus.INTEL_GEN7_GEN8)

    def test_mesa_release(self):
        self.assertEqual(gpus.mesa_release("23.2.1-1ubuntu3"), (23, 2))
        self.assertEqual(gpus.mesa_release("25.0.7-2+deb13u1"), (25, 0))
        self.assertEqual(gpus.mesa_release("24.10.1"), (24, 10))
        self.assertIsNone(gpus.mesa_release(None))
        self.assertIsNone(gpus.mesa_release("mesa"))

    def test_the_flatpak_reads_its_runtimes_mesa(self):
        # Its Vulkan drivers come from the GL extension, not the host.
        with mock.patch("os.path.exists",
                        side_effect=lambda p: p == "/.flatpak-info"), \
                mock.patch("bol.report.mesa_version",
                           return_value="25.1.6") as version:
            self.assertEqual(gpus.game_mesa_version(), "25.1.6")
        folders = version.call_args.kwargs["lib_dirs"]
        self.assertEqual(folders[0],
                         "/usr/lib/x86_64-linux-gnu/GL/default/lib")
        self.assertFalse(any(f.startswith("/run/host") for f in folders))


# Gemini Lake, the UHD Graphics 600 of #482.
_GEMINI_LAKE = (("card0", "0000:00:02.0", "8086", "3185", "i915", True),)


class IntelSparseTests(unittest.TestCase):
    """The Intel chips where vkd3d-proton stops at feature level 11_1, and
    Minecraft left Direct3D 12 after six devices (#482)."""

    def _names(self, cards, settings=None):
        with tempfile.TemporaryDirectory() as td:
            drm, ids = _sysfs(td, cards)
            found = gpus.list_gpus(drm, ids)
        return gpus.intel_without_sparse(settings or {}, found)

    def test_gen9_to_gen11_have_no_sparse(self):
        self.assertEqual(self._names(_GEMINI_LAKE), "Intel UHD Graphics 600")
        self.assertEqual(self._names((_OPTIMUS[0],)),
                         "Intel UHD Graphics 630")
        self.assertIsNotNone(self._names(_JASPER_LAKE))

    def test_gen12_and_older_than_gen9_are_left_alone(self):
        # Gen12 has sparse; Gen7 and Gen8 start on Legacy (dxvk_refusal).
        for cards in (_ALDER_LAKE_N, _HASWELL, _IGPU_AND_ARC):
            self.assertIsNone(self._names(cards), cards)

    def test_beside_another_card_the_game_draws_on_that_one(self):
        self.assertIsNone(self._names(_OPTIMUS))
        self.assertIsNone(self._names(_DESKTOP_WITH_IGPU))
        self.assertIsNone(self._names(_DESKTOP))

    def test_the_card_chosen_in_settings_is_the_one_judged(self):
        self.assertEqual(self._names(_OPTIMUS,
                                     settings={"gpu": "0000:00:02.0"}),
                         "Intel UHD Graphics 630")
        self.assertIsNone(self._names(_OPTIMUS,
                                      settings={"gpu": "0000:01:00.0"}))

    def test_no_card_no_answer(self):
        self.assertIsNone(gpus.intel_without_sparse({}, []))

    def test_gen9_to_gen11_are_mesas_list(self):
        # skl, bxt, kbl, glk, cfl, icl and ehl in iris_pci_ids.h, Mesa
        # 26.2.4.
        self.assertEqual(len(gpus.INTEL_GEN9_GEN11), 122)
        for device in ("3185", "5917", "3e9b", "9bc4", "8a52", "4e55",
                       "1916", "5a85", "87c0"):
            self.assertIn(device, gpus.INTEL_GEN9_GEN11)
        for device in ("46d0", "9a49", "56a5", "0416", "1616", "22b0"):
            self.assertNotIn(device, gpus.INTEL_GEN9_GEN11)
        self.assertFalse(gpus.INTEL_GEN9_GEN11 & gpus.INTEL_GEN7_GEN8)


class DriverFileTests(unittest.TestCase):
    """A driver list naming files that are not here gives no Vulkan (#333)."""

    def test_missing_entries_are_dropped_and_present_ones_kept(self):
        here = {"/run/host/nvidia_icd.json"}
        env = {"VK_ICD_FILENAMES": "/a/missing.json:/run/host/nvidia_icd.json",
               "VK_DRIVER_FILES": "/usr/share/vulkan/icd.d/nvidia_icd.json",
               "OTHER": "kept"}
        dropped = gpus.drop_missing_driver_files(env, exists=here.__contains__)
        self.assertEqual(env, {"VK_ICD_FILENAMES": "/run/host/nvidia_icd.json",
                               "OTHER": "kept"})
        self.assertEqual(dropped, {
            "VK_DRIVER_FILES": ["/usr/share/vulkan/icd.d/nvidia_icd.json"],
            "VK_ICD_FILENAMES": ["/a/missing.json"]})

    def test_nothing_to_drop_says_nothing(self):
        env = {"VK_DRIVER_FILES": "/x.json"}
        self.assertEqual(gpus.drop_missing_driver_files(
            env, exists=lambda path: True), {})
        self.assertEqual(env, {"VK_DRIVER_FILES": "/x.json"})
        self.assertIsNone(gpus.missing_driver_files_problem({}))

    def test_the_problem_names_the_file_and_the_flatpak(self):
        message = gpus.missing_driver_files_problem(
            {"VK_DRIVER_FILES": ["/usr/share/vulkan/icd.d/nvidia_icd.json"]},
            flatpak=True)
        self.assertIn("VK_DRIVER_FILES: /usr/share/vulkan/icd.d/nvidia_icd.json",
                      message)
        self.assertIn("GL extensions", message)
        self.assertNotIn("Flatpak", gpus.missing_driver_files_problem(
            {"VK_DRIVER_FILES": ["/x.json"]}))


# What the engine's winevulkan writes on its vkdevice channel.
_GEFORCE_LINE = (b'0118:011c:trace:vkdevice:vkCreateDevice '
                 b'"NVIDIA GeForce RTX 3050 Laptop GPU", vendor 0x10de, '
                 b'device 0x25a2, driver 0x89b28100.\n')
_INTEL_LINE = (b'0118:011c:trace:vkdevice:vkCreateDevice '
               b'"Intel(R) UHD Graphics 630 (CFL GT2)", vendor 0x8086, '
               b'device 0x3e9b, driver 0x6400007.\n')


class RenderedOnTests(unittest.TestCase):
    """Which card the game really drew with, from its own log (#333)."""

    def _logs(self, td, **files):
        for name, (data, age) in files.items():
            path = Path(td) / name
            path.write_bytes(data)
            os.utime(path, (1_000_000 - age, 1_000_000 - age))
        return td

    def test_the_device_line_names_the_card(self):
        with tempfile.TemporaryDirectory() as td:
            self._logs(td, **{"minecraft.log": (
                b"info:vkd3d-proton:x\n" + _GEFORCE_LINE * 2, 0)})
            self.assertEqual(gpus.rendered_on(td), [
                ("NVIDIA GeForce RTX 3050 Laptop GPU", "10de:25a2")])

    def test_the_newest_log_answers(self):
        with tempfile.TemporaryDirectory() as td:
            self._logs(td, **{"minecraft.log": (_INTEL_LINE, 100),
                              "proton.log": (_GEFORCE_LINE, 0)})
            self.assertEqual(gpus.rendered_on(td)[0][1], "10de:25a2")

    def test_a_game_still_running_is_read_from_protons_log(self):
        """The report was sent with the game open: no proton.log yet (#418)."""
        with tempfile.TemporaryDirectory() as td:
            self._logs(td, **{"minecraft.log": (b"Proton: run\n", 0),
                              "steam-default.log": (_GEFORCE_LINE, 0)})
            self.assertEqual(gpus.rendered_on(td), [
                ("NVIDIA GeForce RTX 3050 Laptop GPU", "10de:25a2")])

    def test_an_engine_that_does_not_say_is_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            self._logs(td, **{"minecraft.log": (b"info:vkd3d-proton:x\n", 0)})
            self.assertEqual(gpus.rendered_on(td), [])
            self.assertIn("unknown", gpus.rendered_on_summary(td, gpus=[]))

    def test_the_summary_says_which_kind_of_card_it_was(self):
        with tempfile.TemporaryDirectory() as td:
            drm, ids = _sysfs(Path(td) / "sys", _OPTIMUS)
            cards = gpus.list_gpus(drm, ids)
            self._logs(td, **{"minecraft.log": (_GEFORCE_LINE, 0)})
            self.assertEqual(
                gpus.rendered_on_summary(td, gpus=cards),
                "NVIDIA GeForce RTX 3050 Laptop GPU [10de:25a2] — the "
                "discrete GPU")
            self._logs(td, **{"minecraft.log": (_INTEL_LINE, 0)})
            self.assertIn("the integrated GPU",
                          gpus.rendered_on_summary(td, gpus=cards))

    def test_a_lone_card_needs_no_label(self):
        with tempfile.TemporaryDirectory() as td:
            drm, ids = _sysfs(Path(td) / "sys", _DESKTOP)
            cards = gpus.list_gpus(drm, ids)
            self._logs(td, **{"minecraft.log": (
                b'trace:vkdevice:vkCreateDevice "NVIDIA GeForce RTX 4060", '
                b'vendor 0x10de, device 0x2882, driver 0x1.\n', 0)})
            self.assertEqual(gpus.rendered_on_summary(td, gpus=cards),
                             "NVIDIA GeForce RTX 4060 [10de:2882]")


class LastRenderTests(unittest.TestCase):
    """The card the last session really drew on, read back as advice (#493)."""

    def _advice(self, cards, rendered, settings=None, include_choice=True):
        with tempfile.TemporaryDirectory() as td:
            drm, ids = _sysfs(td, cards)
            found = gpus.list_gpus(drm, ids)
        return gpus.last_render_problem(settings or {}, gpus=found,
                                        rendered=rendered,
                                        include_choice=include_choice)

    INTEL = ("Intel(R) UHD Graphics 630 (CFL GT2)", "8086:3e9b")
    GEFORCE = ("NVIDIA GeForce RTX 3050 Laptop GPU", "10de:25a2")

    def test_a_session_drawn_in_software_is_named(self):
        advice = self._advice(_DESKTOP, [
            ("llvmpipe (LLVM 19.1.7, 256 bits)", "10005:0000")])
        self.assertIn("in software", advice)
        self.assertIn("llvmpipe", advice)
        self.assertIn("NVIDIA GeForce RTX 4060", advice)
        # A software device beside a real one is not the frame's renderer.
        self.assertIsNone(self._advice(_DESKTOP, [
            ("llvmpipe (LLVM 19.1.7, 256 bits)", "10005:0000"),
            ("NVIDIA GeForce RTX 4060", "10de:2882")]))

    def test_a_mesa_device_that_is_no_rasteriser_is_not_software(self):
        # #552's session, whose device had Mesa's vendor id.
        self.assertIsNone(self._advice(_DESKTOP, [("NVIDIA-0", "10005:0000")]))

    def test_a_laptop_that_drew_on_its_igpu_is_told_where_the_choice_is(self):
        advice = self._advice(_OPTIMUS, [self.INTEL])
        self.assertIn("Intel UHD Graphics 630", advice)
        self.assertIn("not on the NVIDIA GeForce RTX 3050 Mobile", advice)
        self.assertIn("Settings ▸ Advanced ▸ Graphics card", advice)
        self.assertIsNotNone(self._advice(_AMD_LAPTOP, [
            ("AMD Radeon Graphics (RADV RENOIR)", "1002:1638")]))

    def test_a_session_on_the_discrete_card_is_left_alone(self):
        self.assertIsNone(self._advice(_OPTIMUS, [self.GEFORCE]))
        self.assertIsNone(self._advice(_OPTIMUS, [self.INTEL, self.GEFORCE]))
        self.assertIsNone(self._advice(_DESKTOP_WITH_IGPU, [
            ("AMD Radeon RX 6600 (RADV NAVI23)", "1002:73ff")]))

    def test_a_chosen_card_the_game_did_not_reach_is_a_missing_driver(self):
        settings = {"gpu": "0000:01:00.0"}
        advice = self._advice(_OPTIMUS, [self.INTEL], settings)
        self.assertIn("names the NVIDIA GeForce RTX 3050 Mobile", advice)
        self.assertIn("NVIDIA's driver", advice)
        self.assertIsNone(self._advice(_OPTIMUS, [self.INTEL], settings,
                                       include_choice=False))
        self.assertIsNone(self._advice(_OPTIMUS, [self.GEFORCE], settings))

    def test_the_players_choice_of_the_igpu_is_not_questioned(self):
        self.assertIsNone(self._advice(_OPTIMUS, [self.INTEL],
                                       {"gpu": "0000:00:02.0"}))

    def test_no_log_says_nothing(self):
        self.assertIsNone(self._advice(_OPTIMUS, []))


if __name__ == "__main__":
    unittest.main()
