"""bol.opener — open a folder or a link on the player's desktop.

Every "Open", "Folder" and "Show" button of the launcher comes here, and so
do the links it opens outside a changelog. Each of them used to run
``xdg-open`` itself: on a system without it the click raised
FileNotFoundError inside a Qt slot, and nothing told the player.

How a target is opened, in order. This was checked on 2026-12-13 with
PySide6 6.9.3, the Qt that every package ships, on a private X server and
session bus:

1. ``QDesktopServices.openUrl()``. Inside Flatpak, Qt itself hands the
   desktop's OpenURI portal the link (``OpenURI``) or the folder
   (``OpenFile``, as a file descriptor), as flatpak-xdg-utils' ``xdg-open``
   does. Elsewhere Qt runs ``xdg-open`` when it is on PATH. When it is not,
   Qt tries ``$BROWSER`` and a few known browsers for a link. On Wayland it
   also passes an activation token, so the window that opens comes to the
   front.
2. ``xdg-open``, started here. Under the offscreen and minimal platforms Qt
   has no desktop services, and it refuses everything.

Neither of them sees a failure that happens later, in a process of its own:
a Flatpak with no portal on its bus, or an ``xdg-open`` with nothing to hand
the target to. Both report success then.

When nothing takes the target, nothing is raised. ``say`` -- the line the
player is looking at -- gets one sentence in plain words with the path or
the link in it, the log gets a line, and the caller gets False.
"""
# SPDX-License-Identifier: MIT

import os
import re
import shutil
import subprocess

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication

from .i18n import tr
from .log import warn

# A link starts with a scheme and "://"; anything else is a path.
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://")


def is_link(target) -> bool:
    """True for a link ("https://…"), False for a path."""
    if isinstance(target, os.PathLike):
        return False
    return bool(_SCHEME.match(str(target or "")))


def _with_qt(target) -> bool:
    if QGuiApplication.instance() is None:
        return False
    url = (QUrl(str(target)) if is_link(target)
           else QUrl.fromLocalFile(os.fspath(target)))
    return bool(QDesktopServices.openUrl(url))


def _with_xdg_open(target) -> bool:
    command = shutil.which("xdg-open")
    if not command:
        return False
    # A session of its own: xdg-open can run the browser in the foreground,
    # and that browser must not go down with the launcher.
    subprocess.Popen([command, str(target)], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    return True


def unopened_text(target) -> str:
    """What the player reads when nothing could open ``target``, a folder
    or a link."""
    if is_link(target):
        return tr("Nothing on this computer opens links. Install xdg-utils, "
                  "or copy this link into a browser: {link}",
                  link=str(target))
    if not os.path.exists(target):
        return tr("This folder does not exist: {path}", path=str(target))
    return tr("Nothing on this computer opens folders. Install xdg-utils, "
              "or open this folder yourself: {path}", path=str(target))


def open_target(target, say=None) -> bool:
    """Open the folder or the link ``target`` on the desktop; whether
    anything took it.

    Never raises. When nothing could open it, ``say(text)`` gets the
    sentence for the player, with ``target`` in it to copy.
    """
    if not str(target or "").strip():
        return False
    # A folder that is not there opens nothing, and says nothing either:
    # xdg-open and the portal both fail in a process of their own.
    if is_link(target) or os.path.exists(target):
        for attempt in (_with_qt, _with_xdg_open):
            try:
                if attempt(target):
                    return True
            except Exception as exc:  # noqa: BLE001 - a click must not raise
                warn(f"Opening {target} failed: {exc}")
        warn(f"Nothing on this computer opened {target}")
    else:
        warn(f"Not opening {target}: it does not exist")
    if say is not None:
        say(unopened_text(target))
    return False
