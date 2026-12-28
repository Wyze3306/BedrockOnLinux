"""bol.playguard — PLAY with Minecraft already running for this profile.

One profile plays one game: its prefix, its account and its lock are that
game's. PLAY used to be refused while one ran, with the PID of a launcher
the player often had no window for -- its window had closed when the game
started, as "Close the launcher when Minecraft starts" asks -- and, on a
machine short of memory, a game that never got as far as a window on
screen (#453). The player has nothing to act on in either case.

So PLAY looks at the game first. A game with a window on the desktop has
that window brought to the front, which is what PLAY was pressed for. A
game with none -- stuck while starting, or one whose window was lost -- is
given the time a start can take, then stopped, and PLAY goes on.

A start with no launcher window may still be getting the game ready. PLAY
goes along with that one (:mod:`bol.windowless`).
"""
# SPDX-License-Identifier: MIT

import time
from pathlib import Path

from . import instances, prefix, sessionkeeper, windowless
from .log import info, warn

# How long after it started a game may still be without a window. Minecraft
# makes its window early, but a machine that is swapping can take a minute
# before the game gets that far, and the container umu starts it in a few
# seconds more.
START_GRACE_S = 120.0

# How long a game's launcher takes to finish its session once the game is
# stopped: the updater the game left, the GPU marker, the locks.
RELEASE_WAIT_S = 30.0


class AlreadyRunning(Exception):
    """PLAY found the game running, and brought its window forward.

    Not a BolError: nothing failed, and there is nothing to report.
    """


def _duration(seconds):
    seconds = int(seconds)
    if seconds < 120:
        return f"{seconds} s"
    return f"{seconds // 60} min"


def profile_games(home=None):
    """This profile's running games, as their sessions recorded them."""
    return instances.for_home(Path(prefix.DATA if home is None else home))


def bring_forward(game):
    """Show and raise one game's windows; how many it has on the desktop."""
    if not game.can_hide:
        return 0
    shown = 0
    if game.hidden:
        # A game started hidden keeps its window off the desktop until it
        # is shown, and PLAY is asking to see it.
        try:
            shown = instances.set_hidden(game, False)
            info(f"Minecraft ({game.id}) was running hidden: shown.")
        except Exception:  # noqa: BLE001 - raising it below still helps
            pass
    # The window manager may not have put it back on screen yet.
    return instances.bring_forward(game) or shown


def stop_game(game):
    instances.close_instance(game, force=True)


def settle_running_game(path, games=None, bring=None, stop=None,
                        lock_busy=None, sleep=time.sleep,
                        clock=time.monotonic, grace=START_GRACE_S,
                        release_wait=RELEASE_WAIT_S):
    """Bring this profile's running game forward, or end it.

    Raises :class:`AlreadyRunning` once its window is in front. Returns
    True once a game with no window was stopped (or ended by itself), so
    the profile's lock can be had again; False when nothing can be told
    about its window -- a Wayland or gamescope window, which no other
    program can see -- and the game is left alone.
    """
    bring = bring or bring_forward
    stop = stop or stop_game
    lock_busy = lock_busy or prefix._lock_busy
    games = profile_games() if games is None else list(games)
    visible = [game for game in games if game.can_hide]
    if not visible:
        return False
    told = False
    while True:
        for game in visible:
            if bring(game):
                message = ("Minecraft is already running for this profile: "
                           "brought its window to the front.")
                info(message)
                raise AlreadyRunning(message)
        age = min(game.uptime() for game in visible)
        if age >= grace:
            break
        if not told:
            told = True
            info(f"Minecraft started {_duration(age)} ago for this profile "
                 "and has no window yet: waiting for it …")
        sleep(1.0)
        if not lock_busy(path):
            return True
    for game in visible:
        try:
            stop(game)
        except Exception as exc:  # noqa: BLE001 - say it, and go on
            warn(f"Could not stop Minecraft ({game.id}): {exc}")
    warn(f"Minecraft had been running for {_duration(age)} with no window "
         "on the desktop (stuck while starting, or its window was lost), "
         "so there was nothing to bring forward: stopped it, to start it "
         "again.")
    deadline = clock() + max(0.0, release_wait)
    while lock_busy(path) and clock() < deadline:
        sleep(0.25)
    return True


def go_along(path=None, follow=None):
    """Go along with a start of this profile's game that is under way with
    no launcher window, if there is one (#597).

    Raises :class:`AlreadyRunning` once its game is up, which is what this
    start was for too. Returns once it is over, for the caller to start the
    game, or when whoever holds the profile is no such start.
    """
    path = Path(path) if path is not None else prefix.DATA / ".launch.lock"
    while prefix._lock_busy(path):
        followed = (follow or windowless.follow)(path)
        if followed == windowless.GAME:
            message = ("Minecraft has started: it was already being started "
                       "for this profile.")
            info(message)
            raise AlreadyRunning(message)
        if followed != windowless.OVER:
            return


def play_problem(operation="start Minecraft", path=None, holder=None,
                 running=None, settle=None, problem=None, elsewhere=None,
                 follow=None):
    """Why PLAY cannot start now, or None when it can.

    :func:`bol.prefix.profile_session_problem`, with this profile's own
    running game settled first (:func:`settle_running_game`). Raises
    :class:`AlreadyRunning` when that game's window was brought forward.
    A game in another Flatpak sandbox is settled there, by the keeper beside
    it (:mod:`bol.sessionkeeper`), and a start still under way with no window
    is gone along with (:func:`go_along`).
    """
    path = Path(path) if path is not None else prefix.DATA / ".launch.lock"
    problem = problem or prefix.profile_session_problem
    if not prefix._lock_busy(path):
        return None
    try:
        go_along(path, follow)
        if not prefix._lock_busy(path):
            return None
        kind, _pids, _prefixes = (holder or prefix.profile_lock_holder)(path)
        if kind in ("launcher", "game") and \
                (running or prefix._game_running_in_prefixes)():
            (settle or settle_running_game)(path)
        elif kind == "unknown":
            settled = (elsewhere or sessionkeeper.settle)(
                operation, lambda: prefix._lock_busy(path), verb="play")
            if settled is not None:
                outcome, text = settled
                if outcome == "forward":
                    raise AlreadyRunning(text)
                return text
    except AlreadyRunning:
        raise
    except Exception as exc:  # noqa: BLE001 - the plain answer still comes
        warn(f"Could not look at the Minecraft already running ({exc}).")
    return problem(operation, path=path)
