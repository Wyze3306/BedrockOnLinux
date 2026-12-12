"""bol.crashdump — where a crashed game stopped.

When a Windows program crashes under Wine, Wine starts the debugger the
prefix's AeDebug key names. The engine's default, ``winedbg --auto``, prints
the faulting module and a backtrace -- into a console of its own: Minecraft
is a GUI program and has no console, so winedbg allocates one, and what it
prints reaches no log. #444, #449 and #462 all came with "Unhandled page
fault ... at address 00006FFF...84C2" and nothing to say which of the
game's two hundred libraries that address was in, nor did #483's engine log,
recorded with diagnostics on.

``winedbg --minidump`` attaches the same way and writes a minidump instead.
The launcher names that file in the AeDebug key before each launch, reads it
once the game has closed, and keeps what a report needs as crash.txt beside
the game log: the exception, the module and offset it happened at, what
the faulting thread's stack points into, and the modules loaded. The dump
itself is deleted: thread stacks hold whatever the game was working on, the
account's tokens included.
"""
# SPDX-License-Identifier: MIT

import bisect
import mmap
import os
import struct
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath
from typing import List, Optional, Tuple

from .wine_registry import reg_sz

AEDEBUG_KEY = r"Software\Microsoft\Windows NT\CurrentVersion\AeDebug"
DUMP_NAME = "bedrockonlinux-crash.dmp"
# Forward slashes: winedbg hands the name to its own command parser, which
# reads "\t" -- the start of "\temp" -- as a tab. Wine takes either
# separator in a Windows path. kernelbase fills the two %ld with the
# crashed process and the event it waits on (dlls/kernelbase/debug.c).
DEBUGGER = f"winedbg --minidump C:/windows/temp/{DUMP_NAME} %ld %ld"
RECORD_NAME = "crash.txt"

# Minidump streams (minidumpapiset.h); 0xfff0 is where Wine's dbghelp puts
# the Linux libraries of the process, in the module-list layout.
_THREAD_LIST = 3
_MODULE_LIST = 4
_EXCEPTION = 6
_HOST_MODULE_LIST = 0xFFF0

# AMD64 CONTEXT offsets.
_CONTEXT_RSP = 0x98
_CONTEXT_RIP = 0xF8

_ACCESS_VIOLATION = 0xC0000005
_ACCESS = {0: "reading", 1: "writing", 8: "executing"}
_EXCEPTIONS = {
    _ACCESS_VIOLATION: "a memory access violation",
    0xC0000006: "a page that could not be read in",
    0xC000001D: "an illegal instruction",
    0xC0000096: "a privileged instruction",
    0xC0000094: "an integer division by zero",
    0xC0000095: "an integer overflow",
    0xC00000FD: "a stack overflow",
    0xC0000374: "a heap corruption",
    0xC0000409: "a fail-fast exit",
    0xC0000420: "an assertion failure",
    0x80000003: "a breakpoint",
    0xE06D7363: "an uncaught C++ exception",
}

# What a module is, for a player deciding where to report: the engine is
# BedrockOnLinux's to fix, Minecraft's own code is Mojang's.
_COMPONENTS = (
    (("d3d12.dll", "d3d12core.dll"),
     "vkd3d-proton, the engine's Direct3D 12 layer"),
    (("dxgi.dll", "d3d11.dll", "d3d10core.dll", "d3d9.dll"),
     "DXVK, the engine's DXGI and Direct3D 11 layer"),
    (("winevulkan.dll", "vulkan-1.dll"),
     "Wine's bridge to the system's Vulkan driver"),
    (("ntdll.dll", "kernelbase.dll", "kernel32.dll", "win32u.dll",
      "user32.dll", "gdi32.dll", "combase.dll"),
     "Wine itself, part of the engine"),
    (("xgameruntime.dll",),
     "the engine's Gaming Runtime (WineGDK)"),
    (("gameinput.dll", "gameinputredist.dll"),
     "GameInput, the controller runtime"),
)

# Most of what a report reads: the frames nearest the fault.
_STACK_ENTRIES = 16
_STACK_WINDOW = 64 * 1024


@dataclass(frozen=True)
class Module:
    name: str
    base: int
    size: int


@dataclass
class Crash:
    code: int
    address: int
    thread: int
    access: Optional[str] = None
    target: Optional[int] = None
    modules: List[Module] = field(default_factory=list)
    libraries: List[str] = field(default_factory=list)
    stack: List[Tuple[Module, int]] = field(default_factory=list)

    def module_at(self, address):
        """(module, offset) holding ``address``, or (None, None)."""
        return _module_at(self.modules, address)


