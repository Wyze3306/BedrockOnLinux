"""Where a crashed game stopped, from the minidump its crash wrote.

#444, #449 and #462 came with "Unhandled page fault ... at address
00006FFF...84C2" and nothing naming the module: Wine's default debugger
prints that into a console no log keeps. The prefix now asks winedbg for a
minidump instead, and the launcher keeps what it says as crash.txt.
"""
# SPDX-License-Identifier: MIT

import os
import struct
import tempfile
import time
import unittest
from pathlib import Path

from bol import crashdump

EXE = ("Z:\\home\\player\\.local\\share\\bedrock-on-linux\\content"
       "\\Minecraft.Windows.exe", 0x140000000, 0x149C6000)
D3D12CORE = ("C:\\windows\\system32\\d3d12core.dll", 0x6FFFFC910000, 0x1F0000)
NTDLL = ("C:\\windows\\system32\\ntdll.dll", 0x6FFFFFF30000, 0x60000)
LIBRARIES = ("/usr/lib/x86_64-linux-gnu/libvulkan_intel.so",
             "/usr/lib/x86_64-linux-gnu/libc.so.6")

STACK_START = 0x7FFE0000
FAULT_RSP = STACK_START + 0x100


def _stack(words):
    """A thread stack holding ``words`` (offset: value)."""
    memory = bytearray(0x400)
    for offset, value in words.items():
        struct.pack_into("<Q", memory, offset, value)
    return bytes(memory)


# The faulting thread's stack: a pointer into ntdll below the fault's stack
# pointer (a frame already gone), then, from the stack pointer up, a value
# that points nowhere, a return address into the game, a pointer into the
# faulting library, and the same game address again.
CRASH_STACK = _stack({
    0x80: NTDLL[1] + 0x1000,
    0x100: 0x12345,
    0x108: EXE[1] + 0x2F3A1C,
    0x110: D3D12CORE[1] + 0x1234,
    0x118: EXE[1] + 0x2F3A1C,
})


def minidump(code=0xC0000005, address=D3D12CORE[1] + 0x84C2,
             parameters=(0, 0x20), thread=0x24,
             modules=(EXE, D3D12CORE, NTDLL), libraries=LIBRARIES,
             stack=CRASH_STACK, exception=True):
    """A minidump laid out the way Wine's dbghelp writes one.

    Streams in its order (dlls/dbghelp/minidump.c), the directory padded
    with unused entries to a multiple of four, module names counted with
    their terminating NUL.
    """
    data = bytearray()

    def put(blob):
        rva = len(data)
        data.extend(blob)
        while len(data) % 4:
            data.append(0)
        return rva

    def module_list(entries):
        names = [put(struct.pack("<I", (len(name) + 1) * 2)
                     + (name + "\x00").encode("utf-16-le"))
                 for name, _base, _size in entries]
        blob = struct.pack("<I", len(entries))
        for (name, base, size), name_rva in zip(entries, names):
            blob += struct.pack("<QIIII", base, size, 0, 0, name_rva)
            blob += bytes(108 - 24)
        return blob

    streams = []
    count = 5 + (1 if exception else 0)
    padded = (count + 3) & ~3
    put(bytes(32 + 12 * padded))

    stack_rva = put(stack)
    other_rva = put(_stack({0x10: NTDLL[1] + 0x2000}))
    threads = struct.pack("<I", 2)
    threads += struct.pack("<IIIIQQIIII", thread, 0, 0, 0, 0x7FFDE000,
                           STACK_START, len(stack), stack_rva, 0, 0)
    threads += struct.pack("<IIIIQQIIII", 0x30, 0, 0, 0, 0x7FFDD000,
                           STACK_START - 0x100000, 0x400, other_rva, 0, 0)
    streams.append((7, put(bytes(56))))          # SystemInfoStream
    streams.append((3, put(threads)))            # ThreadListStream
    streams.append((4, put(module_list(modules))))
    streams.append((0xFFF0, put(module_list(
        [(name, 0x7F0000000000 + 0x100000 * i, 0x1000)
         for i, name in enumerate(libraries)]))))
    streams.append((15, put(bytes(24))))         # MiscInfoStream
    if exception:
        context = bytearray(0x4D0)
        struct.pack_into("<Q", context, 0x98, FAULT_RSP)
        struct.pack_into("<Q", context, 0xF8, address)
        context_rva = put(bytes(context))
        record = struct.pack("<IIIIQQII", thread, 0, code, 1, 0, address,
                             len(parameters), 0)
        record += b"".join(struct.pack("<Q", p) for p in parameters)
        record += bytes(8 * (15 - len(parameters)))
        record += struct.pack("<II", len(context), context_rva)
        streams.append((6, put(record)))

    struct.pack_into("<4sIIIIIQ", data, 0, b"MDMP", 0xA793, padded, 32, 0,
                     0, 0)
    for index, (kind, rva) in enumerate(streams):
        struct.pack_into("<III", data, 32 + 12 * index, kind, 0, rva)
    return bytes(data)


def read(**kwargs):
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "crash.dmp"
        path.write_bytes(minidump(**kwargs))
        return crashdump.read(path)


