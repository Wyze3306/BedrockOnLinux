"""bol.filelock — lock files on a file system that cannot lock them (#502).

Every lock the launcher takes is flock() on a file of its own beside what it
guards: this profile's session (.launch.lock), the shared game files
(.shared-assets.lock), the settings, the accounts. A folder a Flatpak reaches
through the document portal -- one the player picked in a file chooser, to
keep the launcher's data or its games on another drive -- lives on the
portal's FUSE file system, and that answers flock() with ENOSYS. PLAY took
the profile's lock first, so "[Errno 38] Function not implemented" was all it
ever said. The portal passes POSIX record locks through, but it takes them
itself, as its own process, so every launcher is granted the same lock: a
lock taken there protects nothing.

So a lock file whose folder cannot be locked is kept where locks work:
``$XDG_RUNTIME_DIR``, which every sandbox of the app shares at the same path,
under a name made from the path it stands for. Every process that asks for
the same lock file gets the same stand-in, and everything that reads a lock
file -- who holds it, whether it is busy -- goes through :func:`lock_path`
as the lock itself does. A lock that still cannot be had there is gone on
without (:func:`flock`): no lock is better than no PLAY.
"""
# SPDX-License-Identifier: MIT

import errno
import fcntl
import hashlib
import os
import tempfile
import threading
from pathlib import Path

from .log import info, warn

# What flock() says on a file system that cannot lock at all -- as opposed
# to a lock someone else holds (EWOULDBLOCK), or a descriptor that is not
# one (EBADF).
NO_FLOCK = frozenset({errno.ENOSYS, errno.EOPNOTSUPP, errno.ENOLCK,
                      getattr(errno, "ENOTSUP", errno.EOPNOTSUPP)})

STAND_IN_DIR = "bedrock-on-linux-locks"

_GUARD = threading.Lock()
# Whether flock() works in a folder, by its real path.
_CAN_LOCK = {}
# What was said already: once per folder, once per lock file.
_SAID = set()


def stand_in_dir(environ=None):
    """Where lock files go whose own folder cannot be locked."""
    environ = os.environ if environ is None else environ
    runtime = (environ.get("XDG_RUNTIME_DIR") or "").strip()
    if runtime and os.path.isdir(runtime):
        return Path(runtime) / STAND_IN_DIR
    return Path(tempfile.gettempdir()) / f"{STAND_IN_DIR}-{os.getuid()}"


def _probe(directory):
    """Whether flock() works in ``directory``, from a file made to find out.

    A folder no file can be made in says nothing: the caller's own open
    then says why it cannot have its lock file there either.
    """
    try:
        fd, name = tempfile.mkstemp(prefix=".bol-lock-probe-",
                                    dir=directory)
    except OSError:
        return True
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            return exc.errno not in NO_FLOCK
        return True
    finally:
        os.close(fd)
        try:
            os.unlink(name)
        except OSError:
            pass


def can_lock(directory, probe=None):
    """Whether lock files in ``directory`` can be locked where they are.

    Found out once per folder and process: a handful of folders hold the
    launcher's locks, and the answer is the file system's.
    """
    try:
        folder = os.path.realpath(directory)
        if not os.path.isdir(folder):
            return True
    except (OSError, ValueError):
        return True
    with _GUARD:
        known = _CAN_LOCK.get(folder)
    if known is None:
        known = (probe or _probe)(folder)
        with _GUARD:
            _CAN_LOCK[folder] = known
    return known


def stand_in(path, environ=None):
    """The file that stands in for the lock file ``path``."""
    path = Path(path)
    try:
        folder = os.path.realpath(path.parent)
    except (OSError, ValueError):
        folder = os.path.abspath(path.parent)
    real = os.path.join(folder, path.name)
    digest = hashlib.sha256(os.fsencode(real)).hexdigest()[:24]
    return stand_in_dir(environ) / f"{digest}{path.name or '.lock'}"


def is_stand_in(path, environ=None):
    """Whether ``path`` is a stand-in for a lock file (:func:`stand_in`)."""
    try:
        return Path(path).parent == stand_in_dir(environ)
    except (TypeError, ValueError):
        return False


def lock_path(path, environ=None, probe=None):
    """Where the lock file ``path`` is opened, locked and looked for.

    ``path`` itself wherever flock() works; on a file system where it does
    not, the stand-in for it (:func:`stand_in`). Asked again of a stand-in,
    the stand-in.
    """
    path = Path(path)
    if can_lock(path.parent, probe=probe):
        return path
    target = stand_in(path, environ)
    try:
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as exc:
        _say_once(("no stand-in", str(target.parent)), warn,
                  f"{path.parent} is on a file system that cannot lock "
                  f"files, and {target.parent} could not be made to keep "
                  f"its locks in ({exc}).")
        return path
    _say_once(("stand-in", str(path.parent)), info,
              f"{path.parent} is on a file system that cannot lock files "
              "(a folder chosen through the Flatpak file chooser, or a "
              f"network drive): its locks are kept in {target.parent}.")
    return target


def flock(fd, operation, path=None):
    """fcntl.flock(), going on without the lock on a file system that has
    none (the stand-in could not be had either). ``path`` names the lock
    in what is said about it."""
    try:
        fcntl.flock(fd, operation)
    except OSError as exc:
        if exc.errno not in NO_FLOCK:
            raise
        if operation & fcntl.LOCK_UN:
            return
        where = str(path) if path is not None else f"descriptor {fd}"
        _say_once(("unlocked", where), warn,
                  f"Could not lock {where}: its file system cannot lock "
                  f"files ({exc.strerror}). Going on without the lock, so "
                  "two launchers using these files at the same time could "
                  "get in each other's way.")


def _say_once(key, say, message):
    with _GUARD:
        if key in _SAID:
            return
        _SAID.add(key)
    say(message)


def _forget():
    """For tests: what was learnt and said about file systems."""
    with _GUARD:
        _CAN_LOCK.clear()
        _SAID.clear()
