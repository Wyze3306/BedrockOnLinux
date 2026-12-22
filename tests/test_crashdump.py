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

from bol import crashdump, report, scrub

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
    memory = bytearray(0x800)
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

# Wine's dbghelp keeps 128 bytes on each side of a thread's instruction
# pointer: here the byte's own distance from the start, never zero.
CODE = bytes(range(1, 256)) + b"\xff"

# AMD64 CONTEXT offsets of the registers the tests set.
RAX, RCX, RSP, RBP, R8 = 0x78, 0x80, 0x98, 0xA0, 0xB8


def dll(exports, size, forwarded=()):
    """A 64-bit DLL of ``size`` in memory exporting ``exports`` (name: RVA),
    with its code at 0x1000 to 0x9000 and its export table at 0x9000."""
    code, table = 0x1000, 0x9000
    names = sorted(exports) + sorted(forwarded)
    count = len(names)
    functions, name_table, ordinals = (table + 40, table + 40 + 4 * count,
                                       table + 40 + 8 * count)
    strings = bytearray()
    addresses = []
    for name in names:
        addresses.append(table + 40 + 10 * count + len(strings))
        strings += name.encode() + b"\x00"
    directory = struct.pack("<IIHHIIIIIII", 0, 0, 0, 0, 0, 1, count, count,
                            functions, name_table, ordinals)
    directory += b"".join(
        struct.pack("<I", exports.get(name, addresses[i]))
        for i, name in enumerate(names))
    directory += b"".join(struct.pack("<I", rva) for rva in addresses)
    directory += b"".join(struct.pack("<H", i) for i in range(count))
    directory += strings
    head = bytearray(0x400)
    head[:2] = b"MZ"
    struct.pack_into("<I", head, 0x3C, 0x80)
    head[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", head, 0x84, 0x8664, 2, 0, 0, 0, 240, 0x2022)
    optional = 0x98
    struct.pack_into("<H", head, optional, 0x20B)
    struct.pack_into("<I", head, optional + 56, size)
    struct.pack_into("<I", head, optional + 108, 16)
    struct.pack_into("<II", head, optional + 112, table, len(directory))
    for index, (name, rva, length, raw, flags) in enumerate((
            (b".text", code, table - code, 0x400, 0x60000020),
            (b".edata", table, len(directory), 0x400 + table - code,
             0x40000040))):
        at = optional + 240 + 40 * index
        head[at:at + len(name)] = name
        struct.pack_into("<IIII", head, at + 8, length, rva, length, raw)
        struct.pack_into("<I", head, at + 36, flags)
    return bytes(head) + bytes(table - code) + directory


def minidump(code=0xC0000005, address=D3D12CORE[1] + 0x84C2,
             parameters=(0, 0x20), thread=0x24,
             modules=(EXE, D3D12CORE, NTDLL), libraries=LIBRARIES,
             stack=CRASH_STACK, exception=True, registers=(), code_at=CODE):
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
    count = 6 + (1 if exception else 0)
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
    # MemoryListStream: the other thread's stack, then what is around each
    # thread's instruction pointer.
    other_code = put(b"\xcc" * 0x100)
    fault_code = put(code_at)
    streams.append((5, put(
        struct.pack("<I", 3)
        + struct.pack("<QII", STACK_START - 0x100000, 0x400, other_rva)
        + struct.pack("<QII", NTDLL[1] + 0x2000 - 0x80, 0x100, other_code)
        + struct.pack("<QII", max(address - 0x80, 0), 0x100, fault_code))))
    streams.append((15, put(bytes(24))))         # MiscInfoStream
    if exception:
        context = bytearray(0x4D0)
        struct.pack_into("<Q", context, 0x98, FAULT_RSP)
        struct.pack_into("<Q", context, 0xF8, address)
        for offset, value in dict(registers).items():
            struct.pack_into("<Q", context, offset, value)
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

    def test_the_code_around_the_fault_is_kept(self):
        # #537: Dungeons II stopped in its own code, which is encrypted on
        # disk: the dump is the only place its instructions are readable.
        crash = read(address=EXE[1] + 0x80D82DA)
        self.assertEqual(crash.code_bytes, (EXE[1] + 0x80D825A, CODE))
        text = crashdump.describe(crash)
        self.assertIn("\n> +0x80d82da: 81 82 83 84 85 86 87 88 89 8a 8b 8c "
                      "8d 8e 8f 90\n", text)
        self.assertIn("\n  +0x80d82ca: 71 72 73 74 75 76 77 78 79 7a 7b 7c "
                      "7d 7e 7f 80\n", text)
        self.assertEqual(text.count("\n> "), 1)

    def test_code_the_debugger_could_not_read_is_left_out(self):
        # winedbg leaves a hole in the dump for it.
        crash = read(address=0, parameters=(8, 0), code_at=bytes(0x100))
        self.assertEqual(crash.code_bytes, (0, b""))
        self.assertNotIn("Code around", crashdump.describe(crash))

    def test_the_registers_say_what_they_point_into(self):
        text = crashdump.describe(read(registers={
            RAX: 0, RCX: NTDLL[1] + 0xF250, RBP: 0x7A1D0000}))
        self.assertIn("\n  rax: 0x0\n", text)
        self.assertIn("\n  rcx: 0x6ffffff3f250, ntdll.dll+0xf250\n", text)
        self.assertIn("\n  rbp: 0x7a1d0000\n", text)
        self.assertIn(f"\n  rsp: 0x{FAULT_RSP:x}\n", text)

    def test_a_register_holding_data_is_not_shown(self):
        # An Xbox user ID, and eight characters of whatever text it was.
        text = crashdump.describe(read(registers={
            RAX: 0x0009000012345678,
            R8: int.from_bytes(b"password", "little")}))
        self.assertIn("\n  rax: a 64-bit value\n", text)
        self.assertIn("\n  r8: a 64-bit value\n", text)
        self.assertNotIn("12345678", text)

    def test_what_is_not_a_crash_dump_reads_as_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "crash.dmp"
            for blob in (b"", b"MZ" + bytes(200), minidump()[:40],
                         minidump(exception=False)):
                with self.subTest(size=len(blob)):
                    path.write_bytes(blob)
                    self.assertIsNone(crashdump.read(path))


class FunctionNameTests(unittest.TestCase):
    """An offset into the engine's DLLs, named from the prefix's own copy:
    #537's ntdll.dll+0xf250 meant nothing without native33's very file."""

    EXPORTS = {"NtOpenFile": 0x1200, "NtOpenKey": 0x1220,
               "RtlUserThreadStart": 0x4000}

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.prefix = self.root / "pfx"
        self.system32 = self.prefix / "drive_c" / "windows" / "system32"
        self.system32.mkdir(parents=True)

    def record(self, words, size=NTDLL[2], names=b"", **kwargs):
        (self.system32 / "ntdll.dll").write_bytes(
            dll(self.EXPORTS, size, forwarded=["RtlForwardedName"]))
        stack = bytearray(_stack(words))
        stack[0x200:0x200 + len(names)] = names
        dump = crashdump.dump_path(self.prefix)
        dump.parent.mkdir()
        dump.write_bytes(minidump(stack=bytes(stack), **kwargs))
        path = crashdump.collect(self.prefix, self.root / "logs", since=0)
        return path.read_text(encoding="utf-8")

    def test_an_address_in_the_engine_is_named(self):
        text = self.record({0x100: NTDLL[1] + 0x1220,
                            0x108: NTDLL[1] + 0x122C,
                            0x110: NTDLL[1] + 0x9028},
                           registers={RCX: NTDLL[1] + 0x4010})
        self.assertIn("\n  ntdll.dll+0x1220 (NtOpenKey)\n", text)
        self.assertIn("\n  ntdll.dll+0x122c (NtOpenKey+0xc)\n", text)
        # In the export table, not in code: no function is there.
        self.assertIn("\n  ntdll.dll+0x9028\n", text)
        self.assertIn("ntdll.dll+0x4010 (RtlUserThreadStart+0x10)\n", text)

    def test_another_build_s_dll_names_nothing(self):
        text = self.record({0x100: NTDLL[1] + 0x1220}, size=0x12000)
        self.assertIn("\n  ntdll.dll+0x1220\n", text)

    def test_a_function_name_on_the_stack_is_checked_against_ntdll(self):
        # How a program that looks ntdll's functions up by itself ends in a
        # NULL: it asked for one that Wine does not have.
        text = self.record({}, names=b"\x00NtOpenFile\x00RtlForwardedName\x00"
                                     b"NtAlpcConnectPort\x00")
        self.assertIn("\n  NtOpenFile\n  RtlForwardedName\n", text)
        self.assertIn("\n  NtAlpcConnectPort (this ntdll.dll has no such "
                      "function)\n", text)

    def test_no_other_text_leaves_the_stack(self):
        text = self.record({}, names=b"\x00XBL3.0 x=token\x00Ntplayer\x00"
                                     b"NtPlayer\x00RtlNever ending\x00")
        self.assertNotIn("Names of Windows functions", text)
        for word in ("token", "Ntpl", "NtPl", "Never"):
            self.assertNotIn(word, text)

    def test_a_full_record_reaches_a_report_whole(self):
        # Minecraft loads about two hundred modules; what the crash is read
        # from comes before them, and the middle of a long log is cut.
        modules = (EXE, D3D12CORE, NTDLL) + tuple(
            (f"C:\\windows\\system32\\some-library-{i:03}.dll",
             0x700000000000 + 0x100000 * i, 0x90000) for i in range(200))
        pointer = NTDLL[1] + 0x4010
        # Distinct ones: an address is listed once.
        words = {at: pointer + at for at in (*range(0x100, 0x200, 8),
                                             *range(0x600, 0x700, 8))}
        text = self.record(
            words, modules=modules,
            names=b"".join(b"NtAlpcQueryInformation%c%cMessage\x00"
                           % (upper, upper + 32)
                           for upper in range(ord("A"), ord("Q"))),
            registers={at: pointer for at in range(0x78, 0xF8, 8)
                       if at != RSP},
            libraries=tuple(f"/usr/lib/libsomething-{i:03}.so.1"
                            for i in range(120)))
        limit = next(limit for name, _title, limit, _included
                     in report.LOG_FILES if name == "crash.txt")
        self.assertEqual(
            report.read_log(self.root / "logs" / "crash.txt", limit).strip(),
            text.strip())
        # And the scrubber takes none of it for a secret.
        self.assertEqual(scrub.scrub(text).strip(), text.strip())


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
