"""Regression tests for post-mortem freeze diagnostics."""
# SPDX-License-Identifier: MIT

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import auth, crashdump, games, gamesetup
from tests.test_crashdump import EXE, NTDLL
from tests.test_crashdump import read as read_crash

# DXVK 3.0.1's dxgi.dll where the owner's game had it, and the fault the
# reporters' games all stopped on in it (#444, #449, #462).
DXGI = ("C:\\windows\\system32\\dxgi.dll", 0x6FFFFC7C0000, 0x51F000)

# The folder the launcher starts the game from, as Wine's L"" strings print
# it: separators doubled.
GAME_FOLDER = ("Z:\\\\home\\\\player\\\\.local\\\\share\\\\bedrock-on-linux"
               "\\\\content\\\\")


def not_found(library, needer):
    """Wine's line for a DLL that ``needer`` imports and no folder has."""
    return (f"00e8:err:module:import_dll Library {library} (which is needed "
            f"by L\"{needer}\") not found\n")


class FreezeDiagnosisTests(unittest.TestCase):
    def test_unsupported_dgc_signature_reports_driver_guidance(self):
        with tempfile.TemporaryDirectory() as td:
            logs = Path(td)
            (logs / "proton.log").write_text(
                "d3d12_command_signature_create: Device generated commands "
                "is not supported by implementation.\n",
                encoding="utf-8",
            )
            with mock.patch.object(gamesetup, "LOGS", logs), \
                    mock.patch.object(gamesetup, "msa_signed_in",
                                      return_value=True), \
                    mock.patch.object(gamesetup, "load_settings",
                                      return_value={}), \
                    mock.patch.object(gamesetup, "warn"), \
                    mock.patch.object(gamesetup, "info"):
                hits = gamesetup.diagnose()
        self.assertEqual(len(hits), 1)
        self.assertIn("Device Generated Commands", hits[0])
        self.assertIn("xe", hits[0])
        self.assertIn("setup --force", hits[0])

    def test_a_game_still_running_is_read_from_protons_own_log(self):
        """Before the game closes, Proton's log is steam-<appid>.log (#418)."""
        with tempfile.TemporaryDirectory() as td:
            logs = Path(td)
            (logs / "steam-default.log").write_text(
                "d3d12_command_signature_create: Device generated commands "
                "is not supported by implementation.\n",
                encoding="utf-8",
            )
            with mock.patch.object(gamesetup, "LOGS", logs), \
                    mock.patch.object(gamesetup, "msa_signed_in",
                                      return_value=True), \
                    mock.patch.object(gamesetup, "load_settings",
                                      return_value={}), \
                    mock.patch.object(gamesetup, "warn"), \
                    mock.patch.object(gamesetup, "info"):
                hits = gamesetup.diagnose()
        self.assertEqual(len(hits), 1)
        self.assertIn("Device Generated Commands", hits[0])


