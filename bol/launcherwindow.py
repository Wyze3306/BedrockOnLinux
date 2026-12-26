"""bol.launcherwindow — one launcher window per profile.

Opening the launcher while it is already open for the same profile started
a second launcher process. The two then shared the profile's lock: the one
the player was looking at refused PLAY because the other was installing or
playing, and said so with a PID the player had no window for. In a Flatpak
it could not even say that much -- every ``flatpak run`` is a sandbox with
processes of its own, invisible to the other -- and PLAY was refused as
"another setup, repair, or game session is already in progress" with
nothing else on screen (#440). A launcher whose window closed when the game
started ("Close the launcher when Minecraft starts") is still the process
watching that game, and opening the launcher again met the same refusal
(#453).

So the first launcher window of a profile listens on a socket in the
profile's own folder, which every sandbox of the app sees, and a second
start asks it to show its window instead of opening another one. A launcher
that does not answer is no reason to show nothing: the second start then
opens its window as before.
"""
# SPDX-License-Identifier: MIT

import fcntl
import os
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import filelock
from .log import info, warn

LOCK_NAME = ".launcher-window.lock"
SOCKET_NAME = ".launcher-window.sock"

# How long a second start waits for the window already open to answer.
ANSWER_TIMEOUT_S = 5.0
# How long it waits for a launcher that is quitting (an update's restart, a
# profile switch) to let go, before opening its own window.
HANDOVER_WAIT_S = 10.0
# AF_UNIX paths are at most this long on Linux, the terminating NUL included.
_SUN_PATH_MAX = 108

_ANSWER_SHOWN = b"shown"
_ANSWER_CLOSING = b"closing"

# The window this process holds for its profile, once it holds one: a
# launcher never asks itself to show its own window.
_OWNED = []


def _data():
    from .config import DATA
    return Path(DATA)


@contextmanager
def socket_address(path):
    """What to give bind() or connect() for a socket at ``path``.

    The path itself, or, when that is longer than AF_UNIX takes, the same
    file through a descriptor on its folder. A profile's folder in a Flatpak
    (~/.var/app/io.github.wyze3306.BedrockOnLinux/data/bedrock-on-linux/
    profiles/<name>) leaves no room for the name of a socket.
    """
    path = Path(path)
    address = os.fsencode(path)
    if len(address) < _SUN_PATH_MAX:
        yield address
        return
    folder = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield os.fsencode(f"/proc/self/fd/{folder}/{path.name}")
    finally:
        os.close(folder)


class Window:
    """This process's claim on its profile's launcher window."""

    def __init__(self, fd=None, server=None, path=None):
        self._fd = fd
        self._server = server
        self._path = path
        self._closing = False
        self._thread = None
        self._on_show = None

    @property
    def owned(self):
        return self._fd is not None

    def serve(self, on_show):
        """Answer later starts of the launcher, from a thread of its own.

        ``on_show(start)`` is called on that thread for each one, with the
        shortcut it was opened for ("" for none); it must only queue the
        work for the window's own thread.
        """
        self._on_show = on_show
        if self._server is None or self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._accept, name="bol-launcher-window", daemon=True)
        self._thread.start()

    def _accept(self):
        # Until close() closes the socket: a launcher on its way out still
        # answers that it is, so the next one waits for it, not for a reply.
        while True:
            try:
                conn, _ = self._server.accept()
            except OSError:
                return
            with conn:
                try:
                    self._answer(conn)
                except OSError:
                    continue

    def _answer(self, conn):
        conn.settimeout(2.0)
        request = b""
        while b"\n" not in request and len(request) < 4096:
            chunk = conn.recv(4096)
            if not chunk:
                break
            request += chunk
        words = request.split(b"\n", 1)[0].decode("utf-8", "replace")
        verb, _, start = words.strip().partition(" ")
        if verb != "show":
            return
        if self._closing or self._on_show is None:
            conn.sendall(_ANSWER_CLOSING + b"\n")
            return
        self._on_show(start.strip())
        conn.sendall(_ANSWER_SHOWN + b"\n")

    def close(self):
        """Let the next start of the launcher open the window itself."""
        self._closing = True
        if self in _OWNED:
            _OWNED.remove(self)
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
            try:
                if self._path is not None:
                    self._path.unlink()
            except OSError:
                pass
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None


def _take(data):
    """The profile's window lock and socket, or None when another launcher
    holds them."""
    data.mkdir(parents=True, exist_ok=True)
    fd = os.open(filelock.lock_path(data / LOCK_NAME),
                 os.O_CREAT | os.O_RDWR, 0o600)
    try:
        filelock.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, data / LOCK_NAME)
    except BlockingIOError:
        os.close(fd)
        return None
    except OSError:
        os.close(fd)
        raise
    path = data / SOCKET_NAME
    server = None
    try:
        # Whoever made it let go of the lock, so it is a leftover.
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        path = None
    if path is not None:
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            with socket_address(path) as address:
                server.bind(address)
            os.chmod(path, 0o600)
            server.listen(4)
        except OSError:
            server.close()
            server, path = None, None
    window = Window(fd, server, path)
    _OWNED.append(window)
    return window


def ask_to_show(data=None, start="", timeout=ANSWER_TIMEOUT_S):
    """Ask the launcher window open for this profile to come forward.

    Returns "shown", "closing" when that launcher is on its way out, or
    None when no launcher window answered.
    """
    if _OWNED:
        return None
    path = (_data() if data is None else Path(data)) / SOCKET_NAME
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(timeout)
    try:
        with socket_address(path) as address:
            client.connect(address)
        client.sendall(f"show {start}".strip().encode() + b"\n")
        answer = b""
        while b"\n" not in answer and len(answer) < 64:
            chunk = client.recv(64)
            if not chunk:
                break
            answer += chunk
    except OSError:
        return None
    finally:
        client.close()
    answer = answer.split(b"\n", 1)[0].strip()
    if answer == _ANSWER_SHOWN:
        return "shown"
    if answer == _ANSWER_CLOSING:
        return "closing"
    return None


def claim(start="", data=None, wait=HANDOVER_WAIT_S, sleep=time.sleep,
          clock=time.monotonic, ask=None):
    """Take this profile's launcher window, or hand over to the one open.

    Returns a :class:`Window` to keep for as long as the window is open, or
    None when the launcher already open for this profile was asked to show
    itself, and this process has nothing left to do.
    """
    data = _data() if data is None else Path(data)
    ask = ask or ask_to_show
    try:
        window = _take(data)
    except OSError as exc:
        warn(f"Could not check for a launcher window already open ({exc}); "
             "opening this one.")
        return Window()
    if window is not None:
        return window
    deadline = clock() + max(0.0, wait)
    answer = None
    while True:
        answer = ask(data, start)
        if answer == "shown":
            info("BedrockOnLinux is already open for this profile: showing "
                 "that window instead of opening another one.")
            return None
        try:
            window = _take(data)
        except OSError:
            window = None
        if window is not None:
            return window
        if clock() >= deadline:
            break
        sleep(0.25)
    warn("A BedrockOnLinux window is already open for this profile but "
         "does not answer"
         + (" (it is closing)" if answer == "closing" else "")
         + "; opening this one anyway.")
    return Window()
