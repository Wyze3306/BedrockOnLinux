"""bol.windowless — a start of the game with no launcher window.

"Play without the launcher" in the app menu, a shortcut that starts the game
only and `play` in a terminal get Minecraft ready for up to a minute, or for
as long as a download takes, with nothing on screen. A player who saw nothing
happen opened the launcher and pressed PLAY, which was refused: "another
BedrockOnLinux window or command (PID 8489: bedrock-on-linux play) is
installing, updating or repairing Minecraft … end it with 'kill 8489' in a
terminal" (#597). That command was starting the very game PLAY was pressed
for.

So such a start answers on a socket in the profile's folder for as long as it
holds the profile, and the PLAY that finds the profile held goes along with
it: it shows what that start does, ends once its game is up, and starts the
game itself if the other one gives up. KILL stops the start it goes along
with, and one that has hung is ended for it. The folder is seen by every
Flatpak sandbox of the app, which see no other's processes.
"""
# SPDX-License-Identifier: MIT

import json
import os
import signal
import socket
import threading
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path

from . import log, supervision
from .launcherwindow import socket_address
from .log import BolError, Cancelled, info, warn
from .sessionkeeper import _read_line, _Socket

SOCKET_NAME = ".game-start.sock"

# How often the start under way is looked at, and how long it has to answer.
LOOK_EVERY_S = 1.0
ANSWER_WAIT_S = 5.0
# How long it may go without answering: a computer short of memory can leave
# a program without a turn for a while.
SILENT_LIMIT_S = 60.0
# How long nothing of it may have run, not one thread nor a program it
# started, before it is taken for hung. A download, Wine at work or a program
# that waits with a time limit runs every few seconds at least.
STUCK_AFTER_S = 300.0
# How long the profile may be held with nobody answering, once that start has
# answered: it lets go of it, and takes it again, between two of its steps.
GONE_LIMIT_S = 5.0
# How long a start asked to stop has before it is killed: what a shutdown
# gives a supervised game and the end of its session.
STOP_LIMIT_S = supervision.HOLD_LIMIT_S

# What follow() found: the profile is free, or the game is up.
OVER = "over"
GAME = "game"

STOPPED = "The start of Minecraft was stopped."


class _Said:
    """The last lines this process logged, numbered."""

    def __init__(self, keep=50):
        self._lines = deque(maxlen=keep)
        self._count = 0
        self._lock = threading.Lock()

    def add(self, line):
        # Its errors are its own to show: the launcher that goes along with
        # it then starts the game itself, and has the last word.
        if line.startswith("xx"):
            return
        with self._lock:
            self._count += 1
            self._lines.append((self._count, line))

    def since(self, seen):
        with self._lock:
            return ([line for number, line in self._lines if number > seen],
                    self._count)


_SAID = _Said()
_STARTING = False
_ASKED_TO_STOP = threading.Event()
# Whether this start is putting away what it did under the lock.
_LEAVING = False


# --- the start with no window ------------------------------------------------

@contextmanager
def start():
    """Around a command that starts the game with no launcher window. Ends
    the process, once all is put back, when a PLAY had this start stopped."""
    global _STARTING
    before = _STARTING, log._LOG_SINK
    handler = signal.signal(signal.SIGUSR1, _stop_here)
    _STARTING, log._LOG_SINK = True, _SAID.add
    try:
        yield
    except Cancelled as exc:
        # This start, or the one it went along with.
        info(str(exc))
        raise SystemExit(128 + signal.SIGTERM) from None
    except Exception:
        # What stopping it broke is no failure to report.
        if _ASKED_TO_STOP.is_set():
            raise SystemExit(128 + signal.SIGTERM) from None
        raise
    finally:
        _STARTING, log._LOG_SINK = before
        signal.signal(signal.SIGUSR1, handler)


@contextmanager
def putting_back():
    """Around what a start does last, that puts back what it changed. It
    holds the profile for that too, and one that was asked to stop is not
    refused it as it is its next step."""
    global _STARTING
    before, _STARTING = _STARTING, False
    try:
        yield
    finally:
        _STARTING = before