class GameCrashDiagnosisTests(unittest.TestCase):
    def _diagnose(self, log, record=None):
        with tempfile.TemporaryDirectory() as td:
            logs = Path(td)
            (logs / "proton.log").write_text(log, encoding="utf-8")
            if record is not None:
                (logs / "crash.txt").write_text(record, encoding="utf-8")
            with mock.patch.object(gamesetup, "LOGS", logs), \
                    mock.patch.object(gamesetup, "msa_signed_in",
                                      return_value=True), \
                    mock.patch.object(gamesetup, "load_settings",
                                      return_value={}), \
                    mock.patch.object(gamesetup, "warn"), \
                    mock.patch.object(gamesetup, "info"):
                return gamesetup.diagnose()

    def test_unhandled_page_fault_is_reported_instead_of_no_known_cause(self):
        hits = self._diagnose(
            "info:  Game: Minecraft.Windows.exe\n"
            "wine: Unhandled page fault on read access to 0000000000000008 "
            "at address 0000000140427AB5 (thread 0118), starting debugger...\n"
        )
        self.assertTrue(
            any("memory access violation" in hit for hit in hits), hits)
        self.assertFalse(
            any("prefix broken" in hit.lower() for hit in hits), hits)

    def test_access_violation_exception_is_recognised(self):
        hits = self._diagnose(
            "wine: Unhandled exception 0xc0000005 in thread 118\n")
        self.assertTrue(
            any("memory access violation" in hit for hit in hits), hits)

    _PAGE_FAULT = ("wine: Unhandled page fault on read access to "
                   "0000000000000008 at address 0000000140427AB5 (thread "
                   "0118), starting debugger...\n")

    def _diagnose_on(self, log, drm, record=None):
        with mock.patch.object(gamesetup, "DRM_SYSFS", drm):
            return self._diagnose(log, record)

    def test_the_crash_record_names_the_module_the_log_does_not(self):
        # #444, #449, #462: the log names an address; the dump the crash
        # wrote names the library it is in (bol.crashdump).
        crash = read_crash()
        hits = self._diagnose(self._PAGE_FAULT, crashdump.describe(crash))
        self.assertEqual(hits[0], crashdump.headline(crash))
        self.assertIn("d3d12core.dll at +0x84c2", hits[0])
        self.assertNotIn(gamesetup.UNLOCATED_CRASH, hits)

    def test_dxvks_crash_on_a_gpu_it_refused_is_explained(self):
        # The second CreateDXGIFactory reads DXVK's options through the null
        # instance the failed first one left: dxgi.dll+0x1584c2, 0x20.
        crash = read_crash(address=DXGI[1] + 0x1584C2, parameters=(0, 0x20),
                           modules=(EXE, DXGI, NTDLL))
        hits = self._diagnose(self._PAGE_FAULT, crashdump.describe(crash))
        self.assertIn("dxgi.dll at +0x1584c2", hits[0])
        self.assertEqual(hits[1], gamesetup.DXVK_NO_ADAPTER)
        self.assertEqual(hits.count(gamesetup.DXVK_NO_ADAPTER), 1)

    def test_other_crashes_in_dxgi_are_not_taken_for_it(self):
        for address, read in ((DXGI[1] + 0x1584C2, 0x8),
                              (DXGI[1] + 0x1584C0, 0x20)):
            crash = read_crash(address=address, parameters=(0, read),
                               modules=(EXE, DXGI, NTDLL))
            hits = self._diagnose(self._PAGE_FAULT,
                                  crashdump.describe(crash))
            self.assertNotIn(gamesetup.DXVK_NO_ADAPTER, hits)

    # #483: a waiter's stale queue entry, read through by the next wake.
    _WAKE_RACE = ("wine: Unhandled page fault on read access to "
                  "0000000000000112 at address 00006FFFFFF6A2D5 (thread "
                  "016c), starting debugger...\n")

    def test_the_wait_on_address_race_is_explained(self):
        crash = read_crash(address=NTDLL[1] + 0x3A2D5, parameters=(0, 0x112),
                           modules=(EXE, NTDLL))
        hits = self._diagnose(self._WAKE_RACE, crashdump.describe(crash))
        self.assertIn("ntdll.dll at +0x3a2d5", hits[0])
        self.assertEqual(hits[1], gamesetup.WAKE_ADDRESS_RACE)
        self.assertEqual(hits.count(gamesetup.WAKE_ADDRESS_RACE), 1)

    def test_the_race_is_named_from_the_proton_log_alone(self):
        hits = self._diagnose(self._WAKE_RACE)
        self.assertIn(gamesetup.WAKE_ADDRESS_RACE, hits)
        self.assertNotIn(gamesetup.UNLOCATED_CRASH, hits)

    def test_other_ntdll_crashes_are_not_taken_for_it(self):
        crash = read_crash(address=NTDLL[1] + 0x3A2D9, parameters=(0, 0x112),
                           modules=(EXE, NTDLL))
        hits = self._diagnose(self._PAGE_FAULT, crashdump.describe(crash))
        self.assertNotIn(gamesetup.WAKE_ADDRESS_RACE, hits)
        self.assertNotIn(gamesetup.WAKE_ADDRESS_RACE,
                         self._diagnose(self._PAGE_FAULT))

    # #526: an RX 7600 on CachyOS, the day its Mesa 26.3.1 still wanted the
    # libdisplay-info.so.3 Arch had replaced. The runtime left RADV out, and
    # DXVK had no Vulkan at all.
    _RADV_LEFT_OUT = (
        "INFO: Running 'GE-Proton10-32' using runtime 'sniper'\n"
        "x86_64-linux-gnu-capsule-capture-libs: warning: Dependencies of "
        "libvulkan_radeon.so not found, ignoring: Missing dependencies: "
        "Could not find \"libdisplay-info.so.3\" in LD_LIBRARY_PATH \"\", "
        "ld.so.cache, DT_RUNPATH or fallback /lib/x86_64-linux-gnu:"
        "/usr/lib/x86_64-linux-gnu:/lib64:/usr/lib64:/lib:/usr/lib\n"
        "i386-linux-gnu-capsule-capture-libs: warning: Dependencies of "
        "libvulkan_radeon.so not found, ignoring: Missing dependencies: "
        "Could not find \"libdisplay-info.so.3\" in LD_LIBRARY_PATH \"\", "
        "ld.so.cache, DT_RUNPATH or fallback /lib/i386-linux-gnu:/lib:"
        "/usr/lib\n")
    _NO_VULKAN_INSTANCE = (
        "info:  DXVK: v3.0.1\n"
        "info:  Enabled instance extensions:\n"
        "info:    VK_KHR_win32_surface\n"
        "err:   DxvkInstance::createInstance: Failed to create Vulkan "
        "instance\n"
        "err:   Failed to initialize DXVK.\n"
        "wine: Unhandled page fault on read access to 0000000000000020 at "
        "address 00006FFFFC9184C2 (thread 0118), starting debugger...\n")

    def _diagnose_both(self, game_log, engine_log, record=None):
        with tempfile.TemporaryDirectory() as td:
            logs = Path(td)
            (logs / "minecraft.log").write_text(game_log, encoding="utf-8")
            (logs / "proton.log").write_text(engine_log, encoding="utf-8")
            if record is not None:
                (logs / "crash.txt").write_text(record, encoding="utf-8")
            with mock.patch.object(gamesetup, "LOGS", logs), \
                    mock.patch.object(gamesetup, "msa_signed_in",
                                      return_value=True), \
                    mock.patch.object(gamesetup, "load_settings",
                                      return_value={}), \
                    mock.patch.object(gamesetup, "warn"), \
                    mock.patch.object(gamesetup, "info"):
                return gamesetup.diagnose()

    def test_a_vulkan_driver_the_runtime_left_out_is_named(self):
        hits = self._diagnose_both(self._RADV_LEFT_OUT,
                                   self._NO_VULKAN_INSTANCE)
        self.assertEqual(len(hits), 1, hits)
        self.assertIn("libvulkan_radeon.so needs libdisplay-info.so.3, which "
                      "this system does not have", hits[0])
        self.assertIn("update the system again", hits[0])
        self.assertIn("vulkaninfo --summary", hits[0])
        # No GPU was turned down, and the crash is DXVK's own.
        self.assertNotIn(gamesetup.DXVK_NO_ADAPTER, hits)
        self.assertNotIn(gamesetup.UNLOCATED_CRASH, hits)

    def test_its_crash_record_keeps_the_headline_and_drops_the_gpu_advice(
            self):
        crash = read_crash(address=DXGI[1] + 0x1584C2, parameters=(0, 0x20),
                           modules=(EXE, DXGI, NTDLL))
        hits = self._diagnose_both(self._RADV_LEFT_OUT,
                                   self._NO_VULKAN_INSTANCE,
                                   crashdump.describe(crash))
        self.assertIn("dxgi.dll at +0x1584c2", hits[0])
        self.assertIn("libdisplay-info.so.3", hits[1])
        self.assertNotIn(gamesetup.DXVK_NO_ADAPTER, hits)

    def test_no_vulkan_instance_without_a_left_out_driver(self):
        hits = self._diagnose_both("INFO: Running 'GE-Proton10-32'\n",
                                   self._NO_VULKAN_INSTANCE)
        self.assertEqual(hits, [gamesetup.VULKAN_UNAVAILABLE])

    def test_a_left_out_driver_vulkan_did_without_says_nothing(self):
        # Another card's driver, beside one that loaded: DXVK had Vulkan.
        hits = self._diagnose_both(
            self._RADV_LEFT_OUT,
            "info:  DXVK: v3.0.1\n"
            "info:  Found device: Intel(R) Arc(tm) A380 Graphics (DG2) "
            "(Intel open-source Mesa driver 26.3.1)\n")
        self.assertEqual(hits, [])

    def test_several_drivers_and_libraries_are_all_named(self):
        game_log = (
            "x86_64-linux-gnu-capsule-capture-libs: warning: Dependencies of "
            "libvulkan_intel.so not found, ignoring: Missing dependencies: "
            "Could not find \"libdisplay-info.so.3\" in LD_LIBRARY_PATH "
            "\"\"; Could not find \"libLLVM.so.21.1\" in LD_LIBRARY_PATH "
            "\"\"\n"
            "x86_64-linux-gnu-capsule-capture-libs: warning: Dependencies of "
            "libvulkan_lvp.so not found, ignoring: Missing dependencies: "
            "Could not find \"libLLVM.so.21.1\" in LD_LIBRARY_PATH \"\"\n")
        hits = self._diagnose_both(game_log, self._NO_VULKAN_INSTANCE)
        self.assertIn("libvulkan_intel.so and libvulkan_lvp.so need "
                      "libdisplay-info.so.3 and libLLVM.so.21.1, which this "
                      "system does not have", hits[0])
        self.assertIn("looked for them", hits[0])

    # #524: a 1.26.71.1 whose folder had no v8_libbase.dll and no
    # Microsoft.Xbox.Services.C.Thunks.dll; its download log stopped at the
    # download. Wine names every module of the chain.
    _GAME_FILES_MISSING = (
        "Effective WINEDLLOVERRIDES: cryptbase=n,b;vrclient=;vrclient_x64=;"
        "openvr_api=;wineopenxr=;amd_ags_x64=;gameinput=d;mscoree=\n"
        "MESA-INTEL: warning: Ivy Bridge Vulkan support is incomplete\n"
        + not_found("v8_libbase.dll", GAME_FOLDER + "v8.dll")
        + not_found("v8_libbase.dll", GAME_FOLDER + "v8_libplatform.dll")
        + not_found("v8_libplatform.dll", GAME_FOLDER + "v8.dll")
        + not_found("v8.dll", GAME_FOLDER + "cohtml.WindowsDesktop.dll")
        + not_found("v8_libbase.dll", GAME_FOLDER + "v8_libplatform.dll")
        + not_found("v8_libplatform.dll",
                    GAME_FOLDER + "cohtml.WindowsDesktop.dll")
        + not_found("v8_libbase.dll",
                    GAME_FOLDER + "cohtml.WindowsDesktop.dll")
        + not_found("cohtml.WindowsDesktop.dll",
                    GAME_FOLDER + "Minecraft.Windows.exe")
        + not_found("Microsoft.Xbox.Services.C.Thunks.dll",
                    GAME_FOLDER + "Minecraft.Windows.exe")
        + "00e8:err:module:find_forwarded_export function not found for "
          "forward 'cryptbase.SystemFunction001' used by "
          "L\"C:\\\\windows\\\\system32\\\\ADVAPI32.dll\".\n"
          "00e8:err:module:loader_init Importing dlls for "
          f"L\"{GAME_FOLDER}Minecraft.Windows.exe\" failed, status "
          "c0000135\n")

    def test_dlls_missing_from_the_games_folder_are_named(self):
        hits = self._diagnose(self._GAME_FILES_MISSING)
        self.assertEqual(len(hits), 1, hits)
        self.assertIn("Wine could not find v8_libbase.dll and "
                      "Microsoft.Xbox.Services.C.Thunks.dll, which the game "
                      "loads at start", hits[0])
        # The ones that are there and failed for what they need are not.
        for present in ("v8.dll", "v8_libplatform.dll", "cohtml"):
            self.assertNotIn(present, hits[0])
        self.assertIn("this build is missing files", hits[0])
        self.assertIn("Settings ▸ Versions", hits[0])

    def test_one_missing_dll_reads_as_one(self):
        hits = self._diagnose(
            "00e8:err:module:import_dll Library PlayFabCore.dll (which is "
            f"needed by L\"{GAME_FOLDER}Minecraft.Windows.exe\") not found\n"
            "00e8:err:module:loader_init Importing dlls for "
            f"L\"{GAME_FOLDER}Minecraft.Windows.exe\" failed, status "
            "c0000135\n")
        self.assertIn("could not find PlayFabCore.dll, which", hits[0])
        self.assertIn("It comes with the game, and it was not", hits[0])

    def test_a_dll_that_is_not_the_games_to_bring_says_nothing(self):
        for library, overrides in (
                # Turned off in the custom environment.
                ("openvr_api.dll", "openvr_api="),
                ("foo.dll", "foo,bar=d"),
                ("Bar.dll", "foo.dll,bar.dll=D"),
                # The engine's, which a new download does not bring.
                ("xgameruntime.dll", ""),
                ("api-ms-win-core-psm-appnotify-l1-1-1.dll", "")):
            log = (
                f"Effective WINEDLLOVERRIDES: {overrides}\n"
                f"00e8:err:module:import_dll Library {library} (which is "
                f"needed by L\"{GAME_FOLDER}Minecraft.Windows.exe\") not "
                "found\n"
                "00e8:err:module:loader_init Importing dlls for "
                f"L\"{GAME_FOLDER}Minecraft.Windows.exe\" failed, status "
                "c0000135\n")
            with self.subTest(library=library):
                self.assertEqual(self._diagnose(log), [])

    def test_a_program_of_the_prefix_that_cannot_start_is_not_the_game(self):
        for exe in ("C:\\\\windows\\\\system32\\\\winedevice.exe",
                    "C:\\\\Program Files (x86)\\\\Microsoft\\\\EdgeUpdate\\\\"
                    "MicrosoftEdgeUpdate.exe"):
            folder = exe.rsplit("\\\\", 1)[0]
            log = (
                "00e8:err:module:import_dll Library foo.dll (which is needed "
                f"by L\"{exe}\") not found\n"
                "00e8:err:module:import_dll Library bar.dll (which is needed "
                f"by L\"{folder}\\\\helper.dll\") not found\n"
                f"00e8:err:module:loader_init Importing dlls for L\"{exe}\" "
                "failed, status c0000135\n")
            with self.subTest(exe=exe):
                self.assertEqual(self._diagnose(log), [])

    def _diagnose_build(self, log, launched=None, settings=None, quiet=False):
        with tempfile.TemporaryDirectory() as td:
            logs = Path(td)
            (logs / "proton.log").write_bytes(log.encode("utf-8"))
            with mock.patch.object(gamesetup, "LOGS", logs), \
                    mock.patch.object(gamesetup, "msa_signed_in",
                                      return_value=True), \
                    mock.patch.object(gamesetup, "load_settings",
                                      return_value=dict(settings or {})), \
                    mock.patch.object(gamesetup, "warn"), \
                    mock.patch.object(gamesetup, "info"):
                return gamesetup.diagnose(quiet=quiet, launched=launched)

    def _build(self, base):
        folder = base / "release" / "1.26.71.1"
        folder.mkdir(parents=True)
        (folder / "Minecraft.Windows.exe").write_bytes(b"MZ")
        (folder / "AppxManifest.xml").write_text("<Package/>",
                                                 encoding="utf-8")
        return folder

    def test_the_build_that_ran_is_downloaded_again_at_the_next_play(self):
        # #524: the owner's rule is to repair, not only to explain.
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            folder = self._build(base)
            with mock.patch.object(games, "GAMES", base):
                hits = self._diagnose_build(self._GAME_FILES_MISSING,
                                            launched=str(folder))
                note = games.unfinished_install(folder)
                self.assertIsNone(games._game_root(folder))
        self.assertEqual(note["missing"],
                         ["Microsoft.Xbox.Services.C.Thunks.dll",
                          "v8_libbase.dll"])
        self.assertIn("this build is missing files", hits[0])
        self.assertIn("The next PLAY downloads this build again, into its "
                      "own folder: what was added to it, mods included, is "
                      "kept.", hits[0])
        self.assertNotIn("Remove this version", hits[0])

    def test_a_problem_report_marks_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            folder = self._build(base)
            with mock.patch.object(games, "GAMES", base):
                hits = self._diagnose_build(
                    self._GAME_FILES_MISSING, quiet=True,
                    settings={"game_dir": str(folder)})
                self.assertIsNone(games.unfinished_install(folder))
                # Once the launch has marked it, the report says so.
                games.repair_missing_files(folder, ["v8_libbase.dll"],
                                           mark=True)
                marked = self._diagnose_build(
                    self._GAME_FILES_MISSING, quiet=True,
                    settings={"game_dir": str(folder)})
        self.assertIn("Remove this version in Settings", hits[0])
        self.assertIn("The next PLAY downloads this build again", marked[0])

    def test_files_a_new_download_did_not_bring_back_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            folder = self._build(base)
            with mock.patch.object(games, "GAMES", base):
                games._write_install_record(
                    folder, {"id": "release", "product": "9NBLGGH2JHXJ"},
                    "1.26.71.1", "x", repaired_missing=[
                        "v8_libbase.dll",
                        "Microsoft.Xbox.Services.C.Thunks.dll"])
                hits = self._diagnose_build(self._GAME_FILES_MISSING,
                                            launched=str(folder))
                self.assertIsNone(games.unfinished_install(folder))
        self.assertIn("The launcher already downloaded this build again for "
                      "them, and they were still missing after that", hits[0])
        self.assertIn("'Report a problem'", hits[0])

    def test_a_folder_of_the_players_own_keeps_the_advice(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            folder = self._build(base)
            with mock.patch.object(games, "GAMES", base / "games"):
                hits = self._diagnose_build(self._GAME_FILES_MISSING,
                                            launched=str(folder))
            self.assertFalse((folder / games._UNFINISHED_INSTALL).exists())
        self.assertIn("Remove this version in Settings", hits[0])

    def test_dxvk_without_a_gpu_is_read_as_the_reason_for_legacy(self):
        # The clause bol.launch ends "starts on the Legacy compatibility
        # renderer: ..." with.
        self.assertEqual(
            gamesetup.no_gpu_for_dxvk(self._RADV_LEFT_OUT
                                      + self._NO_VULKAN_INSTANCE),
            "the game has no Vulkan driver it can load, because "
            "libvulkan_radeon.so needs libdisplay-info.so.3, which this "
            "system does not have")
        self.assertEqual(
            gamesetup.no_gpu_for_dxvk(self._NO_VULKAN_INSTANCE),
            "the game was given no Vulkan driver it could load")
        # Vulkan is there, and none of its GPUs will do (#83, #444, #496):
        # DXVK names each one before it skips it, and Wine's own lines can
        # come in between.
        skipped = ("info:  Found device: Intel(R) HD Graphics 4600 "
                   "( 26.1.5)\n"
                   "0118:err:module:import_dll Library x.dll not found\n"
                   "info:    Skipping: Device does not support Vulkan 1.3\n")
        for seen in ("", skipped, skipped * 2):
            self.assertEqual(
                gamesetup.no_gpu_for_dxvk(
                    "info:  DXVK: v3.0.1\n" + seen +
                    "warn:  DXVK: No adapters found. Please check your "
                    "device filter settings\n"
                    "warn:  and Vulkan drivers. A Vulkan 1.3 capable setup "
                    "is required.\n"
                    "err:   Failed to initialize DXVK.\n"),
                "DXVK found no graphics card it can use")
        self.assertEqual(
            gamesetup.no_gpu_for_dxvk(
                "err:   DxvkInstance::enumAdapters: Failed to enumerate "
                "adapters\n"),
            "DXVK found no graphics card it can use")

    def test_a_launch_that_opened_a_gpu_needs_no_legacy(self):
        for opened in (
                "0118:011c:trace:vkdevice:vkCreateDevice \"AMD Radeon RX "
                "7600 (RADV NAVI33)\", vendor 0x1002, device 0x7480, driver "
                "0x6803001.\n",
                "info:  Found device: AMD Radeon RX 7600 (RADV NAVI33) "
                "(radv 26.3.1)\n"):
            # Another program of the session is what DXVK failed in.
            self.assertIsNone(gamesetup.no_gpu_for_dxvk(
                opened + self._NO_VULKAN_INSTANCE), opened)
        # One card skipped and one kept, on a laptop with two.
        self.assertIsNone(gamesetup.no_gpu_for_dxvk(
            "info:  Found device: Intel(R) HD Graphics 4600 ( 26.1.5)\n"
            "info:    Skipping: Device does not support Vulkan 1.3\n"
            "info:  Found device: NVIDIA GeForce RTX 2060 (NVIDIA 610.1)\n"
            + self._NO_VULKAN_INSTANCE))
        # A runtime that left a driver out is no proof by itself.
        self.assertIsNone(gamesetup.no_gpu_for_dxvk(self._RADV_LEFT_OUT))
        self.assertIsNone(gamesetup.no_gpu_for_dxvk(self._PAGE_FAULT))
        self.assertIsNone(gamesetup.no_gpu_for_dxvk(""))

    def test_a_crash_without_a_record_blames_no_component(self):
        # It used to clear the launcher, the prefix and the GPU driver, which
        # nothing in the log showed.
        hits = self._diagnose(self._PAGE_FAULT)
        self.assertIn(gamesetup.UNLOCATED_CRASH, hits)
        self.assertFalse(any("not the failing component" in hit
                             for hit in hits), hits)

    def test_a_recorded_crash_on_a_virtual_gpu_keeps_its_advice(self):
        with tempfile.TemporaryDirectory() as td:
            card = Path(td) / "card0" / "device"
            card.mkdir(parents=True)
            (card / "vendor").write_text("0x1af4\n")
            hits = self._diagnose_on(self._PAGE_FAULT, Path(td),
                                     crashdump.describe(read_crash()))
        self.assertTrue(any("virtual GPU" in hit for hit in hits), hits)

    def test_a_crash_on_a_virtual_gpu_suggests_the_legacy_renderer(self):
        # A Chromebook's Venus driver: exit 84 until the legacy renderer (#302).
        with tempfile.TemporaryDirectory() as td:
            hits = self._diagnose_on(
                "info:vkd3d-proton: Virtio-GPU Venus (Intel(R) UHD Graphics "
                "(JSL))\n" + self._PAGE_FAULT, Path(td))
        self.assertTrue(any("Legacy compatibility renderer" in hit
                            and "virtual GPU" in hit for hit in hits), hits)

    def test_sysfs_names_a_virtual_gpu_the_log_does_not(self):
        with tempfile.TemporaryDirectory() as td:
            card = Path(td) / "card0" / "device"
            card.mkdir(parents=True)
            (card / "vendor").write_text("0x1af4\n")
            hits = self._diagnose_on(self._PAGE_FAULT, Path(td))
        self.assertTrue(any("virtual GPU" in hit for hit in hits), hits)

    def test_a_crash_on_a_real_gpu_does_not_blame_virtualisation(self):
        with tempfile.TemporaryDirectory() as td:
            card = Path(td) / "card0" / "device"
            card.mkdir(parents=True)
            (card / "vendor").write_text("0x10de\n")
            hits = self._diagnose_on(self._PAGE_FAULT, Path(td))
        self.assertFalse(any("virtual GPU" in hit for hit in hits), hits)

    def test_a_virtual_gpu_that_did_not_crash_is_not_mentioned(self):
        with tempfile.TemporaryDirectory() as td:
            hits = self._diagnose_on("Virtio-GPU Venus\n", Path(td))
        self.assertFalse(any("virtual GPU" in hit for hit in hits), hits)

    def test_ordinary_log_traffic_is_not_a_crash(self):
        hits = self._diagnose(
            "fixme:seh:page fault handling discussed in a fixme\n"
            "info:  DXVK: v3.0.1\n"
        )
        self.assertFalse(
            any("memory access violation" in hit for hit in hits), hits)

    def test_a_refused_licence_is_the_exact_cause_the_launch_reports(self):
        # launch._launch_once raises on this very string (#280), so the rule
        # has to hand it back unchanged.
        hits = self._diagnose(
            "not entitled to this content: Device group is full, please "
            "remove a device and try again\n")
        self.assertIn(gamesetup.LICENCE_REFUSED, hits)

    def test_a_licence_the_service_refused_is_named_with_its_reason(self):
        # #345: the game never started and the launcher said nothing. The
        # -p5 downloader could only say it failed to decode the answer.
        hits = self._diagnose(
            "appxmanifest.xml: 73994240 4913\n"
            "request error: error decoding response body for url "
            "(https://licensing.mp.microsoft.com/v7.0/licenses/content)\n")
        refused = [h for h in hits
                   if h.startswith(gamesetup.LICENCE_SERVICE_REFUSED)]
        self.assertEqual(len(refused), 1, hits)
        self.assertIn("Store account", refused[0])
        # -p7 names the status and Microsoft's reason, and so does the hit.
        hits = self._diagnose(
            "request error: the licensing service refused the request "
            "(HTTP 401): InvalidMsaTicketFormat: There was a problem parsing "
            "the request\n")
        refused = [h for h in hits
                   if h.startswith(gamesetup.LICENCE_SERVICE_REFUSED)]
        self.assertEqual(len(refused), 1, hits)
        self.assertIn("(HTTP 401: InvalidMsaTicketFormat:", refused[0])

    def test_an_error_page_is_named_by_its_title(self):
        # A gateway's HTML page rather than the service's JSON (#514): its
        # first line made the reason "<html>".
        hits = self._diagnose(
            "the licensing service refused the request (HTTP 502): <html>\n"
            "<head><title>502 Bad Gateway</title></head>\n<body>\n"
            "<center><h1>502 Bad Gateway</h1></center>\n</body>\n</html>\n")
        refused = [h for h in hits
                   if h.startswith(gamesetup.LICENCE_SERVICE_REFUSED)]
        self.assertEqual(len(refused), 1, hits)
        self.assertIn("(HTTP 502 Bad Gateway)", refused[0])
        self.assertNotIn("<html>", refused[0])

    def test_a_full_device_group_keeps_its_own_advice(self):
        hits = self._diagnose(
            "request error: the licensing service refused the request "
            "(HTTP 403): not entitled to this content: Device group is full\n")
        self.assertIn(gamesetup.LICENCE_REFUSED, hits)
        self.assertFalse(any(h.startswith(gamesetup.LICENCE_SERVICE_REFUSED)
                             for h in hits), hits)

    def test_a_licence_fetched_without_a_network_is_named(self):
        # What xodus-cli printed with the network down (#308): a Store build
        # cannot be decrypted without the key Microsoft hands out per launch.
        hits = self._diagnose(
            "appxmanifest.xml: 73994240 4913\n\n"
            "thread 'main' (277526) panicked at "
            "crates/xodus-cli/src/license.rs:51:6:\n"
            "called `Result::unwrap()` on an `Err` value: Request(reqwest::"
            "Error { kind: Request, url: \"https://login.live.com/RST2.srf\", "
            "source: hyper_util::client::legacy::Error(Connect, ConnectError("
            "\"dns error\", Custom { kind: Uncategorized, error: \"failed to "
            "lookup address information: Temporary failure in name "
            "resolution\" })) })\n"
            "note: run with `RUST_BACKTRACE=1` environment variable to "
            "display a backtrace\n")
        self.assertIn(gamesetup.LICENCE_UNREACHABLE, hits)
        self.assertIn("internet connection", gamesetup.LICENCE_UNREACHABLE)
        # login.live.com and "failed" in the same panic are not a sign-in
        # the player can do anything about.
        self.assertFalse(any(hit.startswith("Microsoft sign-in failed")
                             for hit in hits), hits)

    def test_an_unreachable_licence_is_named_without_a_panic(self):
        # xodus-cli from -p9 on reports the exchange it could not make instead
        # of panicking; this is what it printed with no network namespace.
        hits = self._diagnose(
            "could not exchange this device's Microsoft session: Error making "
            "a request reqwest::Error { kind: Request, url: \"https://login."
            "live.com/RST2.srf\", source: hyper_util::client::legacy::Error("
            "Connect, ConnectError(\"dns error\", Custom { kind: "
            "Uncategorized, error: \"failed to lookup address information: "
            "Temporary failure in name resolution\" })) }\n")
        self.assertIn(gamesetup.LICENCE_UNREACHABLE, hits)
        self.assertNotIn(gamesetup.STORE_SESSION_REFUSED, hits)

    def test_a_device_session_microsoft_refused_is_named(self):
        # minecraft.log of every PLAY about sixty days after the Store sign-in,
        # with xodus-cli up to -p8 (#367). It read "No known cause".
        hits = self._diagnose(
            "resources.pri: 73756672 1192\n\n"
            "thread 'main' (4736) panicked at "
            "crates/xodus/src/api/live/mod.rs:79:14:\n"
            "not implemented: Exchange token supports only singular token "
            "right now Fault(Fault)\n"
            "note: run with `RUST_BACKTRACE=1` environment variable to "
            "display a backtrace\n")
        self.assertIn(gamesetup.STORE_SESSION_REFUSED, hits)
        self.assertIn("signs it out", gamesetup.STORE_SESSION_REFUSED)
        # #512: that menu has no Sign out for the Store account.
        self.assertNotIn("account menu", gamesetup.STORE_SESSION_REFUSED)
        self.assertNotIn(gamesetup.LICENCE_UNREACHABLE, hits)

    def test_a_session_refused_even_signed_in_afresh_is_named(self):
        hits = self._diagnose(
            "this device's Microsoft session was refused again after signing "
            "it in afresh: login.live.com refused the token request with a "
            "SOAP Fault (reqstatus: 0x80048821)\n")
        self.assertIn(gamesetup.STORE_SESSION_REFUSED, hits)
        self.assertFalse(any(hit.startswith("Microsoft sign-in failed")
                             for hit in hits), hits)

    def test_an_account_session_that_ran_out_is_named(self):
        hits = self._diagnose(
            "not logged in: the Microsoft account's session token in the "
            "keyring has expired (entry expired at 2026-11-24T03:09:36Z); "
            "sign in again\n")
        self.assertIn(gamesetup.STORE_SESSION_REFUSED, hits)

    def test_a_refused_licence_request_is_not_a_refused_session(self):
        # #322: the licensing service refused the ticket, not Live the
        # session. Signing out again changes nothing there.
        hits = self._diagnose(
            "the licensing service refused the request (HTTP 401): "
            "InvalidMsaTicketFormat\n")
        self.assertNotIn(gamesetup.STORE_SESSION_REFUSED, hits)

    def test_other_xodus_panics_are_not_called_offline(self):
        hits = self._diagnose(
            "thread 'main' panicked at crates/xodus-cli/src/run.rs:133:58:\n"
            "called `Result::unwrap()` on an `Err` value: Os { code: 2, "
            "kind: NotFound, message: \"No such file or directory\" }\n")
        self.assertNotIn(gamesetup.LICENCE_UNREACHABLE, hits)


class OnlineDiagnosisTests(unittest.TestCase):
    def _diagnose(self, log, settings, game_log=None):
        with tempfile.TemporaryDirectory() as td:
            logs = Path(td)
            (logs / "proton.log").write_text(log, encoding="utf-8")
            if game_log is not None:
                # As bytes: the launcher writes its lines with "\n" alone,
                # which the preamble's patterns end on.
                (logs / "minecraft.log").write_bytes(game_log.encode())
            with mock.patch.object(gamesetup, "LOGS", logs), \
                    mock.patch.object(gamesetup, "msa_signed_in",
                                      return_value=True), \
                    mock.patch.object(gamesetup, "load_settings",
                                      return_value=settings), \
                    mock.patch.object(gamesetup, "warn"), \
                    mock.patch.object(gamesetup, "info"):
                return gamesetup.diagnose()

    def test_native_identity_missing_after_preauth_is_reported(self):
        hits = self._diagnose(
            "preauth: loaded user/XSTS tokens\n",
            {"force_msa_facet": False},
        )
        self.assertTrue(any("native XGame identity" in hit for hit in hits))

    def test_native_identity_and_preauth_produce_no_auth_warning(self):
        hits = self._diagnose(
            "native XGame identity loaded: TitleId 0x35760c07\n"
            "preauth: loaded user/XSTS tokens\n",
            {"force_msa_facet": False},
        )
        self.assertFalse(any("server" in hit.lower() or "xbox" in hit.lower()
                             for hit in hits))

    def test_normal_uninitialize_stub_is_not_a_missing_xuser(self):
        hits = self._diagnose(
            "00e0:trace:xgameruntime:UninitializeApiImpl stub!\n",
            {},
        )
        self.assertFalse(any("no WineGDK XUser" in hit for hit in hits))

    def test_exact_ntquerywnf_abort_reports_missing_ntdll_patch(self):
        hits = self._diagnose(
            "wine: Call from 00000001 to unimplemented function "
            "ntdll.dll.NtQueryWnfStateData, aborting\n",
            {},
        )
        self.assertTrue(any("ntdll patch missing" in hit for hit in hits))

    def test_healthy_patch_messages_do_not_report_missing_patches(self):
        hits = self._diagnose(
            "info ntdll.NtQueryWnfStateData: already returns "
            "STATUS_NOT_IMPLEMENTED\n"
            "info combase.RoOriginateErrorW: already patched\n",
            {},
        )
        self.assertFalse(any("patch missing" in hit for hit in hits))

    def test_issue_97_user32_failure_is_not_reported_as_ntdll(self):
        hits = self._diagnose(
            "err:module:import_dll Loading library user32.dll (which is needed "
            "by L\"C:\\\\windows\\\\system32\\\\plugplay.exe\") failed "
            "(error c0000020).\n"
            "wine: Call from 00000001 to unimplemented function "
            "user32.dll.BroadcastSystemMessageW, aborting\n"
            "wine: Call from 00000002 to unimplemented function "
            "shell32.dll.SHGetFolderPathW, aborting\n",
            {},
        )
        hit = next(hit for hit in hits if "user32.dll" in hit)
        self.assertIn("Install / Update", hit)
        self.assertNotIn("use Repair", hit)
        self.assertFalse(any("ntdll patch missing" in hit for hit in hits))

    def test_exact_combase_abort_still_reports_missing_patch(self):
        hits = self._diagnose(
            "wine: Unimplemented function "
            "combase.dll.RoOriginateErrorW called at address 00000001\n",
            {},
        )
        self.assertTrue(any("combase patch missing" in hit for hit in hits))

    def test_xuser_stub_still_reports_missing_runtime(self):
        hits = self._diagnose(
            "00e0:fixme:xgameruntime:XUserAddAsync stub!\n",
            {},
        )
        self.assertTrue(any("no WineGDK XUser" in hit for hit in hits))

    def test_a_refused_game_config_is_not_a_missing_xuser(self):
        # #420, #425: Minecraft Dungeons' MicrosoftGame.config has no
        # MSAAppId. The engine refused it, every Gaming Runtime call failed
        # after that, and the E_NOTIMPL of QueryApiImpl told the player to
        # reinstall an engine that has XUser.
        hits = self._diagnose(
            "0024:err:gdkc:load_game_config_once could not load "
            "MicrosoftGame.Config, hr 0x8924010b.\n"
            "0024:err:gdkc:GDKC_InitAPI MicrosoftGame.Config initialization "
            "failed, hr 0x8924010b\n"
            "0024:err:xgameruntime:query_api_result unsupported GDK "
            "QueryApiImpl class {0651aae2-4012-4077-bf84-8b9097090e2c}, "
            "interface {0651aae2-4012-4077-bf84-8b9097090e2c}, "
            "hr 0x80004001.\n",
            {},
        )
        self.assertIn(gamesetup.GAME_CONFIG_REFUSED, hits)
        self.assertFalse(any("no WineGDK XUser" in hit for hit in hits), hits)

    def test_query_api_impl_alone_still_reports_missing_xuser(self):
        # On an engine the launcher does not manage: minecraft.log names
        # none, so the rule is all there is to go by.
        hits = self._diagnose(
            "0024:err:xgameruntime:query_api_result unsupported GDK "
            "QueryApiImpl class {0651aae2-4012-4077-bf84-8b9097090e2c}, "
            "hr 0x80004001.\n",
            {},
        )
        self.assertTrue(any("no WineGDK XUser" in hit for hit in hits))
        self.assertNotIn(gamesetup.GAME_CONFIG_REFUSED, hits)

    def test_the_launchers_own_engine_is_not_said_to_lack_xuser(self):
        # #528: Minecraft Dungeons on wow64-archs-native32, whose
        # MicrosoftGame.config the engine reads since native31, quit after
        # 13 s. The launcher said the engine had no WineGDK XUser and to
        # reinstall it; the player did, and nothing changed. Every engine
        # the launcher installs is built with XUser, and minecraft.log
        # names the one the launch ran on.
        log = ("0024:err:xgameruntime:query_api_result unsupported GDK "
               "QueryApiImpl class {0651aae2-4012-4077-bf84-8b9097090e2c}, "
               "interface {0651aae2-4012-4077-bf84-8b9097090e2c}, "
               "hr 0x80004001.\n")
        for engine in ("wow64-archs-native32",
                       "wow64-archs-native31, chosen in Settings",
                       "arm64ec-native2"):
            with self.subTest(engine=engine):
                hits = self._diagnose(
                    log, {},
                    game_log=(f"{gamesetup.GAME_LOG_TAG} BedrockOnLinux "
                              f"3.0.2\n{gamesetup.GAME_LOG_TAG} "
                              f"{gamesetup.ENGINE_LINE} {engine}\n"
                              f"{gamesetup.GAME_LOG_TAG} "
                              f"{gamesetup.EXIT_STATUS_LINE} 1, after 13 s\n"))
                self.assertFalse(
                    any("no WineGDK XUser" in hit for hit in hits), hits)

    def test_large_log_keeps_initialization_proof_and_tail(self):
        log = (
            "native XGame identity loaded: TitleId 0x35760c07\n"
            "preauth: loaded user/XSTS credentials\n"
            + "middle\n" * 70000
            + "00e0:trace:xgameruntime:UninitializeApiImpl stub!\n"
        )
        hits = self._diagnose(log, {})
        self.assertFalse(any("no WineGDK XUser" in hit for hit in hits))

    def test_nv_dgc_raw_va_error_reports_driver_guidance(self):
        with tempfile.TemporaryDirectory() as td:
            logs = Path(td)
            (logs / "proton.log").write_text(
                "d3d12_command_signature_init_state_template_dgc_nv: "
                "Root parameter 2 is not a raw VA. Cannot implement command "
                "signature.\n",
                encoding="utf-8",
            )
            with mock.patch.object(gamesetup, "LOGS", logs), \
                    mock.patch.object(gamesetup, "msa_signed_in",
                                      return_value=True), \
                    mock.patch.object(gamesetup, "load_settings",
                                      return_value={}), \
                    mock.patch.object(gamesetup, "warn"), \
                    mock.patch.object(gamesetup, "info"):
                hits = gamesetup.diagnose()
        self.assertEqual(len(hits), 1)
        self.assertIn("Device Generated Commands", hits[0])
        self.assertIn("xe", hits[0])
        self.assertIn("setup --force", hits[0])

    def test_initial_connection_13_reports_host_firewall_and_profile(self):
        hits = self._diagnose(
            "[NetherNet] InitialConnection-13\n",
            {},
        )
        hit = next(hit for hit in hits if "InitialConnection-13" in hit)
        self.assertIn("host firewall", hit)
        self.assertIn("UDP 19132", hit)
        self.assertIn("Private", hit)

    def test_initial_connection_25_reports_stale_host_session(self):
        hits = self._diagnose(
            "RakNet error InitialConnection-25: world is full\n",
            {},
        )
        hit = next(hit for hit in hits if "InitialConnection-25" in hit)
        self.assertIn("stale", hit)
        self.assertIn("NetherNet/RakNet", hit)
        self.assertIn("Public to Private", hit)
        self.assertIn("toggle Multiplayer Game", hit)
        self.assertIn("requires the host owner", hit)
        self.assertIn("fully restart both games", hit)
        self.assertIn("Bedrock Dedicated Server", hit)

    def test_explicit_version_mismatch_reports_exact_host_version(self):
        hits = self._diagnose(
            "Connection refused: IncompatibleVersion; "
            "client build 47475267, host build 47475290\n",
            {},
        )
        hit = next(hit for hit in hits if "version mismatch" in hit)
        self.assertIn("exactly the host's", hit)

    def test_version_number_without_mismatch_signature_is_not_flagged(self):
        hits = self._diagnose(
            "Minecraft version 1.21.90 initialized successfully\n",
            {},
        )
        self.assertFalse(any("version mismatch" in hit for hit in hits))

    def test_vulkan_13_no_adapters_offers_opengl_renderer(self):
        hits = self._diagnose(
            "Found device: Intel(R) HD Graphics 4600 (HSW GT2)\n"
            "Skipping: Device does not support Vulkan 1.3\n"
            "DXVK: No adapters found. Please check your device filter settings "
            "and Vulkan setup.\n"
            "A Vulkan 1.3 capable setup is required.\n"
            "Failed to initialize DXVK.\n",
            {},
        )
        hit = next(hit for hit in hits if "renderer=opengl" in hit)
        self.assertIn("Legacy compatibility renderer", hit)
        self.assertIn("Vulkan 1.3", hit)

    def test_too_little_push_data_offers_the_legacy_renderer(self):
        # What DXVK 3.0.1 says at info level on Intel before Mesa 25.0.
        hits = self._diagnose(
            "info:  Found device: Intel(R) UHD Graphics (JSL) (Intel "
            "open-source Mesa driver 23.2.1)\n"
            "info:    Skipping: Device does not support 256 of push data\n"
            "warn:  DXVK: No adapters found. Please check your device "
            "filter settings\n"
            "warn:  and Vulkan drivers. A Vulkan 1.3 capable setup is "
            "required.\n"
            "err:   Failed to initialize DXVK.\n",
            {},
        )
        self.assertEqual(hits.count(gamesetup.DXVK_NO_ADAPTER), 1, hits)
        self.assertIn("256 bytes of push data", gamesetup.DXVK_NO_ADAPTER)
        self.assertIn("Mesa 25.0", gamesetup.DXVK_NO_ADAPTER)

    def test_an_nvidia_driver_without_vulkan_13_offers_the_legacy_renderer(
            self):
        # What DXVK 3.0.1 says on a Kepler GeForce under the 470 series
        # (#496), and what the notice has to name for it.
        hits = self._diagnose(
            "info:  Found device: NVIDIA GeForce GTX 760 (NVIDIA "
            "470.256.2)\n"
            "info:    Skipping: Device does not support Vulkan 1.3\n"
            "warn:  DXVK: No adapters found. Please check your device "
            "filter settings\n"
            "warn:  and Vulkan drivers. A Vulkan 1.3 capable setup is "
            "required.\n",
            {},
        )
        self.assertEqual(hits.count(gamesetup.DXVK_NO_ADAPTER), 1, hits)
        self.assertIn("NVIDIA's from driver 510.47.03",
                      gamesetup.DXVK_NO_ADAPTER)
        self.assertIn("470 series", gamesetup.DXVK_NO_ADAPTER)

    def test_llvmpipe_is_not_misdiagnosed_as_old_gpu_fallback(self):
        hits = self._diagnose(
            "Found device: llvmpipe (LLVM 19.1.7, 256 bits)\n"
            "Skipping: Device does not support Vulkan 1.3\n"
            "DXVK: No adapters found.\n"
            "Failed to initialize DXVK.\n",
            {},
        )
        self.assertTrue(any("software rendering (llvmpipe)" in hit
                            for hit in hits))
        self.assertFalse(any("renderer=opengl" in hit for hit in hits))

    def test_no_adapters_without_vulkan_13_signature_is_not_flagged(self):
        hits = self._diagnose(
            "DXVK: No adapters found because device filter excluded all GPUs\n",
            {},
        )
        self.assertFalse(any("renderer=opengl" in hit for hit in hits))

    def test_launcher_owned_custom_env_override_is_surfaced(self):
        # An override that breaks the launch can leave nothing matchable in
        # the log, so this hit comes from the field itself. Issue #134 ended
        # in three full reinstalls because nothing ever named the field.
        hits = self._diagnose(
            "info:  Game: Minecraft.Windows.exe\n",
            {"custom_env": "PROTON_USE_WINED3D=1 MANGOHUD=1"},
        )
        self.assertTrue(any("PROTON_USE_WINED3D" in hit for hit in hits), hits)
        self.assertTrue(any("legacy renderer" in hit for hit in hits), hits)

    def test_546_another_override_is_not_blamed_on_the_renderer(self):
        """PROTON_ENABLE_WAYLAND was named, then PROTON_USE_WINED3D, which
        the player had not set, was explained."""
        hits = self._diagnose(
            "clean launch log",
            {"custom_env": "PROTON_ENABLE_WAYLAND=1"},
        )
        said = [hit for hit in hits if "PROTON_ENABLE_WAYLAND" in hit]
        self.assertEqual(len(said), 1, hits)
        self.assertNotIn("WINED3D", said[0])
        self.assertTrue(
            any("Advanced custom-environment" in hit for hit in hits), hits)
        # Only launcher-owned variables are second-guessed.
        self.assertFalse(any("MANGOHUD" in hit for hit in hits), hits)

    def test_custom_env_without_launcher_variables_is_not_flagged(self):
        hits = self._diagnose(
            "info:  Game: Minecraft.Windows.exe\n",
            {"custom_env": "MANGOHUD=1 DXVK_HUD=fps"},
        )
        self.assertFalse(
            any("custom-environment" in hit for hit in hits), hits)


if __name__ == "__main__":
    unittest.main()


class LauncherLinesInTheGameLogTests(unittest.TestCase):
    """bol.launch writes its own lines at the top of minecraft.log (#375).

    They explain a refused sign-in in words the rules also look for, so they
    must not come back from diagnose() as a cause of their own.
    """

    LINE = ("Xbox Live: session NOT prepared (stage: microsoft-token). "
            "Microsoft login failed with invalid_grant.")

    def _diagnose(self, log):
        with tempfile.TemporaryDirectory() as td:
            logs = Path(td)
            (logs / "minecraft.log").write_text(log, encoding="utf-8")
            with mock.patch.object(gamesetup, "LOGS", logs), \
                    mock.patch.object(gamesetup, "msa_signed_in",
                                      return_value=True), \
                    mock.patch.object(gamesetup, "load_settings",
                                      return_value={}), \
                    mock.patch.object(gamesetup, "warn"), \
                    mock.patch.object(gamesetup, "info"):
                return gamesetup.diagnose(quiet=True)

    def test_the_launchers_lines_are_not_read_as_the_games(self):
        self.assertEqual(
            self._diagnose(gamesetup.GAME_LOG_TAG + " " + self.LINE + "\n"
                           "INFO: umu-launcher version 1.4.3\n"), [])

    def test_the_same_words_from_the_game_still_count(self):
        hits = self._diagnose(self.LINE + "\n")
        self.assertTrue(any("sign-in failed in-game" in hit for hit in hits),
                        hits)

    def test_an_outage_asks_for_no_new_sign_in(self):
        """The game fails to sign in the same way when Xbox Live is down, and
        "sign in again" is then the wrong thing to do (#543)."""
        game = "Authentication failed\n"
        for message, expected in (
                (auth._XBL_PREAUTH_MESSAGES["outage"],
                 [gamesetup.XBOX_OUTAGE]),
                (auth._XBL_PREAUTH_MESSAGES["network"], None)):
            line = (f"{gamesetup.GAME_LOG_TAG} {gamesetup.XBOX_LINE} session "
                    f"NOT prepared (stage: device-auth). {message}\n")
            hits = self._diagnose(line + game)
            if expected is None:
                self.assertIn("sign-in failed in-game", hits[0])
            else:
                self.assertEqual(hits, expected)
            # A launch that failed some other way is not put down to it.
            self.assertEqual(self._diagnose(line), [])


class UwpLaunchDiagnosisTests(unittest.TestCase):
    """A UWP build runs on wine-uwp and writes no proton.log: the one in the
    folder is an earlier GDK launch's, and its causes are not this one's
    (#423, #424)."""

    CRASH = ("wine: Unhandled page fault on read access to 0000000000000008 "
             "at address 0000000140427AB5 (thread 0118), starting "
             "debugger...\n")

    def _diagnose(self, game_log):
        with tempfile.TemporaryDirectory() as td:
            logs = Path(td)
            (logs / "proton.log").write_text(self.CRASH, encoding="utf-8")
            (logs / "minecraft.log").write_text(game_log, encoding="utf-8")
            with mock.patch.object(gamesetup, "LOGS", logs), \
                    mock.patch.object(gamesetup, "msa_signed_in",
                                      return_value=True), \
                    mock.patch.object(gamesetup, "load_settings",
                                      return_value={}), \
                    mock.patch.object(gamesetup, "warn"), \
                    mock.patch.object(gamesetup, "info"):
                return gamesetup.diagnose(quiet=True)

    def test_an_earlier_launchs_engine_log_is_not_read(self):
        hits = self._diagnose(
            f"{gamesetup.GAME_LOG_TAG} BedrockOnLinux 3.0.1\n"
            f"{gamesetup.GAME_LOG_TAG} {gamesetup.UWP_ENGINE_LINE} "
            "v2026.11.17, Minecraft for Windows (UWP) 1.21.51.1\n"
            "0128:trace:loaddll:build_module Loaded start.exe\n")
        self.assertEqual(hits, [])

    def test_after_a_gdk_launch_it_still_is(self):
        hits = self._diagnose(f"{gamesetup.GAME_LOG_TAG} BedrockOnLinux "
                              "3.0.1\nINFO: umu-launcher version 1.4.3\n")
        self.assertTrue(
            any("memory access violation" in hit for hit in hits), hits)
