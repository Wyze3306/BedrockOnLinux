"""bol.supervision — a stop signal waits for the game it would orphan.

A launch records a GPU-safety marker before the game starts and clears it
once the game has returned (bol/gpu_safety.py). SIGTERM and SIGHUP used to
keep their default disposition, so whatever stopped the launcher -- the
computer powering off with Minecraft open, a closed terminal, a stopped
systemd scope -- ended it on the spot, before that teardown ran. The game
received the same signal and was gone two seconds later, but the marker
stayed, and the next boot refused PLAY as a "previous boot" GPU incident
until the doctor acknowledged it.

While a session is supervised, those signals are only recorded here. The
launch's wait loop sees the request, keeps waiting a bounded grace for the
game to return, and the normal teardown runs. Then the process ends with the
signal it was sent, as it would have before. With no session, a signal ends
the process at once, as the default disposition did.

Ending the process that way runs no atexit hook, and atexit is where the
last play session's Xbox presence and achievements were waited for: they go
out in the background (bol.presence, bol.gameevents), and a shutdown cut
them off. So the process waits for them first, each until its own deadline,
a few seconds at most.

Everything here is imported at module level, and so is everything the
launch's teardown needs: the AppImage's FUSE server is stopped together with
the launcher, after which nothing can be imported from the mount.
"""
# SPDX-License-Identifier: MIT

import os
import signal
import sys
import threading
import time

# What a shutdown, a stopped scope or a closed terminal sends. SIGINT keeps
# Python's KeyboardInterrupt: Ctrl+C means stop now, and Wine does not exit
# on SIGINT, so waiting for the game there would only stall the terminal.
DEFERRED_SIGNALS = (signal.SIGTERM, signal.SIGHUP)

# How long a stop request waits for the game. The game gets the same SIGTERM
# from systemd at poweroff and was measured gone in two seconds; the user
# manager allows a scope 90 s before SIGKILL, and the idle-prefix check that
# follows the game's return can take up to 10 s more.
STOP_GRACE_S = 20

# The GUI's main thread is held at most this long for the launch thread to
# finish its teardown: the grace, the idle check, and the rest of it.
HOLD_LIMIT_S = STOP_GRACE_S + 25

# What the last play session still sends once a stop signal ends the
# process: each is given what is left of its own few seconds, and all of
# them together never more than this. A shutdown then ends the launcher
# within HOLD_LIMIT_S + FINISH_LIMIT_S = 55 s, inside the 90 s before
# SIGKILL.
FINISH_LIMIT_S = 10

_previous = {}
_state = {"active": False, "signum": None, "since": None, "leaving": False}
_session_over = threading.Event()
_session_over.set()


def install():
    """Defer SIGTERM and SIGHUP while a game is supervised.

    Only the main thread may install signal handlers; anywhere else this
    returns False. A signal that is ignored (``nohup``) or already handled
    by someone else is left alone. Returns whether a handler is in place.
    """
    if threading.current_thread() is not threading.main_thread():
        return False
    for signum in DEFERRED_SIGNALS:
        if signum in _previous:
            continue
        current = signal.getsignal(signum)
        if current is not signal.SIG_DFL:
            continue
        signal.signal(signum, _on_signal)
        _previous[signum] = current
    return bool(_previous)


def _on_signal(signum, _frame):
    # Runs on the main thread between two bytecodes, possibly in the middle
    # of a print: record and return, never block here.
    if _state["leaving"]:
        # Already ending with the first signal, once the last session's
        # posts are out: the SIGHUP a session scope sends right after
        # SIGTERM neither cuts that short nor changes the signal.
        return
    if not _state["active"]:
        _redeliver(signum)
        return
    if _state["signum"] is None:
        # The first request starts the grace. At poweroff a session scope
        # sends SIGHUP right after SIGTERM, and that second signal must
        # neither restart the grace nor cut it short.
        ask_to_stop()
        _state["signum"] = signum


def begin_session():
    """From now until end_session(), a stop signal waits for the game.

    A launch that tries a second time is still in the same session: a stop
    asked for between the two stands.
    """
    _session_over.clear()
    if not _state["active"]:
        _state.update(active=True, signum=None, since=None)


def session_active():
    """Whether a stop signal would wait for a game now."""
    return _state["active"]


def ask_to_stop():
    """Have the session end as a stop signal does, with no signal to end the
    process once it is over. Whether there is a session."""
    if _state["active"] and _state["since"] is None:
        _state["since"] = time.monotonic()
    return _state["active"]


def stop_requested_for(clock=time.monotonic):
    """Seconds since this session was asked to stop, or None."""
    since = _state["since"]
    if since is None:
        return None
    return max(0.0, clock() - since)


def end_session():
    """The session's teardown is done; deliver any stop signal it held.

    On the main thread (the CLI's ``play``) the process ends here. On a
    launch thread, the main thread waiting in hold_until_session_ends() is
    released and ends it.
    """
    _state["active"] = False
    _session_over.set()
    signum = _state["signum"]
    if (signum is not None
            and threading.current_thread() is threading.main_thread()):
        _redeliver(signum)


def hold_until_session_ends(timeout=HOLD_LIMIT_S):
    """For the GUI's main thread: wait out the session, then stop.

    Called from the event loop once a signal has woken it, never from the
    handler. Holding the main thread also keeps Qt from exiting by itself
    when the display server goes down in the same shutdown, which would
    take the launch thread's teardown with it. A no-op unless a stop
    signal is held.
    """
    signum = _state["signum"]
    if signum is None:
        return
    _session_over.wait(timeout)
    _redeliver(signum)


def finish_play_sessions(limit=None):
    """Wait for what the last play session still sends in the background:
    the Xbox presence it takes down and its last achievements, each until
    its own deadline, and all of it for no longer than ``limit`` seconds.

    Only a module a session loaded is asked: one imported now could not be,
    from an AppImage whose mount is going away or a .pyz just replaced.
    """
    until = None if limit is None else time.monotonic() + limit
    for name in ("presence", "gameevents"):
        module = sys.modules.get(f"{__package__}.{name}")
        finish = getattr(module, "_finish_at_exit", None)
        if finish is None:
            continue
        try:
            finish(until=until)
        except Exception:
            pass


def _redeliver(signum):
    """End the process with ``signum``, as the default disposition would,
    once the last play session's posts are out (finish_play_sessions).

    The same signal again ends it at once: its default disposition is back
    before the wait.
    """
    _state["leaving"] = True
    signal.signal(signum, _previous.get(signum, signal.SIG_DFL))
    finish_play_sessions(FINISH_LIMIT_S)
    signal.raise_signal(signum)
    # Only reached if the signal did not end the process.
    os._exit(128 + signum)
