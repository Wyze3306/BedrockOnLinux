"""bol.sessionkeeper — the game session of another Flatpak sandbox.

Each ``flatpak run`` is a sandbox with processes of its own, which no other
sandbox sees. A launcher that was closed or crashed while Minecraft ran left
its sandbox behind: the game's wrapper went on in it, holding the profile's
lock, and so did whatever the game leaves in Wine, which only a launcher
closes (bol.leftovers). The launcher opened next could see none of it. It
refused PLAY because "another setup, repair, or game session is already in
progress", and the 'Force stop Minecraft' it pointed at found nothing to
stop (#580).

Outside a Flatpak a launcher finds such a session in /proc and settles it
(:func:`bol.prefix.profile_session_problem`, :mod:`bol.playguard`). So in a
Flatpak every game gets this small process beside it, in its own sandbox and
for as long as its wrapper lasts. It closes what the game leaves behind when
no launcher is there to, and answers on a socket in the profile's folder,
which every sandbox of the app sees: a launcher that cannot see who holds its
profile asks it to do there what it would have done itself.
"""
# SPDX-License-Identifier: MIT

import json
import os
import socket
import subprocess
import sys
import threading
import time
from functools import partial
from pathlib import Path

from . import instances
from .launcherwindow import socket_address
from .log import info, warn
from .xdg_migration import is_flatpak

SOCKET_NAME = ".game-session.sock"

# What the keeper is asked, and how long its answer can take. "play" may wait
# for a game that is still starting to show its window, then stop it
# (bol.playguard); the other two stop a prefix's processes at most.
ANSWER_WAIT_S = {"play": 180.0, "settle": 30.0, "stop": 30.0}
# How long the wrapper's locks take to be let go once its session is over.
RELEASE_WAIT_S = 10.0

# Run with -I, on the module path of the launcher that starts it: the .pyz,
# the AppImage's or the Flatpak's folders, whichever it runs from.
_PROGRAM = ("import json, sys\n"
            "sys.path[:] = json.loads(sys.argv.pop(1))\n"
            "from bol.sessionkeeper import main\n"
            "main(sys.argv[1:])\n")

# Whether this process is a keeper, which has nobody else to ask.
_KEEPING = False


def _data():
    from .prefix import DATA
    return Path(DATA)


# --- beside the game ---------------------------------------------------------

def start(wrapper, prefix, flatpak=None, popen=subprocess.Popen):
    """Start the keeper of the game whose wrapper process is ``wrapper``.

    Only in a Flatpak, and never a reason for the game not to run.
    """
    if not (is_flatpak() if flatpak is None else flatpak):
        return None
    path = json.dumps([entry or os.getcwd() for entry in sys.path])
    # A WINEPREFIX exported around the launcher would make this one of the
    # processes 'Force stop Minecraft' ends.
    env = {name: value for name, value in os.environ.items()
           if name != "WINEPREFIX"}
    try:
        # A session of its own, so that a terminal closed on the launcher
        # does not take it along. It inherits none of the profile's locks.
        keeper = popen([sys.executable, "-I", "-c", _PROGRAM, path,
                        str(wrapper.pid), str(prefix)],
                       env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       start_new_session=True)
    except OSError as exc:
        warn("Another BedrockOnLinux window will not be able to see this "
             f"game: its session could not be watched ({exc}).")
        return None
    threading.Thread(target=keeper.wait, name="bol-session-keeper",
                     daemon=True).start()
    return keeper


class _Socket:
    """The keeper's end of the profile's socket."""

    def __init__(self, path):
        self.path = Path(path)
        # Left by a keeper that was killed: this one's game holds the
        # profile, so no other can be running.
        self.path.unlink(missing_ok=True)
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            with socket_address(self.path) as address:
                self.server.bind(address)
            os.chmod(self.path, 0o600)
            self.server.listen(4)
            self.server.settimeout(1.0)
            self._made = os.stat(self.path).st_ino
        except OSError:
            self.server.close()
            raise

    def close(self):
        self.server.close()
        try:
            # The next game may have put its own there already.
            if os.stat(self.path).st_ino == self._made:
                self.path.unlink()
        except OSError:
            pass


