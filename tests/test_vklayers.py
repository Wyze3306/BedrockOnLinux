"""Implicit Vulkan layers that crash the game are turned off for it (#461)."""
# SPDX-License-Identifier: MIT

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bol import vklayers

LSFG = {
    "file_format_version": "1.0.0",
    "layer": {
        "name": "VK_LAYER_LSFGVK_frame_generation",
        "type": "GLOBAL",
        "library_path": "liblsfg-vk-layer.so",
        "disable_environment": {"DISABLE_LSFGVK": "1"},
    },
}
MESA = {
    "file_format_version": "1.0.0",
    "layer": {
        "name": "VK_LAYER_MESA_device_select",
        "disable_environment": {"NODEVICE_SELECT": "1"},
    },
}


class QuietBrokenLayersTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.layers = self.root / "share" / "vulkan" / "implicit_layer.d"
        self.layers.mkdir(parents=True)
        self.environ = {"HOME": str(self.root / "home"),
                        "XDG_CONFIG_DIRS": str(self.root / "none"),
                        "XDG_DATA_DIRS": str(self.root / "share")}
        patcher = mock.patch.object(vklayers, "info")
        self.info = patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, name, manifest):
        (self.layers / name).write_text(json.dumps(manifest))

    def quiet(self, custom_env="", env=None):
        env = {} if env is None else env
        found = vklayers.quiet_broken_layers(env, custom_env, self.environ)
        return env, found

    def test_lsfg_vk_is_turned_off_through_its_own_variable(self):
        self.write("VkLayer_LSFGVK_frame_generation.json", LSFG)
        env, found = self.quiet()
        self.assertEqual(env, {"DISABLE_LSFGVK": "1"})
        self.assertEqual(found, ["VK_LAYER_LSFGVK_frame_generation"])
        self.info.assert_called_once()

    def test_other_layers_are_left_alone(self):
        self.write("VkLayer_MESA_device_select.json", MESA)
        env, found = self.quiet()
        self.assertEqual((env, found), ({}, []))
        self.info.assert_not_called()

    def test_a_player_who_sets_an_lsfg_variable_keeps_the_layer(self):
        self.write("VkLayer_LSFGVK_frame_generation.json", LSFG)
        env, found = self.quiet("LSFG_MULTIPLIER=2")
        self.assertEqual((env, found), ({}, []))

    def test_a_layer_that_waits_for_its_enable_variable_is_already_off(self):
        manifest = json.loads(json.dumps(LSFG))
        manifest["layer"]["enable_environment"] = {"ENABLE_LSFG": "1"}
        self.write("VkLayer_LSFGVK_frame_generation.json", manifest)
        self.assertEqual(self.quiet(), ({}, []))
        env, found = self.quiet(env={"ENABLE_LSFG": "1"})
        self.assertEqual(env["DISABLE_LSFGVK"], "1")

    def test_an_older_layer_name_and_a_multi_layer_manifest(self):
        self.write("lsfg.json", {"file_format_version": "1.2.0", "layers": [
            {"name": "VK_LAYER_LS_frame_generation",
             "disable_environment": {"DISABLE_LSFG": "1"}}]})
        env, _ = self.quiet()
        self.assertEqual(env, {"DISABLE_LSFG": "1"})

    def test_an_unreadable_manifest_is_skipped(self):
        (self.layers / "broken.json").write_text("{not json")
        self.assertEqual(self.quiet(), ({}, []))


if __name__ == "__main__":
    unittest.main()
