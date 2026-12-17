"""What a launcher killed half-way leaves behind, and how it is cleared.

A download or an import writes into a hidden working file or folder, which
it removes when it ends. A launcher killed meanwhile (kill -9, a crash, a
power cut) never gets there, and each interrupted run kept its own: a
catalogue download of hundreds of megabytes, a world being imported.

Whoever writes one holds a lock on it (``hold``) until it is done; the
kernel lets go of it when the process dies, however it dies. ``sweep``
removes the ones nobody holds any more, so another launcher's work in
progress is never touched.
"""
# SPDX-License-Identifier: MIT

import fcntl
import os
import shutil
import time
from pathlib import Path

from . import filelock

# The lock file of a working folder.
LOCK = ".in-use"
# A working file or folder younger than this may not be locked yet.
GRACE = 60
# One with no lock at all (from a launcher without locks, or killed before
# it took one) is nobody's once it is this old.
UNLOCKED_GRACE = 3600


def hold(path):
    """Lock the working file or folder ``path`` for this process; the file
    descriptor to close when done (removing the folder also does)."""
    path = Path(path)
    target = path / LOCK if path.is_dir() else path
    # Where a file system cannot lock it (bol.filelock), a stand-in is held
    # instead, and sweep() looks at the same one.
    fd = os.open(filelock.lock_path(target),
                 os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0), 0o600)
    try:
        filelock.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, target)
    except OSError:
        os.close(fd)
        raise
    return fd


def release(fd):
    """Let go of what hold() returned, once the working file or folder is
    gone: a stand-in for its lock (bol.filelock) goes with it, or every one
    of them would stay behind in $XDG_RUNTIME_DIR."""
    try:
        where = os.readlink(f"/proc/self/fd/{int(fd)}")
    except (OSError, TypeError, ValueError):
        where = None
    if where and filelock.is_stand_in(where):
        try:
            os.unlink(where)
        except OSError:
            pass
    try:
        os.close(fd)
    except (OSError, TypeError):
        pass


def sweep(folder, pattern, now=None):
    """Remove what matches ``pattern`` in ``folder`` and nobody holds.

    Returns the paths removed. Never raises: a leftover that cannot be
    removed now is tried again next time.
    """
    now = time.time() if now is None else now
    removed = []
    try:
        found = list(Path(folder).glob(pattern))
    except OSError:
        return removed
    for path in found:
        try:
            info = path.lstat()
        except OSError:
            continue
        if path.is_symlink() or now - info.st_mtime < GRACE:
            continue
        is_dir = path.is_dir()
        where = filelock.lock_path(path / LOCK if is_dir else path)
        try:
            fd = os.open(where, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except FileNotFoundError:
            if now - info.st_mtime < UNLOCKED_GRACE:
                continue
            fd = None
        except OSError:
            continue
        try:
            if fd is not None:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    continue            # someone is still writing it
            if is_dir:
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
            if not os.path.lexists(path):
                removed.append(path)
                if filelock.is_stand_in(where):
                    where.unlink(missing_ok=True)
        except OSError:
            pass
        finally:
            if fd is not None:
                os.close(fd)
    return removed
