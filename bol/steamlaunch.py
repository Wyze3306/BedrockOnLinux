"""bol.steamlaunch — PLAY a game's Steam copy through Steam (#467).

Minecraft Dungeons, Minecraft Dungeons II and Minecraft Legends are sold on
Steam as well as in the Microsoft Store. A player who owns the Steam copy
picks Steam in the list beside PLAY for that game, and PLAY then hands Steam a
steam://rungameid/<App ID> link instead of downloading the Store's package
and asking Microsoft for a licence. Steam installs the game, runs it with
its own Proton and keeps it up to date; a game not in the player's Steam
library gets Steam's store page instead.

The launcher only opens the link. Inside Flatpak, xdg-open is
flatpak-xdg-utils', which hands the link to the desktop's OpenURI portal;
the portal asks which application should open it when nothing does.
Elsewhere xdg-mime is asked first whether anything opens steam:// links, so
a desktop without Steam gets a sentence saying so instead of silence. When
nothing is registered for them but a `steam` command is there -- a Steam
unpacked by hand, a bare window manager with no MIME associations -- Steam's
own command is handed the link instead, which it passes to a Steam already
running or starts Steam with.

What the launcher no longer does for such a game: it does not see the game
run, so it has no KILL button for it, no "closed" status, no Discord or Xbox
presence of its own, and none of its engine, graphics or input settings
apply. The Steam row of that list says so.
"""
# SPDX-License-Identifier: MIT

import os
import shutil
import subprocess

from .log import BolError

# Steam's App IDs (store.steampowered.com/app/<id>), read from Steam's own
# store API on 2026-12-13.
APP_IDS = {
    "dungeons": 1672970,
    "dungeons2": 1912410,
    "legends": 1928870,
}
# In settings.json: {"dungeons": true} for each game PLAY hands to Steam.
SETTING = "steam_launch"
# What opens steam:// links, in the shared MIME database.
SCHEME_TYPE = "x-scheme-handler/steam"


class SteamMissing(BolError):
    """Nothing on this desktop opens steam:// links."""


def _key(edition_id):
    return str(edition_id or "").strip().lower()


def app_id(edition_id):
    """Steam's App ID for ``edition_id``; None for a game Steam does not sell."""
    return APP_IDS.get(_key(edition_id))


def enabled(settings, edition_id):
    """Whether PLAY hands ``edition_id`` to Steam."""
    chosen = (settings or {}).get(SETTING)
    return (app_id(edition_id) is not None and isinstance(chosen, dict)
            and chosen.get(_key(edition_id)) is True)


def set_enabled(settings, edition_id, on):
    """Turn launching through Steam on or off for ``edition_id``."""
    key = _key(edition_id)
    if app_id(key) is None:
        raise ValueError(f"Steam does not sell '{edition_id}'")
    chosen = settings.get(SETTING)
    chosen = dict(chosen) if isinstance(chosen, dict) else {}
    if on:
        chosen[key] = True
    else:
        chosen.pop(key, None)
    settings[SETTING] = chosen


def link(edition_id):
    """The link that asks Steam to start ``edition_id``."""
    number = app_id(edition_id)
    if number is None:
        raise ValueError(f"Steam does not sell '{edition_id}'")
    return f"steam://rungameid/{number}"


def in_flatpak(environ=None, info_file="/.flatpak-info"):
    """Whether this launcher runs inside Flatpak's sandbox."""
    environ = os.environ if environ is None else environ
    return bool(environ.get("FLATPAK_ID")) or os.path.exists(info_file)


def steam_handler(run=subprocess.run, which=shutil.which):
    """What opens steam:// links on this desktop: its desktop entry, "" when
    nothing does, None when that cannot be asked (no xdg-mime)."""
    tool = which("xdg-mime")
    if not tool:
        return None
    try:
        answer = run([tool, "query", "default", SCHEME_TYPE],
                     capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if answer.returncode != 0:
        return None
    return (answer.stdout or "").strip()


def open_game(edition_id, environ=None, handler=steam_handler,
              which=shutil.which, popen=subprocess.Popen):
    """Ask Steam to start ``edition_id``; returns the link it was handed.

    Raises SteamMissing when this desktop has nothing that opens steam://
    links, BolError when the link could not be handed over at all.
    """
    uri = link(edition_id)
    command = None
    # Inside Flatpak the portal answers for the host, and only after the
    # link is handed over: nothing in the sandbox can ask beforehand.
    if not in_flatpak(environ) and handler() == "":
        steam = which("steam")
        if not steam:
            raise SteamMissing(
                "Steam is not installed, or nothing on this computer opens "
                "steam:// links. Install Steam, or pick \"Microsoft Store\" "
                "beside PLAY in the launcher to play the Microsoft Store "
                "copy.")
        # Nothing opens the link for xdg-open, but Steam itself takes it.
        command = [steam, uri]
    if command is None:
        opener = which("xdg-open")
        if not opener:
            raise BolError(f"{uri} could not be opened: xdg-open is missing.")
        command = [opener, uri]
    try:
        popen(command, stdin=subprocess.DEVNULL,
              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
              start_new_session=True)
    except OSError as exc:
        raise BolError(f"{uri} could not be opened: {exc}") from exc
    return uri
