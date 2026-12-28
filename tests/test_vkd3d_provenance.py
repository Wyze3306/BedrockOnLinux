"""The vendored vkd3d-proton bundle, its build recipe and its release wiring
must describe one and the same payload."""
from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "third_party/vkd3d-proton-universal"
BUILD_RECIPE = ROOT / "scripts/build-vkd3d-universal.sh"
PACKAGE_ENGINE = ROOT / "scripts/package-engine.sh"
RELEASE_TAG = ROOT / "scripts/vkd3d-release-tag.sh"
WORKFLOWS = ROOT / ".github/workflows"
_BASH = shutil.which("bash") or "/bin/bash"

# provenance.env key -> the bundle file whose SHA-256 it locks.
LOCKED_FILES = {
    "VKD3D_REVERT_PATCH_SHA256": "restore-nv-dgc.patch",
    "VKD3D_OCCLUSION_PATCH_SHA256": "fix-occluded-frame-latency.patch",
    "VKD3D_LIMITER_PATCH_SHA256": "fix-frame-limiter-busy-wait.patch",
    "VKD3D_LATENCY_PATCH_SHA256":
        "start-frames-early-while-they-miss-the-display.patch",
    "VKD3D_LICENSE_SHA256": "COPYING.LGPL-2.1",
    "VKD3D_SUBMODULE_LOCK_SHA256": "submodules.lock",
    "VKD3D_OUTPUT_HASHES_SHA256": "OUTPUT-SHA256SUMS",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _lock() -> dict:
    values = {}
    for line in (BUNDLE / "provenance.env").read_text().splitlines():
        match = re.fullmatch(r"([A-Z0-9_]+)='([^']*)'", line)
        if match:
            values[match.group(1)] = match.group(2)
    return values


class VendoredBundleTests(unittest.TestCase):
    def test_provenance_lock_matches_every_vendored_file(self):
        lock = _lock()
        for key, name in LOCKED_FILES.items():
            with self.subTest(file=name):
                self.assertEqual(lock[key], _sha256(BUNDLE / name))

    def test_a_pending_patch_is_described_and_not_built(self):
        """pending/ waits for the next engine: no build may name a patch
        there, and one that moved up leaves nothing behind."""
        built = "".join(path.read_text(encoding="utf-8") for path in (
            BUILD_RECIPE, PACKAGE_ENGINE, BUNDLE / "provenance.env",
            ROOT / "scripts/build-vkd3d-arm64x.sh",
            ROOT / "scripts/package-engine-arm64.sh"))
        # A folder in there holds what another vkd3d-proton version needs.
        for path in sorted((BUNDLE / "pending").rglob("*.patch")):
            with self.subTest(patch=path.name):
                self.assertNotIn(path.name, built)
                self.assertIn(f"## {path.name} (#",
                              (path.parent / "README.md").read_text(
                                  encoding="utf-8"))
                self.assertNotIn(b"\r", path.read_bytes())
                self.assertFalse((BUNDLE / path.name).exists())

    def test_the_port_to_the_next_version_can_replace_the_pinned_one(self):
        # #539: v3.2 has the submodules v3.0.1 has, at commits of its own, so
        # its lock takes the place of the other as it is.
        lock, port = ([line.split(" ") for line in path.read_bytes().decode(
            "ascii").removesuffix("\n").split("\n")] for path in (
                BUNDLE / "submodules.lock",
                BUNDLE / "pending/vkd3d-3.2/submodules.lock"))
        self.assertEqual([name for _, name in port],
                         [name for _, name in lock])
        self.assertNotEqual(port, lock)
        for commit, _ in port:
            self.assertRegex(commit, r"\A[0-9a-f]{40}\Z")

    def test_the_port_never_asks_for_memory_aligned_on_nothing(self):
        # The NV extension's alignment is 0 on every driver without it, and
        # vkd3d-proton asserts on that.
        patch = (BUNDLE / "pending/vkd3d-3.2/restore-nv-dgc-3.2.patch"
                 ).read_text(encoding="utf-8")
        body = patch[patch.index(
            "signature->state_template.dgc.stride,\n-"):]
        self.assertIn("+            max(sizeof(uint32_t), "
                      "list->device->device_info."
                      "device_generated_commands_properties_nv."
                      "minIndirectCommandsBufferOffsetAlignment),\n",
                      body[:body.index("return E_OUTOFMEMORY;")])

    def test_the_launcher_names_the_variable_the_patch_reads(self):
        # #494: the engine's half does nothing until the launcher gives it
        # the display's rate.
        name = "VKD3D_SWAPCHAIN_ADAPTIVE_LATENCY_RATE"
        patches = "".join(path.read_text(encoding="utf-8")
                          for path in BUNDLE.rglob("*.patch"))
        self.assertIn(f'vkd3d_get_env_var("{name}"', patches)
        self.assertIn(f'name = "{name}"',
                      (ROOT / "bol/launch.py").read_text(encoding="utf-8"))

    def test_packager_pins_the_same_bundle_the_recipe_builds(self):
        script = PACKAGE_ENGINE.read_text(encoding="utf-8")
        body = script[script.index("verify_reviewed_provenance() {"):]
        body = body[:body.index("\n}\n")]
        pinned = dict(
            (name, digest) for name, digest in re.findall(
                r'verify_sha256 "\$root/([^"]+)" \\\n\s+"([0-9a-f]{64})"',
                body))
        expected = {name: _sha256(BUNDLE / name)
                    for name in LOCKED_FILES.values()}
        expected["provenance.env"] = _sha256(BUNDLE / "provenance.env")
        self.assertEqual(pinned, expected)

        files = script[script.index("PROVENANCE_FILES=("):]
        files = files[:files.index(")")].split()[1:]
        self.assertEqual(sorted(files), sorted(expected))

    def test_output_hash_lock_lists_the_four_universal_dlls(self):
        entries = [line.split() for line in
                   (BUNDLE / "OUTPUT-SHA256SUMS").read_text().splitlines()]
        self.assertEqual([path for _, path in entries], [
            "x64/d3d12.dll", "x64/d3d12core.dll",
            "x86/d3d12.dll", "x86/d3d12core.dll"])
        for digest, _ in entries:
            self.assertRegex(digest, r"^[0-9a-f]{64}$")

    def test_recipe_applies_the_patches_in_their_order(self):
        script = BUILD_RECIPE.read_text(encoding="utf-8")
        revert_check = script.index(
            'cmp "$REVERT_PATCH" "$GENERATED_PATCH"')
        occlusion = script.index(
            'apply --index --whitespace=nowarn "$OCCLUSION_PATCH"')
        limiter = script.index(
            'apply --index --whitespace=nowarn "$LIMITER_PATCH"')
        latency = script.index(
            'apply --index --whitespace=nowarn "$LATENCY_PATCH"')
        first_build = script.index("build_arch 64 ")
        self.assertLess(revert_check, occlusion)
        self.assertLess(occlusion, limiter)
        self.assertLess(limiter, latency)
        self.assertLess(latency, first_build)
        self.assertIn('"$VKD3D_LIMITER_PATCH_SHA256"', script)
        self.assertIn('"$VKD3D_LATENCY_PATCH_SHA256"', script)
        # The patches travel with the built payload's provenance.
        install = script[script.index('install -m 0644 "$LOCK_FILE"'):]
        self.assertIn('"$LIMITER_PATCH"', install[:install.index("\n{")])
        self.assertIn('"$LATENCY_PATCH"', install[:install.index("\n{")])

    def test_the_arm_payload_takes_the_same_patches(self):
        script = (ROOT / "scripts/build-vkd3d-arm64x.sh").read_text(
            encoding="utf-8")
        order = [script.index(f'apply --index --whitespace=nowarn "${name}"')
                 for name in ("OCCLUSION_PATCH", "LIMITER_PATCH",
                              "LATENCY_PATCH", "HYBRID_PATCH")]
        self.assertEqual(order, sorted(order))
        for key in ("OCCLUSION", "LIMITER", "LATENCY"):
            self.assertIn(f'"$VKD3D_{key}_PATCH_SHA256"', script)

    def test_limiter_patch_only_changes_the_wine_threshold(self):
        patch = (BUNDLE / "fix-frame-limiter-busy-wait.patch").read_text()
        self.assertEqual(
            re.findall(r"^diff --git a/(\S+)", patch, re.M),
            ["libs/vkd3d/swapchain.c"])
        self.assertIn("+    if (is_wine && sleep_state->NtDelayExecution)",
                      patch)
        self.assertIn("+        sleep_state->sleep_threshold_ns = 500000;",
                      patch)
        # Windows and native builds keep the scaled upstream threshold.
        self.assertEqual(
            patch.count("+    sleep_state->sleep_threshold_scales = true;"),
            2)


class ReleaseTagTests(unittest.TestCase):
    def test_tag_is_named_after_the_output_hash_lock(self):
        result = subprocess.run(
            [_BASH, str(RELEASE_TAG)], stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        lock = _lock()["VKD3D_OUTPUT_HASHES_SHA256"]
        self.assertEqual(result.stdout.strip(),
                         "vkd3d-3.0.1-nv-dgc-" + lock[:12])

    def test_store_names_carry_the_output_hash_lock(self):
        lock = _lock()["VKD3D_OUTPUT_HASHES_SHA256"][:12]
        result = subprocess.run(
            [_BASH, str(RELEASE_TAG), "--asset"], stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(),
                         f"vkd3d-universal-3.0.1-nv-dgc-{lock}.tar.gz")

    def test_tag_refuses_an_output_lock_that_does_not_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "scripts").mkdir()
            shutil.copy2(RELEASE_TAG, root / "scripts")
            bundle = root / "third_party/vkd3d-proton-universal"
            bundle.mkdir(parents=True)
            shutil.copy2(BUNDLE / "provenance.env", bundle)
            (bundle / "OUTPUT-SHA256SUMS").write_text("tampered\n")
            result = subprocess.run(
                [_BASH, str(root / "scripts/vkd3d-release-tag.sh")],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("does not match its lock", result.stderr)

    def test_workflows_resolve_the_payload_release_through_the_lock(self):
        for name in ("build-vkd3d.yml", "build-engine.yml", "release.yml"):
            with self.subTest(workflow=name):
                text = (WORKFLOWS / name).read_text(encoding="utf-8")
                self.assertIn("scripts/vkd3d-release-tag.sh", text)
                # The fixed tag holds the payload earlier engine revisions
                # were assembled from; nothing may publish to or resolve it.
                self.assertNotRegex(text, r"vkd3d-3\.0\.1-nv-dgc(?![-\w.])")


if __name__ == "__main__":
    unittest.main()
