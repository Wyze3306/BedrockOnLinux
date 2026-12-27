"""bol.hwcaps — system libraries built for a newer processor than this one (#561).

A distribution may install some libraries twice: the ones every x86-64
processor runs, and beside them, under ``glibc-hwcaps/x86-64-v3``, builds for
those with AVX2. The system's own loader picks by processor. Solus does that
for the C library itself.

pressure-vessel, which builds the Steam Linux Runtime container, takes the
system's C library into it when that is the newer one, and does not look at
the processor: it takes the first the loader's cache lists, which is the v3
build (ValveSoftware/steam-for-linux#10556). On an older processor nothing
starts in the container then, Wine included:

    /usr/lib/pressure-vessel/overrides/lib/x86_64-linux-gnu/libc.so.6: CPU
    ISA level is lower than required

It searches LD_LIBRARY_PATH before that cache, as the loader does, and hands
none of it on into the container. So the folder with the ordinary builds goes
there -- only on a system where the container cannot start without it.
"""
# SPDX-License-Identifier: MIT

import os
import re
from pathlib import Path

# Where distributions keep their 64-bit C library, with the glibc-hwcaps
# folder beside it.
LIBRARY_DIRS = ("/usr/lib64", "/usr/lib/x86_64-linux-gnu", "/usr/lib",
                "/lib64", "/lib/x86_64-linux-gnu")
LIBC = "libc.so.6"

# The instructions each level adds (psABI), as /proc/cpuinfo calls them.
# LZCNT is "abm" there, and SSE3 "pni".
_V2 = frozenset(("cx16", "lahf_lm", "popcnt", "pni", "sse4_1", "sse4_2",
                 "ssse3"))
_V3 = _V2 | {"abm", "avx", "avx2", "bmi1", "bmi2", "f16c", "fma", "movbe",
             "xsave"}
_V4 = _V3 | {"avx512f", "avx512bw", "avx512cd", "avx512dq", "avx512vl"}
LEVELS = {"x86-64-v2": _V2, "x86-64-v3": _V3, "x86-64-v4": _V4}

_REFUSED = re.compile(
    r"pressure-vessel/overrides/\S+: CPU ISA level is lower than required")


def processor_flags(cpuinfo="/proc/cpuinfo"):
    """What every processor here can do; empty when the system does not
    say."""
    try:
        text = Path(cpuinfo).read_text(encoding="ascii", errors="replace")
    except OSError:
        return frozenset()
    found = [set(line.partition(":")[2].split())
             for line in text.splitlines()
             if line.partition(":")[0].strip() == "flags"]
    return frozenset(set.intersection(*found)) if found else frozenset()


def ordinary_library_dirs(dirs=LIBRARY_DIRS, cpuinfo="/proc/cpuinfo"):
    """The library folders that also hold a C library this processor cannot
    run; none on nearly every system."""
    flags = processor_flags(cpuinfo)
    if not flags:
        return []
    found, seen = [], set()
    for name in dirs:
        folder = Path(name)
        try:
            if not (folder / LIBC).exists() or not any(
                    (folder / "glibc-hwcaps" / level / LIBC).exists()
                    for level, needed in LEVELS.items()
                    if not needed <= flags):
                continue
            real = folder.resolve()
        except OSError:
            continue
        if real not in seen:
            seen.add(real)
            found.append(str(folder))
    return found


def configure(env, dirs=LIBRARY_DIRS, cpuinfo="/proc/cpuinfo"):
    """Have the container built from ``env`` take the C library this
    processor runs. Folders already named there stay first."""
    folders = env.get("LD_LIBRARY_PATH", "").split(os.pathsep)
    folders = [folder for folder in folders if folder]
    added = [folder for folder in ordinary_library_dirs(dirs, cpuinfo)
             if folder not in folders]
    if added:
        env["LD_LIBRARY_PATH"] = os.pathsep.join(folders + added)
    return env


def problem(log_text):
    """A sentence naming the wrong C library behind a container that did not
    start, or ""."""
    if not _REFUSED.search(log_text or ""):
        return ""
    return (
        "The container Wine runs in was given this system's C library for "
        "newer processors (glibc-hwcaps), which this one cannot run. On "
        "Solus, leave those builds out with: echo STEAM_HACK_IGNORE_HWCAPS=1 "
        "| sudo tee -a /etc/environment, restart the computer, run sudo "
        "ldconfig -X, then click PLAY again.")