def debugger_registry():
    """The AeDebug values that make a crash write the launcher's dump."""
    return [reg_sz(AEDEBUG_KEY, "Debugger", DEBUGGER),
            reg_sz(AEDEBUG_KEY, "Auto", "1")]


def dump_path(prefix):
    """Where the dump lands: C:\\windows\\temp of ``prefix``."""
    return Path(prefix) / "drive_c" / "windows" / "temp" / DUMP_NAME


def prepare(prefix):
    """Before a launch: no dump left from an earlier crash, and a folder for
    this one's (winedbg does not create it) in a prefix that has booted."""
    path = dump_path(prefix)
    try:
        path.unlink(missing_ok=True)
        if path.parent.parent.is_dir():
            path.parent.mkdir(exist_ok=True)
    except OSError:
        pass


def rotate(logs):
    """A new game log starts: this launch's record is not written yet, and
    the last one's goes with the last game log, as crash.txt.prev."""
    logs = Path(logs)
    record = logs / RECORD_NAME
    previous = logs / (RECORD_NAME + ".prev")
    try:
        if record.is_file():
            os.replace(record, previous)
        else:
            # The launch before did not crash: minecraft.log.prev is its log,
            # and no record may sit beside it as if it were.
            previous.unlink(missing_ok=True)
    except OSError:
        pass


def collect(prefix, logs, since):
    """After the game: turn this session's dump into crash.txt.

    Returns the record's path, or None when the game wrote no dump. A dump
    older than ``since`` is another session's and is only removed. One that
    cannot be read raises ValueError and stays where it is, in the prefix,
    for whoever looks into why; the next launch removes it.
    """
    path = dump_path(prefix)
    try:
        if path.stat().st_mtime < since:
            path.unlink(missing_ok=True)
            return None
    except OSError:
        return None
    crash = read(path)
    if crash is None:
        raise ValueError(f"{DUMP_NAME} holds no crash that can be read")
    record = Path(logs) / RECORD_NAME
    try:
        record.parent.mkdir(parents=True, exist_ok=True)
        record.write_text(describe(crash), encoding="utf-8")
    except OSError:
        return None
    try:
        path.unlink()
    except OSError:
        pass
    return record


def reading(logs):
    """The record's first paragraph, as one diagnosis line, or None."""
    try:
        text = (Path(logs) / RECORD_NAME).read_text(encoding="utf-8",
                                                    errors="replace")
    except OSError:
        return None
    first = text.strip().split("\n\n", 1)[0]
    line = " ".join(first.split())
    return line or None


# ----------------------------------------------------------------------
# Reading a minidump
# ----------------------------------------------------------------------

def read(path):
    """The crash a minidump records, or None for a file that is not one or
    that holds no exception."""
    try:
        with open(path, "rb") as handle:
            with mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as data:
                return _parse(data)
    except (OSError, ValueError, struct.error):
        return None


