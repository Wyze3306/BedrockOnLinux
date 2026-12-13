"""RADV's full synchronisation after a session it lost the GPU in (#464, #484)."""
# SPDX-License-Identifier: MIT

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import gamesetup, launch, radvguard
from tests.test_launch import ReadyLaunchHarness

# The lines of #484's game log (RX 5700, Mesa 26.3.1, BedrockOnLinux 3.0.0),
# as the engine and RADV wrote them.
DEVICE_484 = (
    '011c:trace:vkdevice:vkCreateDevice "Radeon RX 5700 / 5700 XT", '
    'vendor 0x1002, device 0x731f, driver 0x6803001.\n')
LOSS_484 = (
    "9916.163:0118:01c8:info:vkd3d-proton:vkd3d_pipeline_library_disk_"
    "thread_main: Flushing disk cache (wakeup counter since last flush = "
    "691).\n"
    "radv/amdgpu: The CS has been cancelled because the context is lost. "
    "This context is innocent.\n"
    "radv: GPUVM fault detected at address 0x8002027ed000.\n"
    "GCVM_L2_PROTECTION_FAULT_STATUS: 0x701031\n"
    "\t CLIENT_ID: 0x8\n"
    "\t MORE_FAULTS: 1\n"
    "\t WALKER_ERROR: 0\n"
    "\t PERMISSION_FAULTS: 3\n"
    "\t MAPPING_ERROR: 0\n"
    "\t RW: 0\n"
    "9926.321:0118:01d0:err:vkd3d-proton:d3d12_command_queue_execute: "
    "Failed to submit queue(s), vr -4.\n")
# #464 (RX 7600 XT): RADV found the game's own context guilty.
LOSS_464 = (
    "radv/amdgpu: The CS has been cancelled because the context is lost. "
    "This context is guilty of a hard recovery.\n"
    "radv: GPUVM fault detected at address 0x80021a29f000.\n"
    "GCVM_L2_PROTECTION_FAULT_STATUS: 0x601031\n"
    "err:   DxvkSubmissionQueue: Command submission failed: "
    "VK_ERROR_DEVICE_LOST\n")
# Another program hung the GPU: the game's context was reset, innocent, and
# its own address space had no fault.
INNOCENT_ONLY = (
    "radv/amdgpu: The CS has been cancelled because the context is lost. "
    "This context is innocent.\n"
    "err:   DxvkSubmissionQueue: Command submission failed: "
    "VK_ERROR_DEVICE_LOST\n")
NVIDIA_DEVICE = (
    '0118:011c:trace:vkdevice:vkCreateDevice "NVIDIA GeForce RTX 4060", '
    'vendor 0x10de, device 0x2882, driver 0x89b28100.\n')


class VersionTests(unittest.TestCase):
    def test_radvs_driver_version_is_mesas_release(self):
        self.assertEqual(radvguard.driver_version("0x6803001"), "26.3.1")
        self.assertEqual(radvguard.driver_version("0x6802008"), "26.2.8")
        self.assertEqual(radvguard.driver_version(0x6801006), "26.1.6")
        self.assertIsNone(radvguard.driver_version("0"))
        self.assertIsNone(radvguard.driver_version("junk"))

    def test_a_packaged_version_is_compared_by_its_release(self):
        self.assertEqual(radvguard.mesa_release("26.3.1-arch3.5"), "26.3.1")
        self.assertEqual(radvguard.mesa_release("26.3.1-1"), "26.3.1")
        self.assertEqual(radvguard.mesa_release("26.3"), "26.3.0")
        self.assertIsNone(radvguard.mesa_release(None))
        self.assertIsNone(radvguard.mesa_release("unknown"))