@contextmanager
def answering(folder):
    """Answer for this process while it holds the profile of ``folder``, if
    it is a start with no window. Only the holder of the profile's lock comes
    here, so a socket already there is a leftover."""
    global _LEAVING
    listener = None
    if _STARTING:
        if _ASKED_TO_STOP.is_set():
            raise Cancelled(STOPPED)
        try:
            listener = _Socket(Path(folder) / SOCKET_NAME)
        except OSError:
            # No socket can be made there: PLAY is refused, as it was.
            pass
    if listener is None:
        yield
        return
    _LEAVING, over = False, threading.Event()
    threading.Thread(target=_serve, args=(listener, over), daemon=True,
                     name="bol-windowless-start").start()
    try:
        yield
    finally:
        _LEAVING = True
        if _ASKED_TO_STOP.is_set():
            _end_what_it_started()
            # Another start may be going along with this one too, and must
            # not take its place: it hears of it at its next look.
            time.sleep(2 * LOOK_EVERY_S)
        over.set()
        listener.close()


def _serve(listener, over):
    while not over.is_set():
        try:
            conn, _ = listener.server.accept()
        except TimeoutError:
            continue
        except OSError:
            return
        with conn:
            try:
                verb = _answer(conn)
            except Exception:  # noqa: BLE001 - the next one is answered
                continue
        if verb == "stop" and not _ASKED_TO_STOP.is_set():
            _ASKED_TO_STOP.set()
            signal.pthread_kill(threading.main_thread().ident, signal.SIGUSR1)
            killer = threading.Timer(STOP_LIMIT_S, _kill_this_start)
            killer.daemon = True
            killer.start()


def _answer(conn):
    from . import prefix
    conn.settimeout(ANSWER_WAIT_S)
    request = json.loads(_read_line(conn))
    verb = request.get("ask")
    reply = {}
    if verb == "look":
        said, seen = _SAID.since(int(request.get("seen") or 0))
        reply = {"who": prefix._launcher_description(os.getpid()),
                 "game": prefix._game_running_in_prefixes(),
                 "ran": times_run(_at_work(), but=threading.get_native_id()),
                 "stopped": _ASKED_TO_STOP.is_set(),
                 "said": said, "seen": seen}
    try:
        conn.sendall(json.dumps(reply).encode() + b"\n")
    except OSError:
        pass        # gone, with what it asked still to be done
    return verb


def _at_work():
    """The processes that show, by running, that this start gets somewhere.
    Once the game's wrapper is started, this process and a Flatpak's session
    keeper look at it every second, whatever becomes of it: what counts then
    is what runs in the prefix. A Flatpak's Wine is nobody's child here."""
    from . import prefix
    there = {pid for pfx in prefix._session_prefixes()
             for pid in prefix.prefix_processes(pfx)}
    if not supervision.session_active():
        there.update(_family(os.getpid()))
    return there


def _family(pid, proc=Path("/proc")):
    """``pid`` and every process it started that is still there."""
    from .prefix import _parent
    children = {}
    try:
        others = [int(entry) for entry in os.listdir(proc) if entry.isdigit()]
    except OSError:
        others = []
    for other in others:
        children.setdefault(_parent(other, proc), []).append(other)
    family, left = [], [pid]
    while left:
        family.append(left.pop())
        left += children.pop(family[-1], [])
    return family


def times_run(pids, but=None, proc=Path("/proc")):
    """How many times the processor was given to the processes ``pids``,
    thread ``but`` left out; None where the kernel does not say."""
    total, told = 0, False
    for member in pids:
        try:
            threads = os.listdir(Path(proc) / str(member) / "task")
        except OSError:
            continue        # it has just ended
        for thread in threads:
            if thread == str(but):
                continue
            try:
                total += int((Path(proc) / str(member) / "task" / thread
                              / "schedstat").read_text().split()[2])
            except (OSError, ValueError, IndexError):
                continue
            told = True
    return total if told else None


def _signal(pids, signum):
    for pid in pids:
        try:
            os.kill(pid, signum)
        except OSError:
            pass


def _stop_here(_signum, _frame):
    """This start is asked to stop. On the main thread, wherever it is, so
    that what it was doing is put back on the way out: a shortcut gives the
    profile its own build back, a supervised game's GPU safety record is
    cleared."""
    if supervision.ask_to_stop():
        _end_what_it_started()
    elif not _LEAVING:      # or its next step does not begin (answering())
        raise Cancelled(STOPPED)


def _end_what_it_started():
    """End the programs of this start, Wine's own services included, while it
    still holds the profile: nobody else starts anything there, and in a
    Flatpak nobody else sees them."""
    from . import prefix
    mine = os.getpid()
    _signal([pid for pid in _family(mine) if pid != mine], signal.SIGTERM)
    for pfx in prefix._session_prefixes():
        try:
            prefix.stop_prefix_procs(pfx)
        except BolError as exc:
            warn(str(exc))