class ReadingTests(unittest.TestCase):
    def test_the_faulting_library_and_offset_are_named(self):
        crash = read()
        module, offset = crash.module_at(crash.address)
        self.assertEqual(module.name, "d3d12core.dll")
        self.assertEqual(offset, 0x84C2)
        self.assertEqual((crash.access, crash.target, crash.thread),
                         ("reading", 0x20, 0x24))

    def test_the_headline_says_what_the_library_is(self):
        line = crashdump.headline(read())
        self.assertTrue(line.startswith(
            "Minecraft stopped on a memory access violation (exception "
            "0xc0000005) in d3d12core.dll at +0x84c2 (vkd3d-proton, the "
            "engine's Direct3D 12 layer), reading address 0x20."), line)

    def test_the_stack_is_read_from_the_faulting_frame_up(self):
        crash = read()
        self.assertEqual(
            [(module.name, offset) for module, offset in crash.stack],
            [("Minecraft.Windows.exe", 0x2F3A1C), ("d3d12core.dll", 0x1234)])

    def test_the_linux_libraries_are_listed_by_name(self):
        self.assertEqual(read().libraries, ["libc.so.6", "libvulkan_intel.so"])

    def test_a_fault_in_the_game_is_the_games_own_code(self):
        line = crashdump.headline(read(address=EXE[1] + 0x427AB5,
                                       parameters=(1, 0x8)))
        self.assertIn("in Minecraft.Windows.exe at +0x427ab5 (the game's own "
                      "code), writing address 0x8.", line)

    def test_a_jump_outside_every_module_says_so(self):
        line = crashdump.headline(read(address=0, parameters=(8, 0)))
        self.assertIn("at 0x0, in no module the game had loaded, executing "
                      "address 0x0.", line)

    def test_other_exceptions_are_named_or_numbered(self):
        cpp = crashdump.headline(read(code=0xE06D7363, parameters=()))
        self.assertIn("an uncaught C++ exception (exception 0xe06d7363)", cpp)
        other = crashdump.headline(read(code=0xC0000135, parameters=()))
        self.assertIn("on exception 0xc0000135 in d3d12core.dll", other)

    def test_the_record_holds_no_path(self):
        text = crashdump.describe(read())
        self.assertNotIn("player", text)
        self.assertNotIn("\\", text)
        self.assertNotIn("/usr", text)
        self.assertIn("0x140000000 0x149c6000 Minecraft.Windows.exe", text)

    def test_what_is_not_a_crash_dump_reads_as_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "crash.dmp"
            for blob in (b"", b"MZ" + bytes(200), minidump()[:40],
                         minidump(exception=False)):
                with self.subTest(size=len(blob)):
                    path.write_bytes(blob)
                    self.assertIsNone(crashdump.read(path))


class DebuggerTests(unittest.TestCase):
    def test_the_debugger_writes_the_dump_the_launcher_reads(self):
        values = {change.name: change.value
                  for change in crashdump.debugger_registry()}
        self.assertEqual(values["Auto"], "1")
        debugger = values["Debugger"]
        self.assertTrue(debugger.startswith("winedbg --minidump "), debugger)
        # kernelbase fills in two numbers with swprintf; any other % in the
        # value would be read as a format.
        self.assertTrue(debugger.endswith(" %ld %ld"), debugger)
        self.assertEqual(debugger.count("%"), 2)
        # winedbg's command parser reads "\t" of "\temp" as a tab.
        self.assertNotIn("\\", debugger)
        windows = debugger.split()[2]
        self.assertEqual(
            Path("/pfx/drive_c") / windows.removeprefix("C:/"),
            crashdump.dump_path("/pfx"))


class SessionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.prefix = self.root / "pfx"
        (self.prefix / "drive_c" / "windows").mkdir(parents=True)
        self.logs = self.root / "logs"
        self.dump = crashdump.dump_path(self.prefix)

    def crash(self, blob=None):
        self.dump.parent.mkdir(parents=True, exist_ok=True)
        self.dump.write_bytes(minidump() if blob is None else blob)

    def test_a_crash_of_this_session_becomes_crash_txt(self):
        started = time.time() - 5
        self.crash()
        record = crashdump.collect(self.prefix, self.logs, since=started)
        self.assertEqual(record, self.logs / "crash.txt")
        self.assertEqual(crashdump.reading(self.logs),
                         crashdump.headline(read()))
        # The stacks in it hold whatever the game was working on.
        self.assertFalse(self.dump.exists())

    def test_a_dump_from_before_the_session_is_not_this_crash(self):
        self.crash()
        old = time.time() - 3600
        os.utime(self.dump, (old, old))
        self.assertIsNone(crashdump.collect(self.prefix, self.logs,
                                            since=time.time() - 60))
        self.assertFalse(self.dump.exists())
        self.assertIsNone(crashdump.reading(self.logs))

    def test_a_dump_that_cannot_be_read_is_said_and_kept(self):
        self.crash(b"MDMP" + bytes(12))
        with self.assertRaises(ValueError):
            crashdump.collect(self.prefix, self.logs, since=time.time() - 60)
        self.assertTrue(self.dump.exists())
        self.assertIsNone(crashdump.reading(self.logs))

    def test_no_crash_no_record(self):
        self.assertIsNone(crashdump.collect(self.prefix, self.logs,
                                            since=time.time() - 60))
        self.assertIsNone(crashdump.reading(self.logs))

    def test_a_launch_starts_without_the_last_crashs_dump(self):
        self.crash()
        crashdump.prepare(self.prefix)
        self.assertFalse(self.dump.exists())
        self.assertTrue(self.dump.parent.is_dir())

    def test_a_prefix_that_never_booted_is_left_alone(self):
        empty = self.root / "never-booted"
        crashdump.prepare(empty)
        self.assertFalse(empty.exists())

    def test_the_last_record_follows_the_last_game_log(self):
        self.logs.mkdir()
        (self.logs / "crash.txt").write_text("the crash before\n")
        crashdump.rotate(self.logs)
        self.assertFalse((self.logs / "crash.txt").exists())
        self.assertEqual((self.logs / "crash.txt.prev").read_text(),
                         "the crash before\n")
        # The next launch closes without a crash: the one before that is
        # no longer the previous launch's.
        crashdump.rotate(self.logs)
        self.assertFalse((self.logs / "crash.txt.prev").exists())


if __name__ == "__main__":
    unittest.main()