class SessionLogTests(unittest.TestCase):
    def _read(self, *texts):
        with tempfile.TemporaryDirectory() as td:
            paths = []
            for index, text in enumerate(texts):
                path = Path(td) / f"log{index}"
                path.write_text(text, encoding="utf-8")
                paths.append(path)
            return radvguard.read_session(paths + [Path(td) / "missing"])

    def test_the_484_fault_is_the_games_own_loss(self):
        seen = self._read(DEVICE_484 + "x" * 4096 + "\n" + LOSS_484)
        self.assertTrue(radvguard.is_loss(seen))
        self.assertEqual(seen["driver"], "26.3.1")
        self.assertEqual(seen["device"], "1002:731f")
        self.assertEqual(seen["gpu"], "Radeon RX 5700 / 5700 XT")
        self.assertEqual(seen["address"], "0x8002027ed000")
        self.assertEqual(seen["status"], "0x701031")
        self.assertNotIn("guilty", seen)

    def test_the_device_line_and_the_loss_may_be_in_different_logs(self):
        # Wine's lines go to proton.log when Proton's log is on; RADV's to
        # the game's stderr, minecraft.log.
        seen = self._read(LOSS_464, DEVICE_484)
        self.assertTrue(seen["guilty"])
        self.assertEqual(seen["driver"], "26.3.1")
        self.assertEqual(seen["address"], "0x80021a29f000")

    def test_an_innocent_reset_with_no_fault_of_the_game_is_not_its_loss(self):
        seen = self._read(DEVICE_484 + INNOCENT_ONLY)
        self.assertFalse(radvguard.is_loss(seen))
        self.assertEqual(seen["driver"], "26.3.1")

    def test_another_vendors_device_loss_is_not_radvs(self):
        seen = self._read(NVIDIA_DEVICE + "err: VK_ERROR_DEVICE_LOST\n")
        self.assertFalse(radvguard.is_loss(seen))
        self.assertNotIn("driver", seen)

    def test_a_loss_after_megabytes_of_errors_is_still_found(self):
        noise = ("9926.330:0118:01d0:err:vkd3d-proton:dxgi_vk_swap_chain_"
                 "wait_semaphore: Failed to wait for present semaphore, "
                 "vr -4.\n") * 200000
        seen = self._read(DEVICE_484 + noise + LOSS_484 + noise)
        self.assertEqual(seen["address"], "0x8002027ed000")


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.state = self.root / radvguard.STATE_NAME
        self.log = self.root / "minecraft.log"

    def tearDown(self):
        self.directory.cleanup()

    def _session(self, text, guarded=False, mesa=None):
        self.log.write_text(text, encoding="utf-8")
        return radvguard.after_session([self.log], self.state, guarded,
                                       mesa=mesa)

    def test_a_loss_on_mesa_26_3_1_turns_the_guard_on_for_that_mesa(self):
        notice = self._session(DEVICE_484 + LOSS_484)
        self.assertTrue(notice.startswith(radvguard.NOTICE_LEAD))
        self.assertIn("Mesa 26.3.1", notice)
        self.assertIn("Mesa 26.3 changed how RADV orders", notice)
        self.assertIn("RADV_DEBUG=syncshaders", notice)
        record = json.loads(self.state.read_text())
        self.assertEqual(record["driver"], "26.3.1")
        self.assertEqual(record["losses"], 1)
        self.assertEqual(record["guarded_losses"], 0)
        env = {"RADV_DEBUG": "nofastclears"}
        on, message = radvguard.configure(env, self.state, environ={},
                                          mesa=lambda: "26.3.1-arch3.5")
        self.assertTrue(on)
        self.assertEqual(env["RADV_DEBUG"], "nofastclears,syncshaders")
        self.assertEqual(env["radv_wait_for_vm_map_updates"], "true")
        self.assertIn("Mesa 26.3.1", message)
        self.assertIn("BOL_RADV_GUARD=0", message)

    def test_without_a_loss_nothing_changes(self):
        self.assertIsNone(self._session(DEVICE_484 + INNOCENT_ONLY))
        self.assertFalse(self.state.exists())
        env = {}
        self.assertEqual(radvguard.configure(env, self.state, environ={},
                                             mesa=lambda: "26.3.1"),
                         (False, None))
        self.assertEqual(env, {})

    def test_the_guard_goes_once_mesa_is_updated(self):
        self._session(DEVICE_484 + LOSS_484)
        env = {}
        on, message = radvguard.configure(env, self.state, environ={},
                                          mesa=lambda: "26.3.3-arch1.1")
        self.assertFalse(on)
        self.assertEqual(env, {})
        self.assertIn("from 26.3.1 to 26.3.3", message)
        self.assertFalse(self.state.exists())

    def test_a_mesa_that_cannot_be_read_keeps_the_guard(self):
        self._session(DEVICE_484 + LOSS_484)
        env = {"RADV_DEBUG": "syncshaders"}
        on, _ = radvguard.configure(env, self.state, environ={},
                                    mesa=lambda: None)
        self.assertTrue(on)
        self.assertEqual(env["RADV_DEBUG"], "syncshaders")

    def test_guarded_reads_the_environment_the_game_got(self):
        self.assertTrue(radvguard.guarded({"RADV_DEBUG": "nodcc,syncshaders"}))
        self.assertTrue(radvguard.guarded({"RADV_DEBUG": "syncshaders"}))
        self.assertFalse(radvguard.guarded({"RADV_DEBUG": "nodcc"}))
        self.assertFalse(radvguard.guarded({}))

    def test_the_player_can_turn_it_off(self):
        self._session(DEVICE_484 + LOSS_484)
        env = {}
        self.assertEqual(
            radvguard.configure(env, self.state,
                                environ={"BOL_RADV_GUARD": "0"},
                                mesa=lambda: "26.3.1"),
            (False, None))
        self.assertEqual(env, {})
        self.assertTrue(self.state.exists())

    def test_a_loss_with_the_guard_on_says_it_did_not_help(self):
        self._session(DEVICE_484 + LOSS_484)
        notice = self._session(DEVICE_484 + LOSS_464, guarded=True)
        self.assertTrue(notice.startswith(radvguard.NOTICE_LEAD + " again"))
        self.assertIn("install another Mesa version", notice)
        self.assertIn("26.2.8", notice)
        record = json.loads(self.state.read_text())
        self.assertEqual(record["losses"], 2)
        self.assertEqual(record["guarded_losses"], 1)
        self.assertEqual(record["address"], "0x80021a29f000")

    def test_a_session_on_another_mesa_forgets_the_record(self):
        self._session(DEVICE_484 + LOSS_484)
        self.assertIsNone(self._session(DEVICE_484 + "fine\n"))
        self.assertTrue(self.state.exists())
        self.assertIsNone(self._session(
            DEVICE_484.replace("0x6803001", "0x6803003") + "fine\n"))
        self.assertFalse(self.state.exists())

    def test_a_loss_with_no_version_to_tie_a_guard_to_only_tells(self):
        notice = self._session(LOSS_484, mesa=lambda: None)
        self.assertTrue(notice.startswith(radvguard.NOTICE_LEAD))
        self.assertNotIn("From the next launch", notice)
        self.assertFalse(self.state.exists())

    def test_the_installed_mesa_names_a_loss_whose_logs_do_not(self):
        notice = self._session(LOSS_484, mesa=lambda: "26.3.2-1")
        self.assertIn("Mesa 26.3.2", notice)
        self.assertEqual(json.loads(self.state.read_text())["driver"],
                         "26.3.2")

    def test_a_loss_on_a_mesa_before_26_3_says_nothing_about_26_3(self):
        notice = self._session(
            DEVICE_484.replace("0x6803001", "0x6802008") + LOSS_484)
        self.assertIn("Mesa 26.2.8", notice)
        self.assertNotIn("Mesa 26.3 changed", notice)