def _kill_this_start():
    mine = os.getpid()
    _signal([pid for pid in _family(mine) if pid != mine] + [mine],
            signal.SIGKILL)


# --- the PLAY that finds it --------------------------------------------------

def ask(verb, folder, seen=0, timeout=ANSWER_WAIT_S):
    """What the start under way in ``folder`` answers: None when there is
    none, {} when it is there and says nothing."""
    path = Path(folder) / SOCKET_NAME
    if not path.exists():
        return None
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(timeout)
        try:
            with socket_address(path) as address:
                client.connect(address)
        except (TimeoutError, BlockingIOError):
            return {}       # there, with more to answer than it can
        except OSError:
            return None
        try:
            client.sendall(json.dumps({"ask": verb, "seen": seen}).encode()
                           + b"\n")
            reply = json.loads(_read_line(client))
        except (OSError, ValueError):
            return {}
    return reply if isinstance(reply, dict) else {}


def _until_free(path, busy, sleep, clock, wait):
    """Whether the profile's lock is let go within ``wait`` seconds, for
    longer than a start takes between its setup and its launch."""
    deadline = clock() + wait
    while True:
        if not busy(path):
            sleep(0.5)
            if not busy(path):
                return True
        if clock() >= deadline:
            return False
        sleep(0.25)


def _stop(path, asked, busy, sleep, clock):
    """End the start that holds the profile. Whether the profile is free."""
    from . import prefix
    deadline = clock() + STOP_LIMIT_S + 15
    while True:
        asked("stop", path.parent)
        if _until_free(path, busy, sleep, clock, ANSWER_WAIT_S):
            break
        if clock() >= deadline:
            return False
    try:
        # What a start that had to be killed left in Wine: the next one
        # refuses a prefix with something in it. Nobody else is starting
        # there while this holds the lock.
        with prefix.prefix_operation_lock("stop Minecraft"):
            for pfx in prefix._session_prefixes():
                prefix.stop_prefix_procs(pfx)
    except BolError:
        pass
    return True


def follow(path, asked=None, busy=None, pause=None, sleep=time.sleep,
           clock=time.monotonic):
    """Go along with the start that holds the profile lock at ``path``.

    OVER once the profile is free, for the caller to start the game itself;
    GAME once the game that start was preparing is up; None when no start
    with no window answers for the profile, which has other answers. Raises
    Cancelled when the player stops it, and stops that start with it, or when
    another PLAY did.
    """
    from . import prefix
    from .util import _pause
    path = Path(path)
    asked, busy, pause = asked or ask, busy or prefix._lock_busy, \
        pause or _pause
    followed, seen, ran = False, 0, None
    answered = moved = clock()
    while True:
        reply = asked("look", path.parent, seen)
        if reply is None and not followed:
            return None
        now = clock()
        if reply:
            answered = now
            if reply.get("stopped"):
                if followed:
                    raise Cancelled(STOPPED)
                # PLAY came after the stop: this one is for when it is over.
                pause(LOOK_EVERY_S)
                if not busy(path):
                    return OVER
                continue
            if reply.get("game"):
                return GAME if followed else None
            if not followed:
                followed = True
                who = str(reply.get("who") or "a command")
                info(f"Already starting Minecraft for this profile, with no "
                     f"launcher window ({who}): going along with it …")
            for line in reply.get("said") or ():
                tag, _, said = str(line).partition(" ")
                log._emit(tag, said)
            seen = reply.get("seen") or seen
            if ran is None or reply.get("ran") != ran:
                ran, moved = reply.get("ran"), now
            elif now - moved >= STUCK_AFTER_S:
                warn("That start of Minecraft hung: nothing of it has run "
                     f"for {STUCK_AFTER_S / 60:.0f} minutes. Stopping it, to "
                     "start the game again …")
                return OVER if _stop(path, asked, busy, sleep, clock) \
                    else None
        elif now - answered >= (GONE_LIMIT_S if reply is None
                                else SILENT_LIMIT_S):
            return None
        try:
            pause(LOOK_EVERY_S)
        except Cancelled:
            if _stop(path, asked, busy, sleep, clock):
                raise Cancelled(STOPPED) from None
            raise Cancelled(
                "The start of Minecraft that was already under way could not "
                "be stopped: it goes on without this window.") from None
        if not busy(path) and _until_free(path, busy, sleep, clock, 0):
            return OVER
