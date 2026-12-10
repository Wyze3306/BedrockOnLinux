"""Implicit Vulkan layers that stop the game from starting under Wine.

An implicit layer is loaded into every Vulkan program on the computer, the
game included, without being asked for. lsfg-vk (Lossless Scaling frame
generation on Linux) is one: when it cannot read its own configuration it
still sits in the instance chain without a vkGetInstanceProcAddr, and the
game dies in DXVK's first Vulkan call with an exception frame Wine cannot
dispatch (#461). Each such layer is turned off for the game through the
variable its own manifest names for that, unless the player asked for it in
the custom environment.
"""
# SPDX-License-Identifier: MIT

import json
import os
import re
from pathlib import Path

from .log import info
from .util import custom_env_keys

# (layer name, what players call it, a variable prefix that means "keep it").
_BROKEN = (
    (re.compile(r"^VK_LAYER_LS(FGVK)?_frame_generation$"), "lsfg-vk", "LSFG"),
)


def _search_dirs(environ):
    """Where the Vulkan loader looks for implicit layers, in its order."""
    home = Path(environ.get("HOME") or Path.home())
    config_home = environ.get("XDG_CONFIG_HOME") or str(home / ".config")
    config_dirs = environ.get("XDG_CONFIG_DIRS") or "/etc/xdg"
    data_home = environ.get("XDG_DATA_HOME") or str(home / ".local" / "share")
    data_dirs = environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    roots = [config_home, *config_dirs.split(":"), "/etc", data_home,
             *data_dirs.split(":")]
    dirs = [Path(root) / "vulkan" / "implicit_layer.d" for root in roots if root]
    for name in ("VK_IMPLICIT_LAYER_PATH", "VK_ADD_IMPLICIT_LAYER_PATH"):
        dirs += [Path(p) for p in (environ.get(name) or "").split(":") if p]
    return dirs


def _layers(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    found = data.get("layers") or [data.get("layer")]
    return [layer for layer in found if isinstance(layer, dict)]


def _manifests(environ):
    seen = set()
    for directory in _search_dirs(environ):
        try:
            files = sorted(directory.glob("*.json"))
        except OSError:
            continue
        for path in files:
            try:
                key = path.resolve()
            except OSError:
                key = path
            if key in seen:
                continue
            seen.add(key)
            yield from _layers(path)


def _switched_on(layer, env):
    """Whether the loader would load this layer for ``env``."""
    enable = layer.get("enable_environment")
    if isinstance(enable, dict) and enable:
        return any(env.get(name) == value for name, value in enable.items())
    return True


def quiet_broken_layers(env, custom_env="", environ=None):
    """Turn off, for the game, the implicit layers known to crash it.

    Returns the names of the layers turned off.
    """
    environ = os.environ if environ is None else environ
    asked = custom_env_keys(custom_env)
    quieted = []
    for layer in _manifests(environ):
        name = str(layer.get("name") or "")
        for pattern, label, keep_prefix in _BROKEN:
            if not pattern.match(name) or name in quieted:
                continue
            if any(key.upper().startswith(keep_prefix) for key in asked):
                continue
            disable = layer.get("disable_environment")
            if not isinstance(disable, dict) or not disable:
                continue
            if not _switched_on(layer, env):
                continue
            var, value = next(iter(disable.items()))
            if var in asked:
                continue
            env[var] = str(value) or "1"
            quieted.append(name)
            info(f"Turned off the {label} Vulkan layer for the game: under "
                 f"Wine it breaks Vulkan and the game crashes at start. Setting "
                 f"any {keep_prefix}… variable in Settings ▸ Custom environment "
                 f"keeps it on.")
    return quieted
