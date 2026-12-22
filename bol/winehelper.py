"""bol.winehelper — the small Windows programs run beside the game.

src/fullscreen-nudge.c and src/desktop-bridge.c talk to the game's window
from inside Wine, which only a program in the same prefix and wineserver can
do. They ship inside the package, are written out to the cache when they
differ from what is there, and run with the engine's own wine.
"""
# SPDX-License-Identifier: MIT

import os
import pkgutil
import tempfile
from pathlib import Path

from . import cachyos, hostarch
from .config import CACHE
from .log import BolError, warn
from .prefix import active_prefix
from .proton import proton_path

# What the proton script puts in front of LD_LIBRARY_PATH before it starts
# wine. ntdll.so needs libunwind.so.8, which the engine carries in the first
# of these and a host need not have: a wine run beside the game without them
# dies on "could not load ntdll.so: libunwind.so.8" (Guix, #324).
_ENGINE_LIBRARY_DIRS = ("x86_64-linux-gnu", "aarch64-linux-gnu",
                        "i386-linux-gnu")


def engine_wine(engine):
    """The wine an engine's proton script itself runs on this computer.

    An ARM64EC engine has Proton ARM64's layout, and its script runs
    files/bin-arm64/wine on an aarch64 host; everything else runs
    files/bin/wine.
    """
    files = Path(engine) / "files"
    arm = files / "bin-arm64" / "wine"
    if hostarch.machine() in ("aarch64", "arm64") and arm.exists():
        return arm
    return files / "bin" / "wine"


def engine_env(engine, env):
    """``env`` with the engine's own libraries first, as the game gets them."""
    libraries = os.pathsep.join(
        str(Path(engine) / "files" / "lib" / name)
        for name in _ENGINE_LIBRARY_DIRS)
    existing = env.get("LD_LIBRARY_PATH", "")
    env["LD_LIBRARY_PATH"] = (libraries + os.pathsep + existing
                              if existing else libraries)
    return env


def extract(name, cache=None):
    """The helper `name` from the package, written to the cache; or None.

    The package of an AppImage is a mount, and the mount can go while the
    launcher started from it still runs: automatic injection then failed on
    "No such file or directory: '/tmp/.mount_…/bol/injector.exe'" (the log
    of #546). The copy an earlier run wrote is used then.
    """
    cache = CACHE if cache is None else Path(cache)
    target = cache / name
    try:
        blob = pkgutil.get_data("bol", name)
    except (OSError, ImportError) as error:
        # ImportError is what the portable's archive says once it is gone.
        try:
            if target.stat().st_size:
                return target
        except OSError:
            pass
        raise BolError(
            f"BedrockOnLinux can no longer read its own files ({error}). "
            "Close the launcher, open it again, and retry.") from error
    if not blob:
        return None
    cache.mkdir(parents=True, exist_ok=True)
    try:
        if target.is_file() and target.read_bytes() == blob:
            return target
    except OSError:
        pass
    fd, staged_name = tempfile.mkstemp(prefix=".helper-", suffix=".tmp",
                                       dir=cache)
    staged = Path(staged_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(blob)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(staged, target)
    finally:
        staged.unlink(missing_ok=True)
    return target


# Whether the reason no helper can run here was said already: the callers ask
# again every few seconds.
_SAID = set()


def command(name):
    """(argv, env) that run helper `name` in the game's prefix, or None."""
    engine = proton_path()
    if not engine:
        return None
    wine = engine_wine(engine)
    if not wine.exists():
        return None
    reason = cachyos.host_problem(engine)
    if reason:
        if reason not in _SAID:
            _SAID.add(reason)
            warn(reason)
        return None
    helper = extract(name)
    if helper is None:
        return None
    env = dict(os.environ, WINEPREFIX=str(active_prefix()), WINEDEBUG="-all")
    return [str(wine), str(helper)], engine_env(engine, env)