class DiagnoseTests(unittest.TestCase):
    def _diagnose(self, text):
        with tempfile.TemporaryDirectory() as td:
            logs = Path(td)
            (logs / "minecraft.log").write_text(text, encoding="utf-8")
            with mock.patch.object(gamesetup, "LOGS", logs), \
                    mock.patch.object(gamesetup, "msa_signed_in",
                                      return_value=True), \
                    mock.patch.object(gamesetup, "load_settings",
                                      return_value={}), \
                    mock.patch.object(gamesetup, "warn"), \
                    mock.patch.object(gamesetup, "info"):
                return gamesetup.diagnose()

    def test_radvs_own_loss_is_named_instead_of_a_generic_gpu_crash(self):
        hits = self._diagnose(DEVICE_484 + LOSS_464)
        self.assertIn(radvguard.LOSS_CAUSE, hits)
        self.assertNotIn(gamesetup.GPU_CRASH, hits)

    def test_another_device_loss_keeps_the_generic_cause(self):
        hits = self._diagnose(DEVICE_484 + INNOCENT_ONLY)
        self.assertNotIn(radvguard.LOSS_CAUSE, hits)
        self.assertIn(gamesetup.GPU_CRASH, hits)


class GuardLaunchTests(ReadyLaunchHarness, unittest.TestCase):
    """The whole round: a session loses the GPU, the next one is guarded."""

    def _play(self, root, game_output=b"", custom_env=None, mesa="26.3.1"):
        seen = {}

        def popen(_command, **kwargs):
            seen["env"] = dict(kwargs["env"])
            os.write(kwargs["stdout"].fileno(),
                     b"INFO: umu-launcher\n" + game_output)
            proc = mock.Mock()
            proc.wait.return_value = 0
            return proc

        notices = []
        settings = {"custom_env": custom_env} if custom_env else None
        with mock.patch("bol.report.mesa_version", return_value=mesa):
            rc = self._exercise_ready_launch(
                root, popen, lambda: "owned-token", lambda _token: True,
                notices=notices, extra_settings=settings)
        self.assertEqual(rc, 0)
        return seen["env"], notices

    def test_a_lost_gpu_guards_the_next_launch_and_the_player_is_told(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            env, notices = self._play(
                root, (DEVICE_484 + LOSS_484).encode())
            # The session that lost it ran as always.
            self.assertNotIn("syncshaders", env.get("RADV_DEBUG", ""))
            self.assertNotIn("radv_wait_for_vm_map_updates", env)
            self.assertEqual(len(notices), 1)
            self.assertEqual(launch.session_notice_title(notices[0]),
                             launch.GPU_LOSS_NOTICE_TITLE)
            self.assertTrue((root / "data" / radvguard.STATE_NAME).exists())
            env, notices = self._play(root)
            self.assertIn("syncshaders", env["RADV_DEBUG"].split(","))
            self.assertEqual(env["radv_wait_for_vm_map_updates"], "true")
            self.assertEqual(notices, [])
            self.assertTrue(any(
                "lost the GPU in an earlier session" in line
                for line in self._warnings()))

    def test_the_custom_environment_keeps_the_last_word(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._play(root, (DEVICE_484 + LOSS_484).encode())
            env, _ = self._play(root, custom_env="RADV_DEBUG=nodcc")
            self.assertEqual(env["RADV_DEBUG"], "nodcc")
            env, _ = self._play(root, custom_env="BOL_RADV_GUARD=0")
            self.assertNotIn("RADV_DEBUG", env)
            self.assertNotIn("radv_wait_for_vm_map_updates", env)

    def test_a_guard_the_custom_environment_took_away_was_not_tried(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            loss = (DEVICE_484 + LOSS_484).encode()
            self._play(root, loss)
            _, notices = self._play(root, loss,
                                    custom_env="RADV_DEBUG=nodcc")
            self.assertNotIn(" again", notices[0])
            record = json.loads(
                (root / "data" / radvguard.STATE_NAME).read_text())
            self.assertEqual((record["losses"], record["guarded_losses"]),
                             (2, 0))
            _, notices = self._play(root, loss)
            self.assertTrue(notices[0].startswith(
                radvguard.NOTICE_LEAD + " again"))

    def test_an_updated_mesa_runs_unguarded_again(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self._play(root, (DEVICE_484 + LOSS_484).encode())
            env, _ = self._play(root, mesa="26.3.3")
            self.assertNotIn("RADV_DEBUG", env)
            self.assertFalse((root / "data" / radvguard.STATE_NAME).exists())


if __name__ == "__main__":
    unittest.main()
