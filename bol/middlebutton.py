"""bol.middlebutton - the KDE option that keeps middle clicks from the game.

Plasma's mouse settings can turn the pointer's movement into scrolling with
the middle button ("Scroll when moving the pointer"; "Hold down middle button
and move mouse to scroll" before Plasma 6.8). libinput then holds the button
back while it is down. A click without movement comes out only once the button
is let go, its press and its release one right after the other
(evdev_button_scroll_button in libinput's evdev.c), and a click with movement
does not come out at all. Most programs act on each of the two events and
notice nothing. Minecraft reads the mouse through GameInput, once a frame, and
only as the buttons are at that moment: by the time it looks, the button is
already up. Pick Block does nothing and the controls screen keeps waiting for
a button, on XWayland, in gamescope and through winewayland alike, while the
mouse's own device shows ordinary presses (#497).

KWin applies the option on Wayland and keeps it per mouse, in the group
[Libinput][vendor][product][name] of kcminputrc. That file and the kernel's
list of input devices are only read, and nothing is changed. A launcher in
Flatpak is not given the desktop's kcminputrc: PLAY says nothing there, and a
problem report that the option was not checked.
"""
# SPDX-License-Identifier: MIT

from __future__ import annotations

import os
import re
from pathlib import Path

from .steamlaunch import in_flatpak

PROC_DEVICES = "/proc/bus/input/devices"

# LIBINPUT_CONFIG_SCROLL_ON_BUTTON_DOWN, and the kernel's code for the middle
# button. KWin writes the button only when it is not the mouse's default one,
# which is the middle button on every mouse that has one.
_ON_BUTTON_DOWN = 4
_BTN_MIDDLE = 0x112

_GROUP = re.compile(r"\[([^\]]*)\]")
_ENTRY = re.compile(r"\s*([^=\[]+?)\s*(?:\[[^\]]*\])*\s*=\s*(.*?)\s*$")
_ESCAPE = re.compile(r"\\(x[0-9a-fA-F]{2}|.)")
_PLAIN = {"s": " ", "t": "\t", "n": "\n", "r": "\r"}

SILENCE = "Silence this notice with BOL_SKIP_MIDDLE_BUTTON_CHECK=1."


def _on_plasma_wayland(environ):
    """Whether KWin is the compositor, which is what applies the option."""
    names = (environ.get("XDG_CURRENT_DESKTOP") or "").lower().split(":")
    session = (environ.get("XDG_SESSION_TYPE") or "").strip().lower()
    return "kde" in (name.strip() for name in names) and (
        session == "wayland" or bool(environ.get("WAYLAND_DISPLAY")))


def _unescape(text):
    """A group name as KConfig meant it: it writes a bracket as \\x5b."""
    def plain(match):
        code = match.group(1)
        if len(code) == 3:
            return chr(int(code[1:], 16))
        return _PLAIN.get(code, code)
    return _ESCAPE.sub(plain, text)


def _read(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _libinput_groups(text):
    """{group path under [Libinput]: {key: value}} of a kcminputrc."""
    groups = {}
    entries = None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            path = [_unescape(name) for name in _GROUP.findall(line)]
            entries = (groups.setdefault(tuple(path[1:]), {})
                       if path[:1] == ["Libinput"] else None)
        elif entries is not None and not line.startswith("#"):
            found = _ENTRY.match(line)
            if found:
                entries[found.group(1)] = found.group(2)
    return groups


def _mice(text):
    """(vendor, product, name) of each pointing device in the kernel's list,
    the ids in decimal as KWin writes them."""
    mice = []
    for block in text.split("\n\n"):
        ids = re.search(r"^I:.*\bVendor=([0-9a-fA-F]+) Product=([0-9a-fA-F]+)",
                        block, re.M)
        name = re.search(r'^N: Name="(.*)"$', block, re.M)
        handlers = re.search(r"^H: Handlers=(.*)$", block, re.M)
        if ids and name and handlers and any(
                re.fullmatch(r"mouse\d+", handler)
                for handler in handlers.group(1).split()):
            mice.append((str(int(ids.group(1), 16)),
                         str(int(ids.group(2), 16)), name.group(1)))
    return mice


def _number(entries, key):
    try:
        return int(entries.get(key, ""))
    except ValueError:
        return None


def held_back(environ=None, config_home=None, proc_devices=PROC_DEVICES):
    """Whether KWin keeps the middle button of a connected mouse to scroll.

    False also covers every case that cannot be told: another desktop, an X11
    session, a kcminputrc that cannot be read. A mouse that is not plugged in
    keeps its group in that file, and does not count.
    """
    source = os.environ if environ is None else environ
    if not _on_plasma_wayland(source):
        return False
    home = config_home or source.get("XDG_CONFIG_HOME") or (
        Path(source.get("HOME") or Path.home()) / ".config")
    groups = _libinput_groups(_read(Path(home) / "kcminputrc"))
    if not groups:
        return False
    for mouse in _mice(_read(proc_devices)):
        entries = groups.get(mouse, {})
        method = _number(entries, "ScrollMethod")
        button = _number(entries, "ScrollButton")
        if (method is not None and method & _ON_BUTTON_DOWN
                and button in (None, _BTN_MIDDLE)):
            return True
    return False


def middle_button_problem(environ=None, config_home=None,
                          proc_devices=PROC_DEVICES):
    """Ready-to-print notice when KDE keeps the middle button from the game,
    else None.

    It ends up in problem reports, which are public, and a Bluetooth mouse can
    carry its owner's name: the mouse is not named.
    """
    if not held_back(environ, config_home, proc_devices):
        return None
    return (
        "The middle mouse button may do nothing in the game: KDE uses it to "
        "scroll, and passes a click on only once the button is let go, too "
        "late for Minecraft to see it pressed. In System Settings \u203a "
        "Mouse, turn off \u201cScroll when moving the pointer\u201d "
        "(\u201cHold down middle button and move mouse to scroll\u201d "
        "before Plasma 6.8), or give Pick Block another key in the game. "
        + SILENCE)


def summary(environ=None, config_home=None, proc_devices=PROC_DEVICES):
    """One line for the doctor and for problem reports."""
    if held_back(environ, config_home, proc_devices):
        return "kept by KDE to scroll with"
    source = os.environ if environ is None else environ
    if in_flatpak(source) and _on_plasma_wayland(source):
        return "not checked (the Flatpak cannot read KDE's mouse settings)"
    return "OK (nothing found)"