def _u32(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def _u64(data, offset):
    return struct.unpack_from("<Q", data, offset)[0]


def _streams(data):
    signature, _version, count, directory = struct.unpack_from(
        "<4sIII", data, 0)
    if signature != b"MDMP" or count > 4096:
        raise ValueError("not a minidump")
    streams = {}
    for index in range(count):
        kind, size, rva = struct.unpack_from(
            "<III", data, directory + 12 * index)
        # Wine pads the directory with unused (type 0) entries.
        if kind and kind not in streams:
            streams[kind] = (rva, size)
    return streams


def _string(data, rva):
    length = _u32(data, rva)
    if length > 4096 or rva + 4 + length > len(data):
        raise ValueError("bad string")
    # Wine counts the terminating NUL in the length; Windows does not.
    return bytes(data[rva + 4:rva + 4 + length]).decode(
        "utf-16-le", "replace").rstrip("\x00")


def _basename(name):
    return PureWindowsPath(name.replace("/", "\\")).name or name


def _modules(data, location):
    if location is None:
        return []
    rva, _size = location
    count = _u32(data, rva)
    if count > 8192:
        raise ValueError("bad module list")
    modules = []
    for index in range(count):
        entry = rva + 4 + 108 * index
        base = _u64(data, entry)
        size = _u32(data, entry + 8)
        name = _basename(_string(data, _u32(data, entry + 20)))
        modules.append(Module(name, base, size))
    return sorted(modules, key=lambda module: module.base)


def _module_at(modules, address):
    bases = [module.base for module in modules]
    index = bisect.bisect_right(bases, address) - 1
    if index >= 0:
        module = modules[index]
        if address < module.base + module.size:
            return module, address - module.base
    return None, None


def _thread_stack(data, location, thread):
    """(start, bytes) of ``thread``'s stack as the dump keeps it."""
    if location is None:
        return None
    rva, _size = location
    count = _u32(data, rva)
    if count > 65536:
        raise ValueError("bad thread list")
    for index in range(count):
        entry = rva + 4 + 48 * index
        if _u32(data, entry) != thread:
            continue
        start = _u64(data, entry + 24)
        size = _u32(data, entry + 32)
        memory = _u32(data, entry + 36)
        if not size or not memory or memory + size > len(data):
            return None
        return start, bytes(data[memory:memory + size])
    return None


def _stack_entries(modules, stack, rsp):
    """Pointers into a module on the stack, from the faulting frame up.

    Return addresses among them say who called whom, which a fault inside
    one of Wine's or the engine's libraries needs: the caller is often the
    game. Pointers to a module's data look the same here, so this is a
    reading, not a backtrace.
    """
    if stack is None or not rsp:
        return []
    start, memory = stack
    first = max(0, rsp - start) & ~7
    last = min(len(memory), first + _STACK_WINDOW)
    entries = []
    seen = set()
    for offset in range(first, last - 7, 8):
        value = struct.unpack_from("<Q", memory, offset)[0]
        module, delta = _module_at(modules, value)
        if module is None or (module.name, delta) in seen:
            continue
        seen.add((module.name, delta))
        entries.append((module, delta))
        if len(entries) >= _STACK_ENTRIES:
            break
    return entries


def _parse(data):
    streams = _streams(data)
    exception = streams.get(_EXCEPTION)
    if exception is None:
        return None
    rva, _size = exception
    thread = _u32(data, rva)
    code = _u32(data, rva + 8)
    address = _u64(data, rva + 24)
    parameters = min(_u32(data, rva + 32), 15)
    information = [_u64(data, rva + 40 + 8 * i) for i in range(parameters)]
    context_size = _u32(data, rva + 160)
    context = _u32(data, rva + 164)
    rsp = rip = 0
    if context_size >= _CONTEXT_RIP + 8 and context + context_size <= len(data):
        rsp = _u64(data, context + _CONTEXT_RSP)
        rip = _u64(data, context + _CONTEXT_RIP)
    crash = Crash(code=code, address=address or rip, thread=thread)
    if code == _ACCESS_VIOLATION and len(information) >= 2:
        crash.access = _ACCESS.get(information[0], "accessing")
        crash.target = information[1]
    crash.modules = _modules(data, streams.get(_MODULE_LIST))
    crash.libraries = sorted({module.name for module in _modules(
        data, streams.get(_HOST_MODULE_LIST))}, key=str.lower)
    crash.stack = _stack_entries(
        crash.modules, _thread_stack(data, streams.get(_THREAD_LIST), thread),
        rsp)
    return crash


# ----------------------------------------------------------------------
# The record
# ----------------------------------------------------------------------

def _what(code):
    known = _EXCEPTIONS.get(code)
    if known is None:
        return f"exception 0x{code:08x}"
    return f"{known} (exception 0x{code:08x})"


def _component(module):
    name = module.name.lower()
    if name.endswith(".exe"):
        return "the game's own code"
    for names, component in _COMPONENTS:
        if name in names:
            return component
    return None


def headline(crash):
    """What the record says first, and a diagnosis says of the crash."""
    module, offset = crash.module_at(crash.address)
    if module is None:
        where = f"at 0x{crash.address:x}, in no module the game had loaded"
    else:
        where = f"in {module.name} at +0x{offset:x}"
        component = _component(module)
        if component:
            where += f" ({component})"
    line = f"Minecraft stopped on {_what(crash.code)} {where}"
    if crash.access and crash.target is not None:
        line += f", {crash.access} address 0x{crash.target:x}"
    return (line + ". crash.txt in the logs folder records where; attach it "
            "to a bug report.")


def describe(crash):
    """crash.txt: the headline, then what a developer reads it with."""
    lines = [headline(crash), ""]
    lines.append(f"Thread: 0x{crash.thread:x}")
    lines.append(f"Address: 0x{crash.address:x}")
    if crash.stack:
        lines += ["", "Pointers into modules on the faulting thread's stack, "
                      "nearest first (return addresses among them):"]
        lines += [f"  {module.name}+0x{offset:x}"
                  for module, offset in crash.stack]
    if crash.modules:
        lines += ["", "Windows modules (base, size, name):"]
        lines += [f"  0x{module.base:x} 0x{module.size:x} {module.name}"
                  for module in crash.modules]
    if crash.libraries:
        lines += ["", "Linux libraries:"]
        lines += [f"  {name}" for name in crash.libraries]
    return "\n".join(lines) + "\n"