def _do(verb, operation):
    """What a launcher that sees this session does about it."""
    from . import playguard, prefix
    if verb == "stop":
        prefix.kill_wine()
        return {"stopped": True}
    # The launcher window of this profile may be the one that is asking.
    problem = partial(prefix.profile_session_problem,
                      show_window=lambda: None)
    if verb != "play":
        return {"problem": problem(operation)}
    try:
        return {"problem": playguard.play_problem(operation, problem=problem)}
    except playguard.AlreadyRunning as exc:
        return {"forward": str(exc)}


def _read_line(conn):
    line = b""
    while b"\n" not in line and len(line) < 65_536:
        chunk = conn.recv(4096)
        if not chunk:
            break
        line += chunk
    return line.split(b"\n", 1)[0]


def _answer(conn, do=_do):
    conn.settimeout(5.0)
    request = json.loads(_read_line(conn))
    verb = request["ask"]
    if verb not in ANSWER_WAIT_S:
        return
    reply = do(verb, str(request.get("for") or "start Minecraft"))
    conn.sendall(json.dumps(reply).encode() + b"\n")


def _wrapper_runs(pid, started, proc=Path("/proc")):
    """Whether the game's wrapper is still that process, and not one that
    has ended and is only waited for."""
    if not instances._same_process(pid, started):
        return False
    try:
        stat = (Path(proc) / str(pid) / "stat").read_text(errors="replace")
    except OSError:
        return False
    return stat.rpartition(")")[2].split()[:1] != ["Z"]


def keep(alive, reaper, listener=None, answer=_answer, sleep=time.sleep):
    """Watch over a session until ``alive()`` says its wrapper has gone."""
    while alive():
        try:
            reaper.tick()
        except Exception:  # noqa: BLE001 - as while the launcher waits
            pass
        if listener is None:
            sleep(1.0)
            continue
        try:
            conn, _ = listener.server.accept()
        except TimeoutError:
            continue
        except OSError:
            sleep(1.0)
            continue
        with conn:
            try:
                answer(conn)
            except Exception:  # noqa: BLE001 - the next one is answered
                continue


def main(argv):
    """The keeper process: the wrapper's PID, then the prefix it runs in."""
    global _KEEPING
    _KEEPING = True
    from .leftovers import LeftoverReaper
    wrapper = int(argv[0])
    started = instances._process_start(wrapper)
    try:
        listener = _Socket(_data() / SOCKET_NAME)
    except OSError:
        # Nobody can ask, but what the game leaves is closed all the same.
        listener = None
    try:
        keep(lambda: _wrapper_runs(wrapper, started),
             LeftoverReaper(Path(argv[1])), listener)
    finally:
        if listener is not None:
            listener.close()


# --- from another sandbox ----------------------------------------------------

def ask(verb, operation="", data=None, timeout=None):
    """Have the session that holds this profile in another sandbox settled.

    None when no keeper is there. Otherwise its answer: {"problem": text or
    None}, {"forward": text} when the game's window was brought to the
    front, {"stopped": True}, or {} when it had none to give.
    """
    if _KEEPING:
        return None
    path = (_data() if data is None else Path(data)) / SOCKET_NAME
    if not path.exists():
        return None
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(5.0)
    try:
        try:
            with socket_address(path) as address:
                client.connect(address)
        except OSError:
            return None
        info("This profile's game session runs in another Flatpak sandbox: "
             "asking there about it …")
        client.settimeout(ANSWER_WAIT_S[verb] if timeout is None else timeout)
        try:
            client.sendall(json.dumps({"ask": verb, "for": operation})
                           .encode() + b"\n")
            reply = json.loads(_read_line(client))
        except (OSError, ValueError):
            return {}
        return reply if isinstance(reply, dict) else {}
    finally:
        client.close()


def settle(operation, busy, verb="settle", asked=None, sleep=time.sleep,
           clock=time.monotonic, wait=RELEASE_WAIT_S):
    """Settle the session of another sandbox that holds this profile.

    Returns ("free", None) once it is over, ("refused", why) when it cannot
    be ended, ("forward", what) when its game's window was brought to the
    front, or None when nobody there answered for it. ``busy()`` says
    whether the profile is still held.
    """
    reply = (asked or ask)(verb, operation)
    if reply is None:
        return None
    if reply.get("forward"):
        return ("forward", str(reply["forward"]))
    if reply.get("problem"):
        return ("refused", str(reply["problem"]))
    deadline = clock() + max(0.0, wait)
    while busy():
        if clock() >= deadline:
            return None
        sleep(0.25)
    info("That session is over, so this can go ahead.")
    return ("free", None)
