"""Stable process lock shared by managed-engine updates and DLL activation."""
# SPDX-License-Identifier: MIT

import fcntl
from contextlib import contextmanager
from pathlib import Path

from . import filelock


@contextmanager
def managed_engine_lock(proton_dir):
    """Serialize mutations using a lock outside the replaceable engine tree."""
    root = Path(proton_dir)
    root.mkdir(parents=True, exist_ok=True)
    path = root / ".bol-engine.lock"
    with filelock.lock_path(path).open("a+b") as lock:
        filelock.flock(lock.fileno(), fcntl.LOCK_EX, path)
        try:
            yield
        finally:
            filelock.flock(lock.fileno(), fcntl.LOCK_UN, path)
