"""Tests for the no-GPU-open launch safety gate."""
# SPDX-License-Identifier: MIT

import ctypes
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bol import gpu_safety, prefix


def _live_pid(test):
    """A process other than this one, alive until the test ends.

    It stands in for another launcher that is still running. The test
    process cannot: a marker naming it without a start time can only be
    a recycled PID (#299), and the parent can be PID 1 in a sandbox.
    """
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"])
    test.addCleanup(child.wait)
    test.addCleanup(child.kill)
    return child.pid


def result(stdout="", stderr="", returncode=0):
    return SimpleNamespace(stdout=stdout, stderr=stderr, returncode=returncode)


class GraphicsSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        root = Path(self.tempdir.name)
        self.marker = root / "gpu-launch.json"
        self.ack = root / "gpu-ack.json"
        self.patchers = [
            mock.patch.object(gpu_safety, "GPU_LAUNCH_MARKER", self.marker),
            mock.patch.object(gpu_safety, "GPU_SAFETY_ACK", self.ack),
            mock.patch.object(gpu_safety, "_boot_id", return_value="boot-now"),
            # The library fallback would otherwise ask the test host's own X
            # server; tests that need it pass provider_probe.
            mock.patch.object(gpu_safety, "_randr_provider_count",
                              return_value=None),
        ]
        for patcher in self.patchers:
            patcher.start()

    def tearDown(self):
        for patcher in reversed(self.patchers):
            patcher.stop()
        self.tempdir.cleanup()

    @staticmethod
    def clean_journal(*_args, **_kwargs):
        return result()

    def test_x11_zero_provider_is_blocked(self):
        def xrandr(*_args, **_kwargs):
            return result("Providers: number : 0\n")

        with mock.patch.object(gpu_safety, "_nvidia_device_with_mesa_glx",
                               return_value=False):
            problem = gpu_safety.graphics_safety_problem(
                {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"},
                xrandr_runner=xrandr,
                journal_runner=self.clean_journal,
            )
        self.assertIn("zero RandR GPU providers", problem)

    def test_inside_muvm_the_bridged_display_is_not_asked(self):
        # muvm's DISPLAY reaches the host's server; the game draws on the
        # microVM's virtual GPU, which no provider there stands for (#250).
        def xrandr(*_args, **_kwargs):
            raise AssertionError("RandR must not be asked inside muvm")

        self.assertIsNone(gpu_safety.graphics_safety_problem(
            {"DISPLAY": ":1", "BOL_IN_MUVM": "1"},
            xrandr_runner=xrandr,
            provider_probe=xrandr,
            journal_runner=self.clean_journal,
        ))

    def test_x11_hardware_provider_is_allowed(self):
        def xrandr(*_args, **_kwargs):
            return result("Providers: number : 1\n")

        with mock.patch.object(
                gpu_safety, "_nvidia_device_with_mesa_glx",
                side_effect=AssertionError(
                    "a healthy provider must not inspect global PRIME state")):
            self.assertIsNone(gpu_safety.graphics_safety_problem(
                {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"},
                xrandr_runner=xrandr,
                journal_runner=self.clean_journal,
            ))

    def test_healthy_prime_hybrid_is_not_blocked_by_global_mesa_glx(self):
        def xrandr(*_args, **_kwargs):
            return result("Providers: number : 2\n")

        # An Intel/AMD provider can legitimately drive X while an NVIDIA dGPU
        # is loaded for PRIME offload. The global alternatives link alone does
        # not identify which GPU backs this X screen.
        with mock.patch.object(
                gpu_safety, "_nvidia_device_with_mesa_glx",
                side_effect=AssertionError("must not inspect split GLX")):
            self.assertIsNone(gpu_safety.graphics_safety_problem(
                {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"},
                xrandr_runner=xrandr,
                journal_runner=self.clean_journal,
            ))

    def test_zero_provider_can_include_nvidia_split_state_as_a_hint(self):
        def xrandr(*_args, **_kwargs):
            return result("Providers: number : 0\n")

        with mock.patch.object(gpu_safety, "_nvidia_device_with_mesa_glx",
                               return_value=True):
            problem = gpu_safety.graphics_safety_problem(
                {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"},
                xrandr_runner=xrandr,
                journal_runner=self.clean_journal,
            )
        self.assertIn("zero RandR GPU providers", problem)
        self.assertIn("mesa-diverted", problem)

    def test_x11_missing_xrandr_is_unknown_and_blocked(self):
        with mock.patch.object(gpu_safety.shutil, "which", return_value=None), \
                mock.patch.object(gpu_safety, "_kernel_driver_fault_scope",
                                  return_value=None), \
                mock.patch.object(gpu_safety, "_xorg_software_fallback",
                                  return_value=False):
            problem = gpu_safety.graphics_safety_problem(
                {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"})
        self.assertIn("could not verify any X11 hardware provider", problem)

    def test_missing_xrandr_counts_providers_through_libxrandr(self):
        # The Flatpak's GNOME runtime ships no xrandr, so every X11 session
        # was refused before the library was asked (#259).
        with mock.patch.object(gpu_safety.shutil, "which", return_value=None), \
                mock.patch.object(
                    gpu_safety, "_nvidia_device_with_mesa_glx",
                    side_effect=AssertionError(
                        "a healthy provider must not inspect PRIME state")):
            self.assertIsNone(gpu_safety.graphics_safety_problem(
                {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"},
                journal_runner=self.clean_journal,
                provider_probe=lambda _env: 1,
            ))

    def test_sandboxed_game_mode_without_xrandr_is_allowed(self):
        with mock.patch.object(gpu_safety.shutil, "which", return_value=None):
            self.assertIsNone(gpu_safety.graphics_safety_problem(
                {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"},
                journal_runner=self.clean_journal,
                atom_probe=lambda _env: True,
                provider_probe=lambda _env: 0,
            ))

    def test_library_zero_provider_count_is_still_blocked(self):
        with mock.patch.object(gpu_safety.shutil, "which", return_value=None), \
                mock.patch.object(gpu_safety, "_nvidia_device_with_mesa_glx",
                                  return_value=False):
            problem = gpu_safety.graphics_safety_problem(
                {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"},
                journal_runner=self.clean_journal,
                atom_probe=lambda _env: False,
                provider_probe=lambda _env: 0,
            )
        self.assertIn("zero RandR GPU providers", problem)

    def test_a_parsed_xrandr_answer_is_not_asked_again(self):
        def xrandr(*_args, **_kwargs):
            return result("Providers: number : 1\n")

        def must_not_run(_env):
            raise AssertionError("xrandr already counted the providers")

        self.assertIsNone(gpu_safety.graphics_safety_problem(
            {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"},
            xrandr_runner=xrandr,
            journal_runner=self.clean_journal,
            provider_probe=must_not_run,
        ))

    def test_x11_xrandr_timeout_is_unknown_and_blocked(self):
        def timeout(*_args, **_kwargs):
            raise subprocess.TimeoutExpired("xrandr", 4)

        with mock.patch.object(gpu_safety, "_xorg_software_fallback",
                               return_value=False):
            problem = gpu_safety.graphics_safety_problem(
                {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"},
                xrandr_runner=timeout,
                journal_runner=self.clean_journal,
            )
        self.assertIn("could not verify any X11 hardware provider", problem)

    def test_x11_unparseable_xrandr_is_unknown_and_blocked(self):
        def malformed(*_args, **_kwargs):
            return result("provider output changed\n")

        with mock.patch.object(gpu_safety, "_xorg_software_fallback",
                               return_value=False):
            problem = gpu_safety.graphics_safety_problem(
                {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"},
                xrandr_runner=malformed,
                journal_runner=self.clean_journal,
            )
        self.assertIn("could not verify any X11 hardware provider", problem)

    def test_fbdev_fallback_uses_nvidia_split_state_only_as_a_hint(self):
        def failed(*_args, **_kwargs):
            return result(returncode=1)

        with mock.patch.object(gpu_safety, "_xorg_software_fallback",
                               return_value=True), \
                mock.patch.object(gpu_safety, "_nvidia_device_with_mesa_glx",
                                  return_value=True):
            problem = gpu_safety.graphics_safety_problem(
                {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"},
                xrandr_runner=failed,
                journal_runner=self.clean_journal,
            )
        self.assertIn("FBDEV/software rendering", problem)
        self.assertIn("mesa-diverted", problem)

    def test_xwayland_provider_count_is_not_interpreted_as_xorg_health(self):
        def must_not_run(*_args, **_kwargs):
            raise AssertionError("xrandr provider probe must be skipped")

        self.assertIsNone(gpu_safety.graphics_safety_problem(
            {"DISPLAY": ":1", "WAYLAND_DISPLAY": "wayland-0",
             "XDG_SESSION_TYPE": "wayland"},
            xrandr_runner=must_not_run,
            journal_runner=self.clean_journal,
        ))

    def test_nested_gamescope_zero_provider_is_allowed(self):
        def xrandr(*_args, **_kwargs):
            return result("Providers: number : 0\n")

        environments = (
            {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11",
             "GAMESCOPE_WAYLAND_DISPLAY": "gamescope-0"},
            {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11",
             "XDG_CURRENT_DESKTOP": "gamescope"},
            {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11",
             "DESKTOP_SESSION": "gamescope-session"},
        )
        for env in environments:
            with self.subTest(env=env), mock.patch.object(
                    gpu_safety, "_nvidia_device_with_mesa_glx",
                    side_effect=AssertionError(
                        "nested Gamescope must not inspect direct-Xorg GLX")):
                self.assertIsNone(gpu_safety.graphics_safety_problem(
                    env,
                    xrandr_runner=xrandr,
                    journal_runner=self.clean_journal,
                ))

    def test_generic_steam_flags_do_not_bypass_zero_provider_block(self):
        def xrandr(*_args, **_kwargs):
            return result("Providers: number : 0\n")

        env = {
            "DISPLAY": ":0",
            "XDG_SESSION_TYPE": "x11",
            "SteamDeck": "1",
            "SteamGamepadUI": "1",
        }
        with mock.patch.object(gpu_safety, "_nvidia_device_with_mesa_glx",
                               return_value=False):
            problem = gpu_safety.graphics_safety_problem(
                env,
                xrandr_runner=xrandr,
                journal_runner=self.clean_journal,
                atom_probe=lambda _env: False,
            )
        self.assertIn("zero RandR GPU providers", problem)

    def test_sandboxed_gamescope_is_recognised_without_its_variables(self):
        # A Flatpak sandbox does not forward GAMESCOPE_WAYLAND_DISPLAY, so in
        # Steam Deck Game Mode the packaged launcher saw a plain X11 session
        # with zero RandR providers and refused to start (#127).
        def xrandr(*_args, **_kwargs):
            return result("Providers: number : 0\n")

        with mock.patch.object(
                gpu_safety, "_nvidia_device_with_mesa_glx",
                side_effect=AssertionError(
                    "nested Gamescope must not inspect direct-Xorg GLX")):
            self.assertIsNone(gpu_safety.graphics_safety_problem(
                {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"},
                xrandr_runner=xrandr,
                journal_runner=self.clean_journal,
                atom_probe=lambda _env: True,
            ))

    def test_root_atoms_are_not_probed_when_the_environment_already_says_so(self):
        def xrandr(*_args, **_kwargs):
            return result("Providers: number : 0\n")

        def must_not_run(_env):
            raise AssertionError("the X server must not be opened needlessly")

        self.assertIsNone(gpu_safety.graphics_safety_problem(
            {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11",
             "GAMESCOPE_WAYLAND_DISPLAY": "gamescope-0"},
            xrandr_runner=xrandr,
            journal_runner=self.clean_journal,
            atom_probe=must_not_run,
        ))

    def test_root_atom_probe_needs_a_display(self):
        self.assertFalse(gpu_safety._gamescope_root_atoms({}))
        self.assertFalse(gpu_safety._gamescope_root_atoms({"DISPLAY": "  "}))

    def _root_atoms_with(self, names):
        """_gamescope_root_atoms against a root window holding ``names``."""

        names = [name.encode() for name in names]
        buffers = [ctypes.create_string_buffer(name) for name in names]
        atoms = (ctypes.c_ulong * max(len(names), 1))(*range(len(names)))

        def list_properties(_display, _root, count):
            count._obj.value = len(names)
            return ctypes.cast(atoms, ctypes.POINTER(ctypes.c_ulong))

        xlib = SimpleNamespace(
            XOpenDisplay=lambda _name: 1,
            XDefaultRootWindow=lambda _display: 1,
            XListProperties=list_properties,
            XGetAtomName=lambda _display, atom: ctypes.addressof(
                buffers[atom]),
            XFree=lambda _pointer: None,
            XCloseDisplay=lambda _display: None,
        )
        with mock.patch.object(ctypes.cdll, "LoadLibrary", return_value=xlib):
            return gpu_safety._gamescope_root_atoms({"DISPLAY": ":0"})

    def test_root_atoms_need_the_compositors_own_properties(self):
        # The Steam client writes its GAMESCOPECTRL_* control properties on
        # an ordinary desktop's root window too, and they outlive Steam: they
        # are not Gamescope, and taking them for it hid the launcher (#293).
        self.assertFalse(self._root_atoms_with(
            ["_NET_SUPPORTED", "GAMESCOPECTRL_BASELAYER_APPID",
             "GAMESCOPECTRL_BASELAYER_WINDOW"]))
        self.assertTrue(self._root_atoms_with(
            ["_NET_SUPPORTED", "GAMESCOPE_FOCUSED_WINDOW"]))

    def test_gamescope_only_exempts_a_parsed_zero_provider_result(self):
        def failed(*_args, **_kwargs):
            return result(returncode=1)

        with mock.patch.object(gpu_safety, "_xorg_software_fallback",
                               return_value=False):
            problem = gpu_safety.graphics_safety_problem(
                {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11",
                 "GAMESCOPE_WAYLAND_DISPLAY": "gamescope-0"},
                xrandr_runner=failed,
                journal_runner=self.clean_journal,
            )
        self.assertIn("could not verify any X11 hardware provider", problem)

    def test_gamescope_does_not_hide_current_kernel_fault(self):
        def journal(*_args, **_kwargs):
            return result("amdgpu 0000:03:00.0: GPU reset begin!\n")

        problem = gpu_safety.graphics_safety_problem(
            {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11",
             "GAMESCOPE_WAYLAND_DISPLAY": "gamescope-0"},
            journal_runner=journal,
        )
        self.assertIn("during this boot", problem)

    def test_gamescope_does_not_hide_interrupted_launch_marker(self):
        self.marker.write_text(json.dumps({
            "version": gpu_safety._STATE_VERSION,
            "engine_rev": "wow64-archs-r12",
            "phase": "running",
            "token": "1" * 32,
            "boot_id": "boot-before-power-loss",
            "launcher_pid": 424242,
            "created": 1,
        }))

        problem = gpu_safety.graphics_safety_problem(
            {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11",
             "GAMESCOPE_WAYLAND_DISPLAY": "gamescope-0"},
            journal_runner=self.clean_journal,
        )
        self.assertIn("did not return cleanly", problem)

    def test_current_kernel_gpu_oops_is_blocked(self):
        def journal(*_args, **_kwargs):
            return result(
                "BUG: kernel NULL pointer dereference\n"
                "RIP: _nv023868rm+0x3c/0xa3 [nvidia]\n")

        problem = gpu_safety.graphics_safety_problem(
            {"XDG_SESSION_TYPE": "wayland"},
            journal_runner=journal,
        )
        self.assertIn("fatal kernel fault", problem)

    def test_previous_boot_gpu_oops_is_blocked_after_hard_reboot(self):
        calls = []

        def journal(args, **_kwargs):
            calls.append(args)
            boot = args[args.index("-b") + 1]
            if boot == "0":
                return result()
            return result(
                "BUG: kernel NULL pointer dereference\n"
                "RIP: _nv023868rm+0x3c/0xa3 [nvidia]\n")

        problem = gpu_safety.graphics_safety_problem(
            {"XDG_SESSION_TYPE": "wayland"}, journal_runner=journal)
        self.assertIn("before the last reboot", problem)
        self.assertEqual([call[call.index("-b") + 1] for call in calls],
                         ["0", "-1"])
        for call in calls:
            self.assertNotIn("--since", call)
            self.assertIn("-n", call)

    def test_gpu_fault_never_ages_out_during_current_boot(self):
        calls = []

        def journal(args, **_kwargs):
            calls.append(args)
            return result("amdgpu 0000:03:00.0: GPU reset begin!\n")

        problem = gpu_safety.graphics_safety_problem(
            {"XDG_SESSION_TYPE": "wayland"}, journal_runner=journal)
        self.assertIn("during this boot", problem)
        self.assertNotIn("--since", calls[0])
        self.assertEqual(calls[0][calls[0].index("-n") + 1], "5000")

    # What i915 logs around a hang it recovers from, and around one it does
    # not (#301).
    _INTEL_HANG = (
        "i915 0000:00:02.0: [drm] GPU HANG: ecode 9:1:85dffffb, in "
        "Minecraft.Windo [3171]\n"
        "i915 0000:00:02.0: [drm] Resetting rcs0 for stopped heartbeat on "
        "rcs0\n"
        "i915 0000:00:02.0: [drm] Minecraft.Windo[3171] context reset due to "
        "GPU hang\n")

    def test_a_recovered_intel_hang_warns_instead_of_blocking(self):
        def journal(args, **_kwargs):
            if args[args.index("-b") + 1] == "0":
                return result(self._INTEL_HANG)
            return result()

        notes = []
        self.assertIsNone(gpu_safety.graphics_safety_problem(
            {"XDG_SESSION_TYPE": "wayland"}, journal_runner=journal,
            notes=notes))
        self.assertEqual(notes, [gpu_safety.RECOVERED_HANG_NOTE])
        self.assertFalse(gpu_safety._gpu_fault_in_text(self._INTEL_HANG))

    def test_an_intel_gpu_that_did_not_come_back_still_blocks(self):
        for failure in (
                "i915 0000:00:02.0: [drm] *ERROR* Failed to reset chip\n",
                "i915 0000:00:02.0: [drm] GPU wedged, needs recovery\n",
                "xe 0000:00:02.0: [drm] *ERROR* GT0: Engine reset failed\n"):
            with self.subTest(failure=failure):
                def journal(*_args, log=self._INTEL_HANG + failure,
                            **_kwargs):
                    return result(log)

                problem = gpu_safety.graphics_safety_problem(
                    {"XDG_SESSION_TYPE": "wayland"}, journal_runner=journal)
                self.assertIn("fatal kernel fault", problem)

    def test_a_recovered_hang_is_said_once_at_launch(self):
        def journal(*_args, **_kwargs):
            return result(self._INTEL_HANG)

        with mock.patch.object(gpu_safety, "warn") as warned, \
                mock.patch.object(gpu_safety.shutil, "which",
                                  return_value="/usr/bin/journalctl"), \
                mock.patch.object(gpu_safety.subprocess, "run", journal):
            gpu_safety.require_safe_graphics_session(
                {"XDG_SESSION_TYPE": "wayland"})
        warned.assert_called_once_with(gpu_safety.RECOVERED_HANG_NOTE)

    _AMD_RING_RESET = (
        "amdgpu 0000:03:00.0: [drm:amdgpu_job_timedout [amdgpu]] *ERROR* ring "
        "gfx_0.0.0 timeout, signaled seq=4021, emitted seq=4023\n"
        "amdgpu 0000:03:00.0: [drm:amdgpu_job_timedout [amdgpu]] *ERROR* "
        "Process information: process Minecraft.Windo pid 7120\n"
        "amdgpu 0000:03:00.0: amdgpu: Starting gfx_0.0.0 ring reset\n"
        "amdgpu 0000:03:00.0: amdgpu: Ring gfx_0.0.0 reset succeeded\n")
    _AMD_FULL_RESET = (
        "amdgpu 0000:03:00.0: amdgpu: ring sdma0 timeout, signaled seq=1\n"
        "amdgpu 0000:03:00.0: amdgpu: GPU reset begin!\n"
        "amdgpu 0000:03:00.0: amdgpu: GPU reset(2) succeeded!\n")

    def test_an_amd_gpu_reset_that_succeeded_warns_instead_of_blocking(self):
        for log in (self._AMD_RING_RESET, self._AMD_FULL_RESET):
            with self.subTest(log=log):
                def journal(args, log=log, **_kwargs):
                    if args[args.index("-b") + 1] == "0":
                        return result(log)
                    return result()

                notes = []
                self.assertIsNone(gpu_safety.graphics_safety_problem(
                    {"XDG_SESSION_TYPE": "wayland"}, journal_runner=journal,
                    notes=notes))
                self.assertEqual(notes, [gpu_safety.RECOVERED_AMD_HANG_NOTE])

    def test_an_amd_gpu_that_did_not_come_back_still_blocks(self):
        for tail in (
                "",
                "amdgpu 0000:03:00.0: amdgpu: GPU reset begin!\n",
                "amdgpu 0000:03:00.0: amdgpu: ASIC reset failed with error, -110\n",
                "amdgpu 0000:03:00.0: amdgpu: GPU reset end with ret = -110\n"):
            log = ("amdgpu 0000:03:00.0: amdgpu: ring gfx_0.0.0 timeout, "
                   "signaled seq=1, emitted seq=3\n" + tail)
            with self.subTest(tail=tail):
                def journal(*_args, log=log, **_kwargs):
                    return result(log)

                problem = gpu_safety.graphics_safety_problem(
                    {"XDG_SESSION_TYPE": "wayland"}, journal_runner=journal)
                self.assertIn("fatal kernel fault", problem)
                # The refusal quotes the kernel, so a report says which.
                self.assertIn("kernel: \"amdgpu", problem)

    _AMD_SOFT_RECOVERY = (
        "amdgpu 0000:03:00.0: [drm:amdgpu_job_timedout [amdgpu]] *ERROR* "
        "ring gfx_0.0.0 timeout, but soft recovered\n")

    def test_an_amd_ring_the_driver_soft_recovered_warns_instead_of_blocking(
            self):
        for log in (self._AMD_SOFT_RECOVERY,
                    # The dev_err() form of newer kernels.
                    "amdgpu 0000:03:00.0: amdgpu: Ring comp_1.0.0 timeout, "
                    "but soft recovered\n"):
            with self.subTest(log=log):
                def journal(args, log=log, **_kwargs):
                    if args[args.index("-b") + 1] == "0":
                        return result(log)
                    return result()

                notes = []
                self.assertIsNone(gpu_safety.graphics_safety_problem(
                    {"XDG_SESSION_TYPE": "wayland"}, journal_runner=journal,
                    notes=notes))
                self.assertEqual(notes, [gpu_safety.RECOVERED_AMD_HANG_NOTE])

    def test_a_soft_recovery_does_not_clear_an_earlier_hang(self):
        log = ("amdgpu 0000:03:00.0: amdgpu: ring sdma0 timeout, signaled "
               "seq=1, emitted seq=3\n" + self._AMD_SOFT_RECOVERY)
        self.assertTrue(gpu_safety._gpu_fault_in_text(log))
        self.assertTrue(gpu_safety._gpu_fault_in_text(
            self._AMD_SOFT_RECOVERY
            + "amdgpu 0000:03:00.0: amdgpu: ring gfx_0.0.0 timeout\n"))

    def test_a_second_hang_after_a_recovered_one_is_a_fault(self):
        log = (self._AMD_FULL_RESET
               + "amdgpu 0000:03:00.0: amdgpu: ring gfx_0.0.0 timeout\n")
        self.assertTrue(gpu_safety._gpu_fault_in_text(log))

    # The line 3.0.2 refused PLAY with on an RX 580 (#508), word for word:
    # a Polaris ring is named "gfx", and kernel 7.3 logs it through
    # dev_err() with no "amdgpu:" after the PCI address.
    _508_LINE = "amdgpu 0000:01:00.0: ring gfx timeout, but soft recovered"
    # What kernel 7.3 logs with it (amdgpu_job_timedout dumps the IP state
    # first), and the page fault (gmc_v8_0) that can hold the ring up.
    _508_DUMP = (
        "amdgpu 0000:01:00.0: Dumping IP State\n"
        "amdgpu 0000:01:00.0: Dumping IP State Completed\n"
        "amdgpu 0000:01:00.0: [drm] AMDGPU device coredump file has been "
        "created\n")
    _POLARIS_PAGE_FAULT = (
        "amdgpu 0000:01:00.0: GPU fault detected: 147 0x0a68c802\n"
        "amdgpu 0000:01:00.0:  Process Minecraft.Windo pid 4242 thread "
        "Minecraft.Windo pid 4250\n"
        "amdgpu 0000:01:00.0:   VM_CONTEXT1_PROTECTION_FAULT_ADDR   "
        "0x00000000\n"
        "amdgpu 0000:01:00.0:   VM_CONTEXT1_PROTECTION_FAULT_STATUS "
        "0x0A68C802\n"
        "amdgpu 0000:01:00.0: VM fault (0x02, vmid 3, pasid 32772) at page "
        "0, read from 'TC2' (0x54433200) (104)\n")

    def test_the_508_soft_recovery_lets_play_go_ahead(self):
        # During this boot, and in the boot before it, as in the report:
        # refused once as a previous-boot fault, once as a current one.
        for boot in ("0", "-1"):
            for log in (self._508_LINE + "\n",
                        self._508_DUMP + self._508_LINE + "\n"):
                with self.subTest(boot=boot, log=log):
                    calls, patches = self._real_journal({boot: log})
                    with patches[0], patches[1], patches[2], \
                            mock.patch.object(gpu_safety, "warn") as said, \
                            mock.patch.dict(os.environ, {
                                "XDG_SESSION_TYPE": "wayland"}, clear=True):
                        gpu_safety.require_safe_graphics_session()
                    notes = [c.args[0] for c in said.call_args_list]
                    self.assertEqual(
                        notes, [gpu_safety.RECOVERED_AMD_HANG_NOTE]
                        if boot == "0" else [])
                    (Path(self.tempdir.name) / "run"
                     / "previous-boot-clean").unlink(missing_ok=True)

    def test_a_page_fault_the_ring_soft_recovered_from_is_no_fault(self):
        # On a Polaris card the same soft recovery can follow a page fault,
        # which named the fault instead and refused PLAY all the same.
        log = self._POLARIS_PAGE_FAULT + self._508_DUMP + self._508_LINE
        self.assertIsNone(gpu_safety._gpu_fault_line(log))
        notes = []
        self.assertIsNone(gpu_safety.graphics_safety_problem(
            {"XDG_SESSION_TYPE": "wayland"},
            journal_runner=lambda args, **_kw: result(
                log if args[args.index("-b") + 1] == "0" else ""),
            notes=notes))
        self.assertEqual(notes, [gpu_safety.RECOVERED_AMD_HANG_NOTE])

    def test_a_page_fault_does_not_hide_a_hang_still_waiting(self):
        hang = ("amdgpu 0000:01:00.0: ring sdma0 timeout, signaled seq=1, "
                "emitted seq=3\n")
        line = gpu_safety._gpu_fault_line(
            hang + self._POLARIS_PAGE_FAULT + self._508_LINE)
        self.assertEqual(line, hang.strip())
        # Nor is a page fault the ring never came back from settled.
        self.assertIsNotNone(gpu_safety._gpu_fault_line(
            self._POLARIS_PAGE_FAULT + self._508_LINE + "\n"
            + "amdgpu 0000:01:00.0: GPU fault detected: 147 0x0a68c802\n"
            + "amdgpu 0000:01:00.0: ring gfx timeout, signaled seq=9, "
              "emitted seq=12\n"))

    # The line 3.0.2 refused PLAY with on an RX 580 (#533), as the kernel
    # logs it: kernel 6.18 puts "amdgpu:" after the PCI address, and no ring
    # timeout followed it.
    _533_PAGE_FAULT = (
        "amdgpu 0000:01:00.0: amdgpu: GPU fault detected: 146 0x0a80440c\n"
        "amdgpu 0000:01:00.0: amdgpu:   VM_CONTEXT1_PROTECTION_FAULT_ADDR   "
        "0x00000000\n"
        "amdgpu 0000:01:00.0: amdgpu:   VM_CONTEXT1_PROTECTION_FAULT_STATUS "
        "0x0A80440C\n")

    def test_a_page_fault_no_timeout_follows_is_no_fault(self):
        # The read got a dummy page and the GPU went on: nothing to settle.
        for log in (self._533_PAGE_FAULT, self._POLARIS_PAGE_FAULT,
                    self._533_PAGE_FAULT * 3):
            with self.subTest(log=log):
                self.assertIsNone(gpu_safety._gpu_fault_line(log))
                notes = []
                self.assertIsNone(gpu_safety.graphics_safety_problem(
                    {"XDG_SESSION_TYPE": "wayland"},
                    journal_runner=lambda args, **_kw: result(
                        log if args[args.index("-b") + 1] == "0" else ""),
                    notes=notes))
                self.assertEqual(notes, [])
        # One after a ring the driver got back leaves that recovery to say.
        log = (self._POLARIS_PAGE_FAULT + self._508_LINE + "\n"
               + self._533_PAGE_FAULT)
        self.assertIsNone(gpu_safety._gpu_fault_line(log))
        self.assertEqual(gpu_safety._recovered_hang_notes(log),
                         [gpu_safety.RECOVERED_AMD_HANG_NOTE])

    def test_the_533_page_fault_lets_play_go_ahead(self):
        # During this boot, as in the report, and in the boot before it.
        for boot in ("0", "-1"):
            with self.subTest(boot=boot):
                calls, patches = self._real_journal(
                    {boot: self._533_PAGE_FAULT})
                with patches[0], patches[1], patches[2], \
                        mock.patch.object(gpu_safety, "warn") as said, \
                        mock.patch.dict(os.environ, {
                            "XDG_SESSION_TYPE": "wayland"}, clear=True):
                    gpu_safety.require_safe_graphics_session()
                self.assertEqual(said.call_args_list, [])
                (Path(self.tempdir.name) / "run"
                 / "previous-boot-clean").unlink(missing_ok=True)

    def test_a_page_fault_before_a_ring_that_never_came_back_is_a_fault(self):
        timeout = ("amdgpu 0000:01:00.0: amdgpu: ring gfx timeout, signaled "
                   "seq=9, emitted seq=12")
        self.assertEqual(
            gpu_safety._gpu_fault_line(self._533_PAGE_FAULT + timeout),
            timeout)
        failed = "amdgpu 0000:01:00.0: amdgpu: GPU reset begin!"
        self.assertEqual(
            gpu_safety._gpu_fault_line(
                self._533_PAGE_FAULT + timeout + "\n" + failed + "\n"
                + self._533_PAGE_FAULT),
            failed.lower())

    # What a Ryzen AI laptop logs as it suspends (vpe_hw_fini), as in #564:
    # the line PLAY was refused with, and the register wait before it.
    _564_LINE = "amdgpu 0000:c1:00.0: VPE queue reset failed"
    _564_SUSPEND = (
        "PM: suspend entry (s2idle)\n"
        "amdgpu 0000:c1:00.0: Register(0) [regVPEC_QUEUE_RESET_REQ] failed "
        "to reach value 0x00000000 != 0x00000001n\n"
        + _564_LINE + "\n"
        "amdgpu 0000:c1:00.0: SMU is resuming...\n"
        "amdgpu 0000:c1:00.0: SMU is resumed successfully!\n"
        "PM: suspend exit\n")

    def _assert_no_fault_and_no_note(self, log):
        self.assertIsNone(gpu_safety._gpu_fault_line(log))
        for boot in ("0", "-1"):
            notes = []
            self.assertIsNone(gpu_safety.graphics_safety_problem(
                {"XDG_SESSION_TYPE": "wayland"},
                journal_runner=lambda args, boot=boot, **_kw: result(
                    log if args[args.index("-b") + 1] == boot else ""),
                notes=notes))
            self.assertEqual(notes, [])

    def test_the_564_vpe_queue_that_did_not_stop_lets_play_go_ahead(self):
        for log in (self._564_LINE + "\n", self._564_SUSPEND,
                    self._564_SUSPEND * 3,
                    # Kernels before 7 put "amdgpu:" after the address, and
                    # a chip with two VPE instances logs the line twice.
                    ("amdgpu 0000:c3:00.0: amdgpu: VPE queue reset failed\n"
                     * 2)):
            with self.subTest(log=log):
                self._assert_no_fault_and_no_note(log)

    def test_other_failed_resets_that_draw_nothing_are_no_fault(self):
        for line in (
                "amdgpu 0000:00:01.0: amdgpu: Failed to reset ACP",
                "amdgpu: [powerplay] Failed to reset to default!",
                "amdgpu 0000:03:00.0: amdgpu: Failed to reset error counter "
                "and error status",
                "amdgpu 0000:03:00.0: amdgpu: Failed to reset grace period"):
            with self.subTest(line=line):
                self._assert_no_fault_and_no_note(line + "\n")

    # The full reset of a hung graphics ring stops the VPE queue on its way.
    _HANG_THEN_VPE = (
        "amdgpu 0000:c1:00.0: ring gfx_0.0.0 timeout, signaled seq=1, "
        "emitted seq=3\n"
        "amdgpu 0000:c1:00.0: Starting gfx_0.0.0 ring reset\n"
        "amdgpu 0000:c1:00.0: Ring gfx_0.0.0 reset failed\n"
        "amdgpu 0000:c1:00.0: GPU reset begin!\n"
        + _564_LINE + "\n"
        "amdgpu 0000:c1:00.0: MODE2 reset\n")

    def test_the_vpe_line_neither_settles_nor_renames_a_hang(self):
        self.assertEqual(
            gpu_safety._gpu_fault_line(self._HANG_THEN_VPE),
            "amdgpu 0000:c1:00.0: gpu reset begin!")
        self.assertIsNotNone(gpu_safety._gpu_fault_line(
            self._HANG_THEN_VPE
            + "amdgpu 0000:c1:00.0: GPU reset end with ret = -110\n"
            + self._564_LINE + "\n"))
        # Nor does a suspend after the reset that worked undo it.
        log = (self._HANG_THEN_VPE
               + "amdgpu 0000:c1:00.0: GPU reset(1) succeeded!\n"
               + self._564_SUSPEND)
        self.assertIsNone(gpu_safety._gpu_fault_line(log))
        self.assertEqual(gpu_safety._recovered_hang_notes(log),
                         [gpu_safety.RECOVERED_AMD_HANG_NOTE])

    def test_a_hung_media_or_copy_ring_is_judged_by_its_reset(self):
        # amdgpu_job_timedout() handles every ring the same way: its own
        # reset, then the whole GPU's. What it could not get back blocks,
        # whichever ring it was.
        for ring in ("vpe", "vcn_unified_0", "jpeg_dec_0", "sdma0"):
            hang = (f"amdgpu 0000:c1:00.0: ring {ring} timeout, signaled "
                    "seq=1, emitted seq=3\n"
                    f"amdgpu 0000:c1:00.0: Starting {ring} ring reset\n")
            failed = f"amdgpu 0000:c1:00.0: Ring {ring} reset failed\n"
            begun = failed + "amdgpu 0000:c1:00.0: GPU reset begin!\n"
            with self.subTest(ring=ring):
                for tail in ("", failed, begun,
                             begun + self._564_LINE + "\n",
                             begun + "amdgpu 0000:c1:00.0: GPU reset end "
                                     "with ret = -110\n"):
                    self.assertIsNotNone(
                        gpu_safety._gpu_fault_line(hang + tail), tail)
                for tail in (
                        f"amdgpu 0000:c1:00.0: Ring {ring} reset succeeded\n",
                        begun + "amdgpu 0000:c1:00.0: GPU reset(1) "
                                "succeeded!\n"):
                    self.assertIsNone(
                        gpu_safety._gpu_fault_line(hang + tail), tail)
                    self.assertEqual(
                        gpu_safety._recovered_hang_notes(hang + tail),
                        [gpu_safety.RECOVERED_AMD_HANG_NOTE])
        # A copy engine that would not reset has no line of its own to add.
        self.assertIsNotNone(gpu_safety._gpu_fault_line(
            "amdgpu 0000:c1:00.0: Failed to reset SDMA logical instance 0\n"))

    def test_unrelated_kernel_oops_is_not_misattributed_to_gpu(self):
        text = "amdgpu: initialized normally\n" + ("quiet line\n" * 100)
        text += ("BUG: kernel NULL pointer dereference\n"
                 "RIP: e1000e_network_path\n")
        self.assertFalse(gpu_safety._gpu_fault_in_text(text))

    def test_a_program_that_crashed_is_not_a_gpu_fault(self):
        # The kernel reports a userspace crash with the same words as one of
        # its own; Wine and games produce them beside routine driver lines.
        text = (
            "kernel: [drm] Initialized amdgpu 3.61.0 for 0000:03:00.0\n"
            "kernel: traps: wineserver[4242] general protection fault "
            "ip:5f4a1c sp:7ffd2c0 error:0 in wineserver[400000+64000]\n"
            "kernel: traps: Minecraft.Windo[5150] general protection fault "
            "ip:7f1e sp:7f2 error:0 in libc.so.6[7f1e+165000]\n"
            "kernel: amdgpu 0000:03:00.0: amdgpu: SMU is resumed\n")
        self.assertFalse(gpu_safety._gpu_fault_in_text(text))

    def test_a_kernel_general_protection_fault_in_the_gpu_driver_is(self):
        text = (
            "kernel: Oops: general protection fault, probably for "
            "non-canonical address 0xdead000000000122: 0000 [#1] PREEMPT SMP\n"
            "kernel: CPU: 5 PID: 911 Comm: kworker/5:2\n"
            "kernel: RIP: 0010:amdgpu_vm_bo_update+0x1a2/0x8d0 [amdgpu]\n")
        self.assertTrue(gpu_safety._gpu_fault_in_text(text))

    def test_acknowledgement_hides_only_previous_not_current_fault(self):
        self.ack.write_text(json.dumps({
            "version": gpu_safety._STATE_VERSION,
            "boot_id": "boot-now", "acknowledged": 1,
            "previous_boot_fault": True,
        }))

        def current_fault(args, **_kwargs):
            return result("amdgpu: GPU reset begin!\n")

        problem = gpu_safety.graphics_safety_problem(
            {"XDG_SESSION_TYPE": "wayland"}, journal_runner=current_fault)
        self.assertIn("during this boot", problem)

    def test_acknowledged_previous_boot_fault_is_not_rechecked(self):
        self.ack.write_text(json.dumps({
            "version": gpu_safety._STATE_VERSION,
            "boot_id": "boot-now", "acknowledged": 1,
            "previous_boot_fault": True,
        }))
        calls = []

        def journal(args, **_kwargs):
            calls.append(args)
            return result()

        self.assertIsNone(gpu_safety.graphics_safety_problem(
            {"XDG_SESSION_TYPE": "wayland"}, journal_runner=journal))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][calls[0].index("-b") + 1], "0")

    def _real_journal(self, texts):
        """Patches for a launch that runs the real journalctl, faked."""
        calls = []

        def run(args, **_kwargs):
            boot = args[args.index("-b") + 1]
            calls.append(boot)
            return result(stdout=texts.get(boot, ""))

        stamp = Path(self.tempdir.name) / "run" / "previous-boot-clean"
        return calls, (
            mock.patch.object(gpu_safety.shutil, "which",
                              return_value="/usr/bin/journalctl"),
            mock.patch.object(gpu_safety.subprocess, "run", run),
            mock.patch.object(gpu_safety, "_previous_boot_clean_stamp",
                              return_value=stamp))

    def test_a_clean_previous_boot_is_read_once_per_boot(self):
        calls, patches = self._real_journal({})
        with patches[0], patches[1], patches[2]:
            for _launch in range(3):
                self.assertIsNone(gpu_safety._kernel_driver_fault_scope())
        self.assertEqual(calls, ["0", "-1", "0", "0"])

    def test_a_previous_boot_fault_is_read_at_every_launch(self):
        calls, patches = self._real_journal(
            {"-1": "NVRM: Xid (PCI:0000:01:00): 79, GPU has fallen off the "
                   "bus."})
        with patches[0], patches[1], patches[2]:
            first = gpu_safety._kernel_driver_fault_scope()
            second = gpu_safety._kernel_driver_fault_scope()
        if first == "previous":
            self.assertEqual(second, "previous")
            self.assertEqual(calls, ["0", "-1", "0", "-1"])
        else:
            self.fail("the sample line is not one the fault filter knows")

    def test_a_clean_reading_does_not_outlive_its_boot(self):
        calls, patches = self._real_journal({})
        with patches[0], patches[1], patches[2]:
            gpu_safety._kernel_driver_fault_scope()
            with mock.patch.object(gpu_safety, "_boot_id",
                                   return_value="boot-next"):
                gpu_safety._kernel_driver_fault_scope()
        self.assertEqual(calls, ["0", "-1", "0", "-1"])

    def test_marker_only_ack_does_not_hide_previous_boot_driver_fault(self):
        self.ack.write_text(json.dumps({
            "version": gpu_safety._STATE_VERSION,
            "boot_id": "boot-now",
            "acknowledged": 1,
            "marker": True,
            "previous_boot_fault": False,
        }))

        def journal(args, **_kwargs):
            boot = args[args.index("-b") + 1]
            if boot == "0":
                return result()
            return result("amdgpu: GPU reset begin!\n")

        problem = gpu_safety.graphics_safety_problem(
            {"XDG_SESSION_TYPE": "wayland"}, journal_runner=journal)
        self.assertIn("before the last reboot", problem)

    def test_hard_reboot_marker_blocks_next_launch(self):
        self.marker.write_text(json.dumps({
            "version": gpu_safety._STATE_VERSION,
            "engine_rev": "wow64-archs-r12",
            "token": "old-token",
            "boot_id": "boot-before-power-loss",
            "launcher_pid": 424242,
            "created": 1,
        }))
        problem = gpu_safety.graphics_safety_problem(
            {"XDG_SESSION_TYPE": "wayland"},
            journal_runner=self.clean_journal,
        )
        self.assertIn("did not return cleanly", problem)
        self.assertIn("--acknowledge-gpu-crash", problem)

    def test_same_boot_marker_does_not_advertise_an_impossible_action(self):
        """A current-boot marker is refused, so the block must say 'reboot'."""
        self.marker.write_text(json.dumps({
            "version": gpu_safety._STATE_VERSION,
            "engine_rev": "wow64-archs-native12",
            "phase": "running",
            "token": "1" * 32,
            "boot_id": "boot-now",
            "launcher_pid": 424242,
            "created": 1,
        }))

        problem = gpu_safety.graphics_safety_problem(
            {"XDG_SESSION_TYPE": "wayland"},
            journal_runner=self.clean_journal,
        )
        status = gpu_safety.gpu_safety_acknowledgement_status(
            journal_runner=self.clean_journal)

        self.assertFalse(status.can_acknowledge)
        self.assertIn("during this boot", problem)
        self.assertIn("the next PLAY clears this record by itself", problem)
        self.assertNotIn("--acknowledge-gpu-crash", problem)

    def test_torn_hard_reboot_marker_is_still_blocking(self):
        self.marker.write_text("{torn")
        problem = gpu_safety.graphics_safety_problem(
            {"XDG_SESSION_TYPE": "wayland"},
            journal_runner=self.clean_journal,
        )
        self.assertIn("marker exists but is unreadable", problem)

    def test_marker_is_private_exclusive_and_token_owned(self):
        token = gpu_safety.arm_gpu_launch()
        self.assertTrue(self.marker.is_file())
        self.assertEqual(json.loads(self.marker.read_text())["phase"],
                         "running")
        self.assertEqual(stat.S_IMODE(self.marker.stat().st_mode), 0o600)
        with self.assertRaisesRegex(gpu_safety.BolError,
                                    "previous Minecraft GPU launch"):
            gpu_safety.arm_gpu_launch()
        self.assertFalse(gpu_safety.disarm_gpu_launch("wrong-token"))
        self.assertTrue(self.marker.exists())
        self.assertTrue(gpu_safety.disarm_gpu_launch(token))
        self.assertFalse(self.marker.exists())

    def test_returned_wrapper_marker_is_retired_when_prefix_is_idle(self):
        self.marker.write_text(json.dumps({
            "version": gpu_safety._STATE_VERSION,
            "engine_rev": "wow64-archs-r12",
            "phase": "wrapper_returned",
            "token": "1" * 32,
            "boot_id": "boot-now",
            "launcher_pid": 424242,
            "created": 1,
            "wrapper_returned": 2,
        }))
        with mock.patch.object(gpu_safety, "warn") as warning:
            self.assertTrue(gpu_safety.retire_idle_current_boot_marker())
        self.assertFalse(self.marker.exists())
        warning.assert_called_once()

    def test_idle_recovery_keeps_live_and_old_boot_markers(self):
        state = {
            "version": gpu_safety._STATE_VERSION,
            "engine_rev": "wow64-archs-r12",
            "phase": "running",
            "token": "1" * 32,
            "boot_id": "boot-now",
            "launcher_pid": _live_pid(self),
            "created": 1,
        }
        self.marker.write_text(json.dumps(state))
        self.assertFalse(gpu_safety.retire_idle_current_boot_marker())
        self.assertTrue(self.marker.exists())
        state["phase"] = "wrapper_returned"
        state["wrapper_returned"] = 2
        state["boot_id"] = "boot-before-power-loss"
        self.marker.write_text(json.dumps(state))
        self.assertFalse(gpu_safety.retire_idle_current_boot_marker())
        self.assertTrue(self.marker.exists())

    def test_a_session_whose_launcher_is_gone_is_cleared(self):
        # Killed with its terminal, Flatpak or container while the game ran:
        # this blocked every launch until a reboot (#299).
        self.marker.write_text(json.dumps({
            "version": gpu_safety._STATE_VERSION,
            "engine_rev": "wow64-archs-native18",
            "phase": "running",
            "token": "1" * 32,
            "boot_id": "boot-now",
            "launcher_pid": 424242,
            "created": 1,
        }))
        with mock.patch.object(gpu_safety, "warn") as warning:
            self.assertTrue(gpu_safety.retire_idle_current_boot_marker())
        self.assertFalse(self.marker.exists())
        self.assertIn("launcher stopped during this boot",
                      warning.call_args.args[0])

    def test_an_older_launchers_marker_with_a_recycled_pid_is_cleared(self):
        # The Flatpak's launcher is PID 2 in every sandbox: an older one's
        # marker naming PID 2 cannot be the one now asking.
        self.marker.write_text(json.dumps({
            "version": gpu_safety._STATE_VERSION,
            "engine_rev": "wow64-archs-native18",
            "phase": "running",
            "token": "1" * 32,
            "boot_id": "boot-now",
            "launcher_pid": os.getpid(),
            "created": 1,
        }))
        with mock.patch.object(gpu_safety, "warn"):
            self.assertTrue(gpu_safety.retire_idle_current_boot_marker())
        self.assertFalse(self.marker.exists())

    def test_idle_recovery_keeps_malformed_current_boot_marker(self):
        self.marker.write_text(json.dumps({
            "version": gpu_safety._STATE_VERSION,
            "engine_rev": "wow64-archs-r12",
            "phase": "wrapper_returned",
            "token": "not-an-owned-token",
            "boot_id": "boot-now",
            "launcher_pid": 424242,
            "created": 1,
            "wrapper_returned": 2,
        }))
        self.assertFalse(gpu_safety.retire_idle_current_boot_marker())
        self.assertTrue(self.marker.exists())

    def test_wrapper_return_phase_is_durable_and_token_owned(self):
        with mock.patch.object(gpu_safety.time, "time", return_value=20):
            token = gpu_safety.arm_gpu_launch()
        with mock.patch.object(gpu_safety.time, "time", return_value=30):
            self.assertTrue(gpu_safety.mark_gpu_wrapper_returned(token))
        state = json.loads(self.marker.read_text())
        self.assertEqual(state["phase"], "wrapper_returned")
        self.assertEqual(state["wrapper_returned"], 30)
        self.assertFalse(gpu_safety.mark_gpu_wrapper_returned("0" * 32))

    def test_explicit_acknowledgement_clears_old_marker_privately(self):
        self.marker.write_text(json.dumps({
            "version": gpu_safety._STATE_VERSION,
            "engine_rev": "wow64-archs-r12",
            "token": "old-token",
            "boot_id": "boot-before-power-loss",
            "launcher_pid": 424242,
            "created": 1,
        }))
        status = gpu_safety.acknowledge_gpu_safety_incident(
            journal_runner=self.clean_journal)
        self.assertTrue(status.can_acknowledge)
        self.assertTrue(status.marker_present)
        self.assertFalse(status.previous_boot_fault)
        self.assertFalse(self.marker.exists())
        self.assertEqual(stat.S_IMODE(self.ack.stat().st_mode), 0o600)
        acknowledgement = json.loads(self.ack.read_text())
        self.assertEqual(acknowledgement["boot_id"], "boot-now")
        self.assertTrue(acknowledgement["marker"])
        self.assertFalse(acknowledgement["previous_boot_fault"])

    def test_acknowledgement_never_bypasses_current_x11_failure(self):
        with self.assertRaisesRegex(
                gpu_safety.BolError, "No previous-boot GPU safety incident"):
            gpu_safety.acknowledge_gpu_safety_incident(
                journal_runner=self.clean_journal)
        self.assertFalse(self.ack.exists())

        def xrandr(*_args, **_kwargs):
            return result("Providers: number : 0\n")

        with mock.patch.object(gpu_safety, "_nvidia_device_with_mesa_glx",
                               return_value=False):
            problem = gpu_safety.graphics_safety_problem(
                {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"},
                xrandr_runner=xrandr,
                journal_runner=self.clean_journal,
            )
        self.assertIn("zero RandR GPU providers", problem)

    def test_active_marker_cannot_be_acknowledged(self):
        self.marker.write_text(json.dumps({
            "version": gpu_safety._STATE_VERSION,
            "engine_rev": "wow64-archs-r12",
            "token": "active-token",
            "boot_id": "boot-now",
            "launcher_pid": _live_pid(self),
            "created": 1,
        }))
        with self.assertRaisesRegex(gpu_safety.BolError, "still active"):
            gpu_safety.acknowledge_gpu_safety_incident()
        self.assertTrue(self.marker.exists())
        self.assertFalse(self.ack.exists())

    def test_dead_current_boot_marker_requires_reboot_before_acknowledgement(self):
        self.marker.write_text(json.dumps({
            "version": gpu_safety._STATE_VERSION,
            "engine_rev": "wow64-archs-r12",
            "phase": "running",
            "token": "1" * 32,
            "boot_id": "boot-now",
            "launcher_pid": 424242,
            "created": 1,
        }))
        status = gpu_safety.gpu_safety_acknowledgement_status(
            journal_runner=self.clean_journal)
        self.assertEqual(status.code, "current-boot-launch")
        self.assertFalse(status.can_acknowledge)
        with self.assertRaisesRegex(gpu_safety.BolError,
                                    "during this boot"):
            gpu_safety.acknowledge_gpu_safety_incident(
                journal_runner=self.clean_journal)
        self.assertTrue(self.marker.exists())
        self.assertFalse(self.ack.exists())

    def test_unreadable_marker_cannot_be_acknowledged(self):
        self.marker.write_text("{torn")
        status = gpu_safety.gpu_safety_acknowledgement_status(
            journal_runner=self.clean_journal)
        self.assertEqual(status.code, "unreadable-marker")
        self.assertFalse(status.can_acknowledge)
        with self.assertRaisesRegex(gpu_safety.BolError,
                                    "cannot prove"):
            gpu_safety.acknowledge_gpu_safety_incident(
                journal_runner=self.clean_journal)
        self.assertTrue(self.marker.exists())
        self.assertFalse(self.ack.exists())

    def test_current_kernel_fault_prevents_old_marker_acknowledgement(self):
        self.marker.write_text(json.dumps({
            "version": gpu_safety._STATE_VERSION,
            "engine_rev": "wow64-archs-r12",
            "phase": "running",
            "token": "1" * 32,
            "boot_id": "boot-before-power-loss",
            "launcher_pid": 424242,
            "created": 1,
        }))

        def current_fault(*_args, **_kwargs):
            return result("amdgpu: GPU reset begin!\n")

        status = gpu_safety.gpu_safety_acknowledgement_status(
            journal_runner=current_fault)
        self.assertEqual(status.code, "current-boot-fault")
        self.assertFalse(status.can_acknowledge)
        with self.assertRaisesRegex(gpu_safety.BolError,
                                    "fatal fault during this boot"):
            gpu_safety.acknowledge_gpu_safety_incident(
                journal_runner=current_fault)
        self.assertTrue(self.marker.exists())
        self.assertFalse(self.ack.exists())

    def test_previous_boot_kernel_fault_is_acknowledgeable_without_marker(self):
        def previous_fault(args, **_kwargs):
            boot = args[args.index("-b") + 1]
            return (result() if boot == "0"
                    else result("NVRM: GPU has fallen off the bus\n"))

        status = gpu_safety.gpu_safety_acknowledgement_status(
            journal_runner=previous_fault)
        self.assertTrue(status.can_acknowledge)
        self.assertFalse(status.marker_present)
        self.assertTrue(status.previous_boot_fault)
        acknowledged = gpu_safety.acknowledge_gpu_safety_incident(
            journal_runner=previous_fault)
        self.assertEqual(acknowledged.code, "previous-boot-incident")
        payload = json.loads(self.ack.read_text())
        self.assertFalse(payload["marker"])
        self.assertTrue(payload["previous_boot_fault"])

    def test_already_acknowledged_fault_cannot_rewrite_ack_state(self):
        def previous_fault(args, **_kwargs):
            boot = args[args.index("-b") + 1]
            return (result() if boot == "0"
                    else result("NVRM: GPU has fallen off the bus\n"))

        gpu_safety.acknowledge_gpu_safety_incident(
            journal_runner=previous_fault)
        with mock.patch.object(gpu_safety, "_write_state_atomic") as write:
            with self.assertRaisesRegex(
                    gpu_safety.BolError,
                    "No previous-boot GPU safety incident"):
                gpu_safety.acknowledge_gpu_safety_incident(
                    journal_runner=previous_fault)
        write.assert_not_called()

    def test_no_incident_never_creates_acknowledgement(self):
        status = gpu_safety.gpu_safety_acknowledgement_status(
            journal_runner=self.clean_journal)
        self.assertEqual(status.code, "none")
        self.assertFalse(status.can_acknowledge)
        with self.assertRaisesRegex(
                gpu_safety.BolError, "No previous-boot GPU safety incident"):
            gpu_safety.acknowledge_gpu_safety_incident(
                journal_runner=self.clean_journal)
        self.assertFalse(self.ack.exists())

    def test_old_boot_legacy_marker_requires_explicit_acknowledgement(self):
        self.marker.write_text(json.dumps({
            "version": gpu_safety._LEGACY_MARKER_VERSION,
            "token": "1" * 32,
            "boot_id": "boot-with-r11",
            "launcher_pid": 424242,
            "created": 1,
        }))
        problem = gpu_safety.graphics_safety_problem(
            {"XDG_SESSION_TYPE": "wayland"},
            journal_runner=self.clean_journal,
        )
        self.assertIn("old marker cannot distinguish a Wine crash", problem)
        self.assertIn("doctor --acknowledge-gpu-crash", problem)
        self.assertTrue(self.marker.exists())

    def test_current_boot_active_legacy_marker_is_not_silently_retired(self):
        self.marker.write_text(json.dumps({
            "version": gpu_safety._LEGACY_MARKER_VERSION,
            "token": "1" * 32,
            "boot_id": "boot-now",
            "launcher_pid": _live_pid(self),
            "created": 1,
        }))
        problem = gpu_safety.graphics_safety_problem(
            {"XDG_SESSION_TYPE": "wayland"},
            journal_runner=self.clean_journal,
        )
        self.assertIn("legacy Minecraft GPU session is still marked active",
                      problem)
        self.assertTrue(self.marker.exists())

    def test_override_is_explicit_and_non_persistent(self):
        env = {"BOL_ALLOW_UNSAFE_GPU": "1"}
        with mock.patch.object(gpu_safety, "graphics_safety_problem",
                               return_value="injected unsafe state"), \
                mock.patch.object(gpu_safety, "warn") as warning:
            gpu_safety.require_safe_graphics_session(env)
        warning.assert_called_once()

    def test_unsafe_state_raises_before_launch(self):
        with mock.patch.object(gpu_safety, "graphics_safety_problem",
                               return_value="injected unsafe state"):
            with self.assertRaisesRegex(gpu_safety.BolError,
                                        "did not start Wine"):
                gpu_safety.require_safe_graphics_session({})


class PreviousBootMarkerTests(unittest.TestCase):
    """A session still open when the computer went down (#500).

    Its marker used to refuse PLAY at the next boot until the player ran
    the acknowledgement, which a shutdown with Minecraft open asked for at
    every boot. PLAY now reads how that boot ended: a shutdown clears it, a
    freeze (#314) and a driver fault keep it.
    """

    BOOT = "c6309f91-0cae-4cea-8893-859cc6db8503"   # as /proc gives it
    HEX = BOOT.replace("-", "")                     # as journalctl wants it
    CREATED = 1_797_450_000

    def setUp(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        self.root = Path(tempdir.name)
        self.marker = self.root / "gpu-launch.json"
        self.warnings = []
        for patcher in (
                mock.patch.object(gpu_safety, "GPU_LAUNCH_MARKER", self.marker),
                mock.patch.object(gpu_safety, "GPU_SAFETY_ACK",
                                  self.root / "gpu-ack.json"),
                mock.patch.object(gpu_safety, "_boot_id",
                                  return_value="f002ef45-cc53-42ec-9fd1-"
                                               "60f5eff22991"),
                mock.patch.object(gpu_safety, "_randr_provider_count",
                                  return_value=None),
                mock.patch.object(gpu_safety, "_previous_boot_clean_stamp",
                                  return_value=self.root / "clean"),
                mock.patch.object(gpu_safety, "warn",
                                  side_effect=self.warnings.append)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self._marker()

    def _marker(self, path=None, **fields):
        state = {
            "version": gpu_safety._STATE_VERSION,
            "engine_rev": "wow64-archs-native32",
            "phase": "running",
            "token": "a" * 32,
            "boot_id": self.BOOT,
            "launcher_pid": 4242,
            "launcher_start": 1234,
            "created": self.CREATED,
            "home": "/somewhere",
        }
        state.update(fields)
        (path or self.marker).write_text(json.dumps(state))

    def _entry(self, message, after, boot=None, **fields):
        entry = {"MESSAGE": message, "_BOOT_ID": boot or self.HEX,
                 "__REALTIME_TIMESTAMP":
                     str((self.CREATED + after) * 1_000_000)}
        entry.update({key: str(value) for key, value in fields.items()})
        return json.dumps(entry)

    def _system_poweroff(self, after=7200):
        return [
            self._entry("System is powering down.", after,
                        _PID=812, _UID=0, _COMM="systemd-logind"),
            self._entry("Reached target poweroff.target - System Power "
                        "Off.", after + 3, _PID=1, _UID=0, _COMM="systemd",
                        UNIT="poweroff.target", JOB_TYPE="start",
                        JOB_RESULT="done"),
            self._entry("Shutting down.", after + 3, _PID=1, _UID=0,
                        _COMM="systemd"),
        ]

    def _user_exit(self, after=7200):
        # All a player outside adm/wheel/systemd-journal can read: their
        # own service manager leaving with the session.
        return [self._entry(
            "Reached target exit.target - Exit the Session.", after,
            _PID=3195, _UID=os.getuid(), _COMM="systemd",
            USER_UNIT="exit.target", JOB_TYPE="start", JOB_RESULT="done")]

    def _played(self, after=60):
        return [self._entry("Started app-hyprland-bedrockonlinux.scope.",
                            after, _PID=1, _UID=0, _COMM="systemd")]

    def _journal(self, tail=(), kernel=(), known=True):
        calls = []

        def run(args, **_kwargs):
            calls.append(list(args))
            if args[args.index("-o") + 1] != "json":
                return result()   # this boot's and the last one's kernel
            if not known:
                return result(stderr="No journal boot entry found for the "
                                     "specified boot.", returncode=1)
            return result("\n".join(kernel if "-k" in args else tail) + "\n")
        return calls, run

    def _problem(self, run):
        return gpu_safety.graphics_safety_problem(
            {"XDG_SESSION_TYPE": "wayland"}, journal_runner=run)

    def test_a_shutdown_with_the_game_open_is_cleared_by_play(self):
        calls, run = self._journal(
            tail=self._played() + self._system_poweroff(),
            kernel=[self._entry("[drm] Initialized amdgpu 3.64.0", 1)])
        self.assertIsNone(self._problem(run))
        self.assertTrue(gpu_safety.settle_previous_boot_markers(
            journal_runner=run))
        self.assertFalse(self.marker.exists())
        self.assertEqual(len(self.warnings), 1)
        self.assertIn("still open when the computer shut down",
                      self.warnings[0])
        self.assertIn("no graphics-driver fault", self.warnings[0])
        # The boot is asked for by its own identifier, never "-1": the
        # marker can be older than the last boot.
        asked = {call[call.index("-b") + 1] for call in calls
                 if "json" in call}
        self.assertEqual(asked, {self.HEX})

    def test_the_players_own_session_ending_is_enough(self):
        _calls, run = self._journal(tail=self._played() + self._user_exit())
        self.assertIsNone(self._problem(run))
        self.assertTrue(gpu_safety.settle_previous_boot_markers(
            journal_runner=run))
        self.assertIn("ends in a normal shutdown", self.warnings[0])

    def test_a_journal_that_ends_without_a_shutdown_keeps_the_refusal(self):
        # Forced off, a power loss, or the freeze the gate exists for (#314).
        _calls, run = self._journal(
            tail=self._played() + [self._entry(
                "pipewire: client too slow", 9000, _PID=2222, _UID=1000,
                _COMM="pipewire")],
            kernel=[self._entry("[drm] Initialized amdgpu 3.64.0", 1)])
        problem = self._problem(run)
        self.assertIn("stopped without shutting down", problem)
        self.assertIn("--acknowledge-gpu-crash", problem)
        self.assertFalse(gpu_safety.settle_previous_boot_markers(
            journal_runner=run))
        self.assertTrue(self.marker.exists())

    def test_a_driver_fault_in_that_boot_keeps_the_refusal(self):
        fault = "amdgpu 0000:01:00.0: GPU reset begin!"
        _calls, run = self._journal(
            tail=self._played() + self._system_poweroff(),
            kernel=[self._entry(fault, 5000)])
        problem = self._problem(run)
        self.assertIn("reported a fault during that boot", problem)
        self.assertIn(fault.lower(), problem)
        self.assertFalse(gpu_safety.settle_previous_boot_markers(
            journal_runner=run))
        self.assertTrue(self.marker.exists())

    def test_a_shutdown_before_the_game_started_is_no_evidence(self):
        # The session manager of an earlier login, then nothing.
        _calls, run = self._journal(
            tail=self._user_exit(after=-600) + self._played())
        self.assertIn("stopped without shutting down", self._problem(run))
        self.assertTrue(self.marker.exists())

    def test_a_shutdown_line_any_program_could_log_is_no_evidence(self):
        _calls, run = self._journal(tail=self._played() + [
            self._entry("Shutting down.", 7200, _PID=4242, _UID=1000,
                        _COMM="Minecraft.Windo"),
            self._entry("Reached target poweroff.target", 7201, _PID=4242,
                        _UID=1000, _COMM="python3", UNIT="poweroff.target",
                        JOB_TYPE="start", JOB_RESULT="done"),
            self._entry("System is powering down.", 7202, _PID=4242,
                        _UID=1000, _COMM="bash")])
        self.assertIn("stopped without shutting down", self._problem(run))

    def test_another_boots_entries_are_not_that_boots(self):
        # Given a boot it has no journal of, journalctl can answer with
        # the current boot's entries, and exit with 0.
        now = "f002ef45cc5342ec9fd160f5eff22991"
        _calls, run = self._journal(
            tail=[self._entry(line, 7200, boot=now) for line in
                  ("System is powering down.",)])
        problem = self._problem(run)
        self.assertIn("did not return cleanly before the last reboot",
                      problem)
        self.assertTrue(self.marker.exists())

    def test_no_journal_of_that_boot_keeps_the_refusal(self):
        for run in (self._journal(known=False)[1], None):
            with self.subTest(journal=run is not None), \
                    mock.patch.object(gpu_safety.shutil, "which",
                                      return_value=None):
                problem = self._problem(run)
                self.assertIn("did not return cleanly before the last "
                              "reboot", problem)
                self.assertFalse(gpu_safety.settle_previous_boot_markers(
                    journal_runner=run))
                self.assertTrue(self.marker.exists())

    def test_a_stop_request_the_launcher_recorded_is_enough(self):
        # The Flatpak cannot read the host's journal: what the launcher
        # noted when the shutdown asked it to stop says it all.
        self._marker(stop_requested=self.CREATED + 7200)
        with mock.patch.object(gpu_safety.shutil, "which", return_value=None):
            self.assertIsNone(self._problem(None))
            self.assertTrue(gpu_safety.settle_previous_boot_markers())
        self.assertFalse(self.marker.exists())
        self.assertIn("asked the launcher to stop", self.warnings[0])

    def test_a_stop_request_does_not_hide_a_driver_fault(self):
        self._marker(stop_requested=self.CREATED + 7200)
        _calls, run = self._journal(
            tail=self._played(),
            kernel=[self._entry("NVRM: Xid (PCI:0000:01:00): 79, GPU has "
                                "fallen off the bus.", 7100)])
        self.assertIn("reported a fault during that boot",
                      self._problem(run))
        self.assertFalse(gpu_safety.settle_previous_boot_markers(
            journal_runner=run))

    def test_a_marker_of_this_boot_is_not_read_this_way(self):
        self._marker(boot_id=gpu_safety._boot_id())
        calls, run = self._journal(tail=self._system_poweroff())
        self.assertFalse(gpu_safety.settle_previous_boot_markers(
            journal_runner=run))
        self.assertEqual(calls, [])
        self.assertTrue(self.marker.exists())

    def test_every_session_record_is_read(self):
        # Two profiles were playing when the computer shut down.
        second = self.marker.with_name(
            "gpu-launch." + "b" * 32 + ".json")
        self._marker(second, token="b" * 32)
        _calls, run = self._journal(
            tail=self._played() + self._system_poweroff())
        self.assertTrue(gpu_safety.settle_previous_boot_markers(
            journal_runner=run))
        self.assertFalse(self.marker.exists())
        self.assertFalse(second.exists())

    def test_play_clears_it_before_refusing(self):
        """The whole way: arm, a shutdown asks to stop, a new boot, PLAY."""
        self.marker.unlink()
        with mock.patch.object(gpu_safety, "_boot_id",
                               return_value=self.BOOT):
            token = gpu_safety.arm_gpu_launch(environ={})
            self.assertTrue(gpu_safety.record_gpu_stop_request(token))
            # Asked twice (SIGTERM, then SIGHUP): the first time is kept.
            first = json.loads(self.marker.read_text())["stop_requested"]
            self.assertTrue(gpu_safety.record_gpu_stop_request(token))
            self.assertEqual(
                json.loads(self.marker.read_text())["stop_requested"], first)
            self.assertFalse(gpu_safety.record_gpu_stop_request("c" * 32))
        with mock.patch.object(gpu_safety.shutil, "which", return_value=None), \
                mock.patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland"},
                                clear=True):
            gpu_safety.require_safe_graphics_session()
            gpu_safety.arm_gpu_launch(environ={})

    def test_a_marker_noting_a_stop_is_still_retired_on_its_own_boot(self):
        # The same-boot retirement checks the marker's fields one by one.
        with mock.patch.object(gpu_safety, "_boot_id",
                               return_value=self.BOOT):
            self._marker(stop_requested=self.CREATED + 5,
                         launcher_pid=2 ** 22 + 7, home=str(gpu_safety.DATA))
            self.assertTrue(gpu_safety.retire_idle_current_boot_marker())
        self.assertFalse(self.marker.exists())


class LauncherIdentityTests(unittest.TestCase):
    """A PID is not a launcher once namespaces recycle it (#299).

    Every Flatpak or container session starts a fresh PID namespace, so the
    next session's launcher usually holds the PID the last one recorded.
    """

    def setUp(self):
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        self.marker = Path(tempdir.name) / "gpu-launch.json"
        for patcher in (
                mock.patch.object(gpu_safety, "GPU_LAUNCH_MARKER", self.marker),
                mock.patch.object(gpu_safety, "GPU_SAFETY_ACK",
                                  Path(tempdir.name) / "gpu-ack.json"),
                mock.patch.object(gpu_safety, "_boot_id",
                                  return_value="boot-now")):
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def clean_journal(*_args, **_kwargs):
        return result()

    def _running_marker(self, **fields):
        state = {
            "version": gpu_safety._STATE_VERSION,
            "engine_rev": "wow64-archs-native19",
            "phase": "running",
            "token": "1" * 32,
            "boot_id": "boot-now",
            "launcher_pid": os.getpid(),
            "created": 1,
        }
        state.update(fields)
        self.marker.write_text(json.dumps(state))

    def _problem(self):
        return gpu_safety.graphics_safety_problem(
            {"XDG_SESSION_TYPE": "wayland"},
            journal_runner=self.clean_journal,
        )

    def test_a_process_reports_its_own_start(self):
        started = gpu_safety._process_start(os.getpid())
        self.assertIsInstance(started, int)
        self.assertGreater(started, 0)
        self.assertIsNone(gpu_safety._process_start(2 ** 31))

    def test_a_marker_records_who_armed_it(self):
        token = gpu_safety.arm_gpu_launch()
        state = json.loads(self.marker.read_text())
        self.assertEqual(state["launcher_pid"], os.getpid())
        self.assertEqual(state["launcher_start"],
                         gpu_safety._process_start(os.getpid()))
        self.assertTrue(gpu_safety.disarm_gpu_launch(token))

    def test_a_recycled_pid_is_not_a_running_launcher(self):
        # The previous session's launcher had this PID in its own namespace.
        self._running_marker(
            launcher_start=gpu_safety._process_start(os.getpid()) - 1)
        problem = self._problem()
        self.assertNotIn("still marked active", problem)
        self.assertIn("did not return cleanly during this boot", problem)
        self.assertEqual(
            gpu_safety._acknowledgement_marker_scope(self.marker), "current")

    def test_the_launcher_itself_is_still_recognised(self):
        self._running_marker(
            launcher_start=gpu_safety._process_start(os.getpid()))
        self.assertIn("still marked active", self._problem())
        self.assertEqual(
            gpu_safety._acknowledgement_marker_scope(self.marker), "active")

    def test_a_marker_from_before_the_start_time_keeps_the_pid_answer(self):
        # Another launcher that is alive is another profile playing: nothing
        # to stop PLAY for, and still nothing an acknowledgement may clear.
        self._running_marker(launcher_pid=_live_pid(self))
        self.assertIsNone(self._problem())
        self.assertEqual(
            gpu_safety._acknowledgement_marker_scope(self.marker), "active")

    def test_an_older_marker_naming_this_process_is_a_recycled_pid(self):
        # This launcher records its start time; a marker without one that
        # names its PID was written by another process in another namespace.
        self._running_marker()
        self.assertNotIn("still marked active", self._problem())

    def test_an_orphan_with_a_start_time_can_still_be_retired(self):
        self._running_marker(phase="wrapper_returned", wrapper_returned=2,
                             launcher_start=12345)
        self.assertTrue(gpu_safety.retire_idle_current_boot_marker())
        self.assertFalse(self.marker.exists())

    def test_a_malformed_start_time_is_not_retired(self):
        self._running_marker(phase="wrapper_returned", wrapper_returned=2,
                             launcher_start="yesterday")
        self.assertFalse(gpu_safety.retire_idle_current_boot_marker())
        self.assertTrue(self.marker.exists())

    def test_this_launchers_own_ended_session_is_retired_under_its_lock(self):
        # Left "running" by a session whose teardown never reached it; the
        # same launcher's next PLAY holds the profile lock, which that
        # session would still hold if it were going on. It used to say
        # "still marked active in this launcher" until a restart.
        self._running_marker(
            launcher_start=gpu_safety._process_start(os.getpid()))
        with tempfile.TemporaryDirectory() as data, \
                mock.patch.object(prefix, "DATA", Path(data)), \
                mock.patch.object(gpu_safety, "warn") as said:
            with prefix.prefix_operation_lock("start Minecraft"):
                self.assertTrue(gpu_safety.retire_idle_current_boot_marker())
        self.assertFalse(self.marker.exists())
        self.assertIn("this launcher", said.call_args[0][0])

    def test_without_the_lock_this_launchers_marker_stays(self):
        self._running_marker(
            launcher_start=gpu_safety._process_start(os.getpid()))
        self.assertFalse(gpu_safety.retire_idle_current_boot_marker())
        self.assertTrue(self.marker.exists())

    def test_another_homes_marker_of_this_launcher_stays(self):
        self._running_marker(
            launcher_start=gpu_safety._process_start(os.getpid()),
            home="/elsewhere/profile")
        with tempfile.TemporaryDirectory() as data, \
                mock.patch.object(prefix, "DATA", Path(data)), \
                mock.patch.object(gpu_safety, "_home_session_over",
                                  return_value=True):
            with prefix.prefix_operation_lock("start Minecraft"):
                self.assertFalse(
                    gpu_safety.retire_idle_current_boot_marker())
        self.assertTrue(self.marker.exists())

    def test_a_session_being_played_is_told_apart_for_the_report(self):
        # #418: a report sent while Minecraft ran listed the game's own
        # marker as a session to close or force-stop.
        self._running_marker(
            launcher_start=gpu_safety._process_start(os.getpid()))
        self.assertFalse(gpu_safety.session_running_here())
        with tempfile.TemporaryDirectory() as data, \
                mock.patch.object(prefix, "DATA", Path(data)):
            with prefix.prefix_operation_lock("start Minecraft"):
                self.assertTrue(gpu_safety.session_running_here())
                with mock.patch.object(
                        gpu_safety, "graphics_safety_problem",
                        return_value=None):
                    from bol import report
                    self.assertEqual(
                        report._graphics_safety_line(),
                        "OK (Minecraft is running from this launcher now)")



class RandrLibraryProbeTests(unittest.TestCase):
    def test_the_library_probe_needs_a_display(self):
        self.assertIsNone(gpu_safety._randr_provider_count({}))
        self.assertIsNone(gpu_safety._randr_provider_count({"DISPLAY": " "}))

    @unittest.skipUnless(
        os.environ.get("DISPLAY") and gpu_safety.shutil.which("xrandr"),
        "needs an X server and the xrandr program")
    def test_the_library_counts_what_xrandr_counts(self):
        cli = gpu_safety._xrandr_provider_count(os.environ)
        if cli is None:
            self.skipTest("xrandr could not list this server's providers")
        self.assertEqual(gpu_safety._randr_provider_count(os.environ), cli)


class AcknowledgementGuidanceTests(unittest.TestCase):
    """The blocking message must name a command this installation can run."""

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name)
        self.marker = self.root / "gpu-launch.json"
        self.marker.write_text(json.dumps({
            "version": gpu_safety._STATE_VERSION,
            "engine_rev": "wow64-archs-native12",
            "token": "1" * 32,
            "boot_id": "boot-before-power-loss",
            "launcher_pid": 424242,
            "created": 1,
        }))

    def problem(self, packaged_command):
        calls = []

        def fake_launcher_command(*arguments):
            calls.append(arguments)
            return packaged_command + " " + " ".join(arguments)

        with mock.patch.object(gpu_safety, "GPU_LAUNCH_MARKER", self.marker), \
                mock.patch.object(gpu_safety, "_boot_id",
                                  return_value="boot-now"), \
                mock.patch.object(gpu_safety, "launcher_command",
                                  fake_launcher_command):
            return gpu_safety.interrupted_launch_problem(), calls

    def test_guidance_uses_the_packaging_aware_invocation(self):
        problem, calls = self.problem(
            "/home/p/BedrockOnLinux-2.1.1-x86_64.AppImage")
        self.assertIn(
            "/home/p/BedrockOnLinux-2.1.1-x86_64.AppImage doctor "
            "--acknowledge-gpu-crash",
            problem,
        )
        self.assertNotIn("'bedrock-on-linux doctor", problem)
        self.assertEqual(
            calls, [("doctor", "--acknowledge-gpu-crash")])

    def test_flatpak_guidance_is_runnable(self):
        problem, _calls = self.problem(
            "flatpak run io.github.wyze3306.BedrockOnLinux")
        self.assertIn(
            "flatpak run io.github.wyze3306.BedrockOnLinux doctor "
            "--acknowledge-gpu-crash",
            problem,
        )


class OverrideGuidanceTests(unittest.TestCase):
    """The override has to reach the launcher, not only be named (#301).

    "BOL_ALLOW_UNSAFE_GPU=1" alone was tried as written and changed nothing:
    a bare shell assignment reaches no program, and the custom-environment
    setting only reaches the game.
    """

    def test_a_flatpak_is_given_the_variable_through_flatpak_run(self):
        command = gpu_safety.unsafe_gpu_override_command(
            {"FLATPAK_ID": "io.github.wyze3306.BedrockOnLinux"})
        self.assertEqual(
            command, "flatpak run --env=BOL_ALLOW_UNSAFE_GPU=1 "
                     "io.github.wyze3306.BedrockOnLinux")

    def test_an_appimage_is_started_through_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            appimage = Path(tmp) / "BedrockOnLinux-2.2.7-x86_64.AppImage"
            appimage.write_bytes(b"")
            with mock.patch.object(gpu_safety, "launcher_command",
                                   lambda environ=None: str(appimage)):
                command = gpu_safety.unsafe_gpu_override_command({})
        self.assertEqual(command, f"env BOL_ALLOW_UNSAFE_GPU=1 {appimage}")

    def test_the_block_names_the_command_and_where_the_setting_goes(self):
        with mock.patch.object(gpu_safety, "graphics_safety_problem",
                               return_value="injected unsafe state"), \
                mock.patch.object(gpu_safety, "launcher_command",
                                  lambda environ=None: "bedrock-on-linux"):
            with self.assertRaises(gpu_safety.BolError) as raised:
                gpu_safety.require_safe_graphics_session({})
        message = str(raised.exception)
        self.assertIn("'env BOL_ALLOW_UNSAFE_GPU=1 bedrock-on-linux'",
                      message)
        self.assertIn("only reach the game", message)


    def test_a_steam_shortcut_is_told_where_the_variable_goes(self):
        # Steam takes the whole Target as one program path: a Target of
        # "env BOL_ALLOW_UNSAFE_GPU=1 <AppImage>" starts nothing at all.
        with mock.patch.object(gpu_safety, "graphics_safety_problem",
                               return_value="injected unsafe state"), \
                mock.patch.object(gpu_safety, "launcher_command",
                                  lambda environ=None: "bedrock-on-linux"):
            with self.assertRaises(gpu_safety.BolError) as raised:
                gpu_safety.require_safe_graphics_session(
                    {"SteamAppId": "2716672805"})
            with self.assertRaises(gpu_safety.BolError) as outside:
                gpu_safety.require_safe_graphics_session({"SteamAppId": "0"})
        self.assertIn("'BOL_ALLOW_UNSAFE_GPU=1 %command% play'",
                      str(raised.exception))
        self.assertIn("Target as the program alone", str(raised.exception))
        self.assertNotIn("%command%", str(outside.exception))


class OverrideReplacesTheMarkerTests(unittest.TestCase):
    """BOL_ALLOW_UNSAFE_GPU=1 gets past an interrupted launch for real.

    It let require_safe_graphics_session through, and then arming the new
    launch met the old marker and refused anyway: "even the env does not
    work". Without the variable, nothing about the refusal changes.
    """

    OVERRIDE = {"BOL_ALLOW_UNSAFE_GPU": "1"}

    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.marker = Path(self.tempdir.name) / "gpu-launch.json"
        for patcher in (
                mock.patch.object(gpu_safety, "GPU_LAUNCH_MARKER", self.marker),
                mock.patch.object(gpu_safety, "_boot_id",
                                  return_value="boot-now")):
            patcher.start()
            self.addCleanup(patcher.stop)
        warn = mock.patch.object(gpu_safety, "warn")
        self.warn = warn.start()
        self.addCleanup(warn.stop)

    def _previous_boot_marker(self, phase="running"):
        self.marker.write_text(json.dumps({
            "version": 2, "engine_rev": "rev", "phase": phase,
            "token": "a" * 32, "boot_id": "boot-old",
            "launcher_pid": 4242, "launcher_start": 1, "created": 1,
        }))

    def test_without_the_override_the_old_marker_still_refuses(self):
        self._previous_boot_marker()
        with self.assertRaisesRegex(gpu_safety.BolError,
                                    "still marked interrupted"):
            gpu_safety.arm_gpu_launch(environ={})
        self.assertEqual(json.loads(self.marker.read_text())["boot_id"],
                         "boot-old")

    def test_the_override_replaces_a_previous_boot_marker(self):
        self._previous_boot_marker()
        token = gpu_safety.arm_gpu_launch(environ=self.OVERRIDE)
        state = json.loads(self.marker.read_text())
        self.assertEqual(state["token"], token)
        self.assertEqual(state["boot_id"], "boot-now")
        self.assertEqual(state["phase"], "running")
        message = self.warn.call_args[0][0]
        self.assertIn("an earlier boot", message)
        self.assertIn("own risk", message)

    def test_the_replacement_can_still_be_retired_like_any_marker(self):
        # The new marker must carry exactly the usual fields, or the
        # same-boot recovery (#299) would refuse it later.
        self._previous_boot_marker(phase="wrapper_returned")
        token = gpu_safety.arm_gpu_launch(environ=self.OVERRIDE)
        self.assertTrue(gpu_safety.mark_gpu_wrapper_returned(token))
        self.assertTrue(gpu_safety.retire_idle_current_boot_marker())
        self.assertFalse(self.marker.exists())

    def test_an_unreadable_marker_is_replaced_too(self):
        # The acknowledgement cannot vouch for one, so this is the way out.
        self.marker.write_text("{torn")
        gpu_safety.arm_gpu_launch(environ=self.OVERRIDE)
        self.assertEqual(json.loads(self.marker.read_text())["boot_id"],
                         "boot-now")
        self.assertIn("unreadable", self.warn.call_args[0][0])

    def test_a_directory_in_its_place_is_never_removed(self):
        self.marker.mkdir()
        with self.assertRaisesRegex(gpu_safety.BolError, "directory"):
            gpu_safety.arm_gpu_launch(environ=self.OVERRIDE)
        self.assertTrue(self.marker.is_dir())

    def test_no_marker_needs_no_replacement(self):
        gpu_safety.arm_gpu_launch(environ=self.OVERRIDE)
        self.assertTrue(self.marker.exists())
        self.warn.assert_not_called()

    def test_the_override_names_what_the_marker_was_hiding(self):
        self._previous_boot_marker()
        with mock.patch.object(gpu_safety, "_kernel_driver_fault_scope",
                               return_value="current"):
            gpu_safety.require_safe_graphics_session(
                {"BOL_ALLOW_UNSAFE_GPU": "1",
                 "XDG_SESSION_TYPE": "wayland"})
        message = self.warn.call_args[0][0]
        self.assertIn("did not return cleanly", message)
        self.assertIn("fatal kernel fault during this boot", message)

    def test_a_marker_refusal_gives_no_driver_repair_advice(self):
        # The game was open at shutdown: nothing says the driver is broken.
        self._previous_boot_marker()
        with mock.patch.object(gpu_safety, "_kernel_driver_fault_scope",
                               return_value=None):
            with self.assertRaises(gpu_safety.BolError) as raised:
                gpu_safety.require_safe_graphics_session(
                    {"XDG_SESSION_TYPE": "wayland"})
        message = str(raised.exception)
        self.assertIn("shut down with Minecraft still open", message)
        self.assertNotIn("Repair/reinstall", message)
        self.assertNotIn("reboot before retrying", message)
        self.assertIn("BOL_ALLOW_UNSAFE_GPU=1", message)


if __name__ == "__main__":
    unittest.main()
