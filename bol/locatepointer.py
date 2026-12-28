"""bol.locatepointer - the desktop option that keeps Left Ctrl from the game.

Cinnamon ("Show position of pointer when the Control key is pressed") and
GNOME ("Locate Pointer") can ring the pointer when Left Ctrl is pressed on its
own. On an X11 session the window manager, Cinnamon's Muffin or GNOME's
Mutter, takes that key with a passive grab on the root window, and when
another key follows it replays only that key to the window under focus: the
game is handed C with the Control modifier set, but never the press of Left
Ctrl itself (Ubuntu bug 1872230). Wine keeps its own key state from the
presses it is given, so to the game the shortcut is a plain C: Ctrl+C, Ctrl+V
and Ctrl+A do nothing in the chat and in a command block, while Right Ctrl,
which the desktop does not take, works (#504). On Wayland, Mutter hands the
key on once it has seen it, so only X11 sessions lose it.

Engines from native35 and arm64ec-native5 on hand that key to the game (patch
0039), so nothing is said with one of them. An older engine a player chose, and
GDK-Proton-CachyOS, still lose it.

Only the desktop's own settings are read, with gsettings, and nothing is
changed. A launcher in Flatpak sees the settings of its sandbox rather than
the desktop's: PLAY says nothing there, and a problem report that the option
was not checked.
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess

from . import engine_arch
from .steamlaunch import in_flatpak

# For each desktop: a name in XDG_CURRENT_DESKTOP, the schema and key of the
# switch, the schema and key of the key the window manager then takes, and
# where the switch is in that desktop's settings.
_DESKTOPS = (
    ("cinnamon",
     ("org.cinnamon.desktop.peripherals.mouse", "locate-pointer"),
     ("org.cinnamon.muffin", "locate-pointer-key"),
     "Cinnamon's \u201cShow position of pointer when the Control key is "
     "pressed\u201d option (System Settings \u203a Mouse and Touchpad)"),
    ("gnome",
     ("org.gnome.desktop.interface", "locate-pointer"),
     ("org.gnome.mutter", "locate-pointer-key"),
     "GNOME's \u201cLocate Pointer\u201d option (Settings \u203a "
     "Accessibility \u203a Pointing & Clicking)"),
)

_KEY_NAMES = {"Control_L": "Left Ctrl", "Control_R": "Right Ctrl"}
_OTHER_KEY = {"Control_L": "Right Ctrl", "Control_R": "Left Ctrl"}

# The first engines with patch 0039.
_HANDED_ON_SINCE = {"wow64-archs-native": 35, "arm64ec-native": 5}
_REV_RE = re.compile(r"(wow64-archs-native|arm64ec-native)(\d+)")

SILENCE = "Silence this notice with BOL_SKIP_CTRL_CHECK=1."


def _desktop(environ):
    """The entry of _DESKTOPS for the running desktop, or None."""
    names = (environ.get("XDG_CURRENT_DESKTOP") or "").lower().split(":")
    for entry in _DESKTOPS:
        # Cinnamon names itself X-Cinnamon, Ubuntu's GNOME ubuntu:GNOME.
        if any(name.strip().endswith(entry[0]) for name in names):
            return entry
    return None


def _wayland(environ):
    session = (environ.get("XDG_SESSION_TYPE") or "").strip().lower()
    return session == "wayland" or bool(environ.get("WAYLAND_DISPLAY"))


def _gsettings_get(runner, schema, key):
    """The value gsettings prints for schema/key, or None when unreadable."""
    try:
        proc = runner(["gsettings", "get", schema, key],
                      capture_output=True, text=True, errors="replace",
                      timeout=1.5, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return (proc.stdout or "").strip()


def _key_names(value):
    """The keysyms of a locate-pointer-key value, as gsettings prints it:
    Mutter stores one string, Muffin a list of them."""
    text = value.strip()
    if text.startswith("@as "):
        text = text[4:].strip()
    try:
        parsed = ast.literal_eval(text)
    except (SyntaxError, ValueError):
        return []
    if isinstance(parsed, str):
        parsed = [parsed]
    if not isinstance(parsed, (list, tuple)):
        return []
    return [str(name).strip() for name in parsed]


def taken_ctrl_key(environ=None, runner=None):
    """("Control_L" or "Control_R", where the option is) when the desktop
    takes that Ctrl key from applications to locate the pointer, else None.

    None also covers every case that cannot be told: a Wayland session, a
    desktop other than Cinnamon or GNOME, no gsettings, a setting that does
    not read back.
    """
    source = os.environ if environ is None else environ
    if _wayland(source):
        return None
    desktop = _desktop(source)
    if desktop is None:
        return None
    if runner is None:
        if not shutil.which("gsettings"):
            return None
        runner = subprocess.run
    _name, (switch_schema, switch_key), (key_schema, key_key), where = desktop
    if _gsettings_get(runner, switch_schema, switch_key) != "true":
        return None
    value = _gsettings_get(runner, key_schema, key_key)
    if value is None:
        return None
    names = _key_names(value)
    # Muffin parses every entry of its list and keeps the last one.
    if names and names[-1] in _KEY_NAMES:
        return names[-1], where
    return None


def handed_on(engine):
    """Whether the engine installed at ``engine`` hands the game a Ctrl key
    the desktop took. False when that cannot be told."""
    if engine is None:
        return False
    match = _REV_RE.fullmatch(engine_arch.installed_rev(engine) or "")
    return bool(match) and int(match[2]) >= _HANDED_ON_SINCE[match[1]]


def ctrl_key_problem(environ=None, runner=None, engine=None):
    """Ready-to-print notice when the desktop keeps a Ctrl key from the game
    run by ``engine``, else None."""
    if handed_on(engine):
        return None
    taken = taken_ctrl_key(environ, runner)
    if taken is None:
        return None
    keysym, where = taken
    key = _KEY_NAMES[keysym]
    return (
        f"{key} shortcuts such as Ctrl+C, Ctrl+V and Ctrl+A will do nothing "
        f"in the game: {where} takes the {key} key, so the game never sees "
        f"it pressed. Use {_OTHER_KEY[keysym]} for them, or turn that option "
        f"off. {SILENCE}")


def summary(environ=None, runner=None, engine=None):
    """One line for the doctor and for problem reports."""
    taken = taken_ctrl_key(environ, runner)
    if taken is not None:
        return (f"{_KEY_NAMES[taken[0]]} taken by the desktop to locate the "
                "pointer" + (", and handed to the game by this engine"
                             if handed_on(engine) else ""))
    source = os.environ if environ is None else environ
    if in_flatpak(source) and _desktop(source) and not _wayland(source):
        return "not checked (the Flatpak cannot read the desktop's settings)"
    return "OK (nothing found)"
