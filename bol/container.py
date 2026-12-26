"""bol.container — why the Steam Linux Runtime container did not start.

Wine and the game run in a container that pressure-vessel builds with
bubblewrap. When the system does not let it, nothing of Wine ever runs: the
first start ends with a bare status, and PLAY, on a prefix that was ready,
with "Game closed (exit 1)". The log holds bubblewrap's own line, which this
turns into what the player can do. The same reading serves both.
"""
# SPDX-License-Identifier: MIT

import re

from . import hwcaps, userns
from .xdg_migration import is_flatpak

# A Flatpak application cannot make a container itself: pressure-vessel asks
# Flatpak for one, and hands it the runtime's folder as an open file. The
# system's bubblewrap then looks for that folder by the path it has inside
# the application, on the system's side, and stops when it is not there
# (#567; containers/bubblewrap#835). Which program is at fault depends on the
# system: Ubuntu 26.04 shipped, and took back, a bubblewrap that did not work
# with Flatpak (Launchpad 2167621).
_FOLDER_NOT_FOUND = re.compile(
    r"bwrap: Can't find source path /proc/self/fd/\d+")


def _flatpak_problem(log_text, flatpak=None):
    if not _FOLDER_NOT_FOUND.search(log_text or ""):
        return ""
    if not (is_flatpak() if flatpak is None else flatpak):
        return ""
    return (
        "This system's Flatpak could not start the container Wine runs in: "
        "its bubblewrap did not find the folder it was handed. Reinstalling "
        "the game does not change that. Install the system's updates and "
        "restart the computer, then click PLAY again. If it stays the same, "
        "use the launcher's AppImage, .deb or .rpm instead: they start that "
        "container without Flatpak.")


def problem(log_text, flatpak=None):
    """A sentence naming what kept the container from starting, or ""."""
    return (userns.problem(log_text) or hwcaps.problem(log_text)
            or _flatpak_problem(log_text, flatpak))


def launch_problem(game_log):
    """The same for the launch ``game_log`` is the log of. What stops the
    container is among its first lines: nothing of the game follows."""
    try:
        with open(game_log, "rb") as stream:
            head = stream.read(64 << 10)
    except OSError:
        return ""
    return problem(head.decode("utf-8", "replace"))
